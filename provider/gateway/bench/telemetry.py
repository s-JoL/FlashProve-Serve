"""Samples NVML and the cgroup's memory every 0.1 s until SIGTERM: telemetry.py OUT.jsonl. Also reads CPU time and memory of process trees."""

import json
import os
import signal
import sys
import time
from pathlib import Path

PERIOD, TICK = 0.1, os.sysconf("SC_CLK_TCK")
CGROUP = Path("/sys/fs/cgroup")


def main(out):
    import pynvml as nvml

    nvml.nvmlInit()
    card, going, parent = nvml.nvmlDeviceGetHandleByIndex(0), [True], os.getppid()
    signal.signal(signal.SIGTERM, lambda *_: going.clear())
    with open(out, "w", buffering=1 << 16) as file:
        due = time.monotonic()
        while going and os.getppid() == parent:
            now = time.monotonic_ns()
            row = {
                "ns": now,
                "mj": nvml.nvmlDeviceGetTotalEnergyConsumption(card),
                "mw": nvml.nvmlDeviceGetPowerUsage(card),
                "vram": nvml.nvmlDeviceGetMemoryInfo(card).used,
                "gpu": nvml.nvmlDeviceGetUtilizationRates(card).gpu,
                "sm_mhz": nvml.nvmlDeviceGetClockInfo(card, nvml.NVML_CLOCK_SM),
                "temp_c": nvml.nvmlDeviceGetTemperature(card, nvml.NVML_TEMPERATURE_GPU),
                "cgroup_bytes": int((CGROUP / "memory.current").read_text()),
                "cgroup_cpu_us": int((CGROUP / "cpu.stat").read_text().split()[1]),
            }
            file.write(json.dumps(row) + "\n")
            due = max(due + PERIOD, time.monotonic())
            time.sleep(max(0, due - time.monotonic()))


def stat(pid):
    """(parent, CPU ticks of its own, CPU ticks of children that it has buried)"""
    fields = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()
    return int(fields[1]), int(fields[11]) + int(fields[12]), int(fields[13]) + int(fields[14])


def trees(roots):
    """{group: {pid: ticks}} of the processes under each group's root pid, now."""
    parent, ticks = {}, {}
    for name in os.listdir("/proc"):
        if name.isdigit():
            try:
                parent[int(name)], own, buried = stat(name)
                ticks[int(name)] = own + buried
            except (OSError, IndexError):
                continue
    found = {group: {} for group in roots}
    for pid in ticks:
        at = pid
        while at and at not in roots.values():
            at = parent.get(at, 0)
        for group, root in roots.items():
            if at == root:
                found[group][pid] = ticks[pid]
    return found


def cpu_seconds(before, after):
    """A process that began in between counts in full."""
    return {group: sum(n - before[group].get(pid, 0) for pid, n in pids.items()) / TICK for group, pids in after.items()}


def memory(roots):
    """Proportional set size in bytes, so shared pages count once."""
    sums = {}
    for group, pids in trees(roots).items():
        sums[group] = 0
        for pid in pids:
            try:
                lines = Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines()
                sums[group] += next(1024 * int(x.split()[1]) for x in lines if x.startswith("Pss:"))
            except (OSError, StopIteration):
                continue
    return sums


def window(rows, start_ns, end_ns):
    """Energy, power, memory and CPU time between two times. The counters are NVML's and the cgroup's own, interpolated at both ends."""

    def at(ns, counter):
        after = next(i for i, row in enumerate(rows) if row["ns"] >= ns)
        a, b = rows[max(after - 1, 0)], rows[after]
        return a[counter] + (b[counter] - a[counter]) * (ns - a["ns"]) / max(b["ns"] - a["ns"], 1)

    inside = [row for row in rows if start_ns <= row["ns"] <= end_ns]
    joule = (at(end_ns, "mj") - at(start_ns, "mj")) / 1000
    return {
        "energy_wh": joule / 3600,
        "mean_w": joule / ((end_ns - start_ns) / 1e9),
        "sampled_mean_w": sum(row["mw"] for row in inside) / len(inside) / 1000,
        "peak_vram_bytes": max(row["vram"] for row in inside),
        "peak_cgroup_bytes": max(row["cgroup_bytes"] for row in inside),
        "cgroup_cpu_s": (at(end_ns, "cgroup_cpu_us") - at(start_ns, "cgroup_cpu_us")) / 1e6 if "cgroup_cpu_us" in rows[0] else None,
        "mean_gpu_util": sum(row["gpu"] for row in inside) / len(inside),
        "mean_sm_mhz": sum(row["sm_mhz"] for row in inside) / len(inside),
        "max_temp_c": max(row["temp_c"] for row in inside),
        "samples": len(inside),
        "longest_gap_s": max(b["ns"] - a["ns"] for a, b in zip(inside, inside[1:])) / 1e9,
    }


if __name__ == "__main__":
    main(sys.argv[1])
