"""Runs a command and measures it on a GPU node: NVML memory and power, the cgroup's memory, the disk.

    python measure.py [--idle 3] [--disk FOLDER ...] [--git FOLDER ...] [--note KEY=VALUE ...] [--rows FILE] RECEIPT.json -- COMMAND ...

It samples each 0.1 s, --idle seconds ahead of the command as well, exits with the command's code, and leaves RECEIPT also if the command fails.
With --lock FILE it takes that lock (flock) ahead of the idle time and gives it back behind the command. Energy is from NVML's own counter,
by gateway/bench/telemetry.py, which lies beside this file or in the repository. The sampled power's integral stands beside it as a check.

"card" is the memory of the whole card, whoever uses it. "command" is what NVML reports for the processes of this command alone; it is null where
NVML can't name them, as in a container with its own process numbers, and then "other processes" says who else was seen. Energy and power are the whole
card's, and "ram" is the whole container's, so other jobs count in them.
"""

import argparse
import fcntl
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "gateway/bench")]
import telemetry

PERIOD = telemetry.PERIOD


def descends(pid, root):
    while pid > 1 and pid != root:
        try:
            pid = telemetry.stat(pid)[0]
        except (OSError, IndexError):
            return False
    return pid == root


class Sampler:
    def __init__(self, disks=()):
        import pynvml

        pynvml.nvmlInit()
        self.nvml, self.card, self.disks = pynvml, pynvml.nvmlDeviceGetHandleByIndex(0), disks
        self.rows, self.pid, self.over = [], None, threading.Event()
        self.thread = threading.Thread(target=self.watch, daemon=True)

    def processes(self):
        """Bytes of the command's own processes, and of all others that NVML names; None where it doesn't know."""
        own = others = 0
        for x in self.nvml.nvmlDeviceGetComputeRunningProcesses(self.card):
            if x.usedGpuMemory is None:
                return None, None
            if self.pid and descends(x.pid, self.pid):
                own += x.usedGpuMemory
            else:
                others += x.usedGpuMemory
        return own, others

    def sample(self):
        nvml, card = self.nvml, self.card
        memory = dict(line.split() for line in open(telemetry.CGROUP / "memory.stat"))
        own, others = self.processes()
        return {
            "ns": time.monotonic_ns(),
            "mj": nvml.nvmlDeviceGetTotalEnergyConsumption(card),
            "mw": nvml.nvmlDeviceGetPowerUsage(card),
            "vram": nvml.nvmlDeviceGetMemoryInfo(card).used,
            "gpu": nvml.nvmlDeviceGetUtilizationRates(card).gpu,
            "sm_mhz": nvml.nvmlDeviceGetClockInfo(card, nvml.NVML_CLOCK_SM),
            "temp_c": nvml.nvmlDeviceGetTemperature(card, nvml.NVML_TEMPERATURE_GPU),
            "cgroup_bytes": int((telemetry.CGROUP / "memory.current").read_text()),
            "cgroup_cpu_us": int((telemetry.CGROUP / "cpu.stat").read_text().split()[1]),
            "anon_shmem": int(memory["anon"]) + int(memory["shmem"]),
            "vram_own": own,
            "vram_others": others,
            "disk_free": [shutil.disk_usage(x).free for x in self.disks],
        }

    def watch(self):
        due = time.monotonic()
        while not self.over.is_set():
            self.rows.append(self.sample())
            due = max(due + PERIOD, time.monotonic())
            self.over.wait(max(0, due - time.monotonic()))

    def start(self):
        self.thread.start()

    def stop(self):
        self.over.set()
        self.thread.join()
        self.rows.append(self.sample())


def summary(rows, begun, ended, disks=()):
    """What the samples say of the time from 'begun' to 'ended', in ns of the monotonic clock. The rows ahead of 'begun' are the idle ones."""
    inside, ahead = [x for x in rows if begun <= x["ns"] <= ended], [x for x in rows if x["ns"] < begun]
    wall, joule = (ended - begun) / 1e9, 0.0
    if len(inside) < 3:
        return {"wall_s": round(wall, 3), "samples": len(inside), "why no more": "it was too short to be sampled"}
    told = telemetry.window(rows, begun, ended)
    for a, b in zip(inside, inside[1:]):
        joule += (a["mw"] + b["mw"]) / 2e3 * (b["ns"] - a["ns"]) / 1e9
    most = lambda key: max((x[key] for x in inside if x[key] is not None), default=None)
    idle = telemetry.window(rows, ahead[0]["ns"], ahead[-1]["ns"])["mean_w"] if len(ahead) > 2 else None
    own, others = most("vram_own"), most("vram_others")
    found = {
        "wall_s": round(wall, 3),
        "energy_wh": round(told["energy_wh"], 4),
        "energy_wh_of_sampled_power": round(joule / 3600, 4),
        "idle_w": idle and round(idle, 1),
        "energy_above_idle_wh": idle and round(told["energy_wh"] - idle * wall / 3600, 4),
        "mean_w": round(told["mean_w"], 1),
        "peak_w": round(most("mw") / 1e3, 1),
        "vram": {
            "card, peak": told["peak_vram_bytes"],
            "card, ahead of the command": ahead[-1]["vram"] if ahead else None,
            "command, peak": own or None,  # 0 beside a busy card means that NVML's process numbers aren't ours
            "other processes, peak": others,
        },
        "ram": {
            "cgroup anon + shmem, peak": most("anon_shmem"),
            "cgroup anon + shmem, ahead of the command": ahead[-1]["anon_shmem"] if ahead else None,
            "cgroup memory.current with the page cache, peak": told["peak_cgroup_bytes"],
        },
        "cgroup_cpu_s": round(told["cgroup_cpu_s"], 2),
        "mean_gpu_util": round(told["mean_gpu_util"], 1),
        "max_temp_c": told["max_temp_c"],
        "samples": told["samples"],
        "longest_gap_s": round(told["longest_gap_s"], 3),
    }
    found["disk"] = {
        str(path): {"free ahead": rows[0]["disk_free"][i], "least free": min(x["disk_free"][i] for x in inside), "free behind": rows[-1]["disk_free"][i]}
        for i, path in enumerate(disks)
    }
    return found


def machine():
    import pynvml

    pynvml.nvmlInit()
    card = pynvml.nvmlDeviceGetHandleByIndex(0)
    try:
        ecc = bool(pynvml.nvmlDeviceGetEccMode(card)[0])
    except pynvml.NVMLError:
        ecc = None
    return {
        "gpu": pynvml.nvmlDeviceGetName(card),
        "vram_total_bytes": pynvml.nvmlDeviceGetMemoryInfo(card).total,
        "power_limit_w": pynvml.nvmlDeviceGetPowerManagementLimit(card) / 1000,
        "ecc": ecc,
        "driver": pynvml.nvmlSystemGetDriverVersion(),
        "driver's CUDA": pynvml.nvmlSystemGetCudaDriverVersion_v2() / 1000,
        "kernel": platform.release(),
        "python": platform.python_version(),
        "host threads": {name: os.environ[name] for name in ("RAYON_NUM_THREADS", "OMP_NUM_THREADS", "GOMAXPROCS") if name in os.environ},
    }


def commit_of(folder):
    git = lambda *words: subprocess.run(["git", "-C", folder, *words], capture_output=True, text=True, check=True).stdout.strip()
    return {"commit": git("rev-parse", "HEAD"), "tree": git("rev-parse", "HEAD^{tree}"), "changed files": len(git("status", "--porcelain", "-uno").splitlines())}


def measured(command, disks=(), idle=3.0, lock=None, on_start=None, **more):
    """Runs the command, and gives its exit code, the summary and the samples."""
    with open(lock or os.devnull, "a") as gate:
        asked = time.time()
        lock and fcntl.flock(gate, fcntl.LOCK_EX)
        waited = time.time() - asked
        sampler = Sampler(disks)
        sampler.start()
        try:
            time.sleep(max(idle, 3 * PERIOD))
            begun, utc = time.monotonic_ns(), time.strftime("%FT%TZ", time.gmtime())
            process = subprocess.Popen([str(x) for x in command], **more)
            sampler.pid = process.pid
            passed_on = {s: signal.signal(s, lambda number, _: process.send_signal(number)) for s in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)}
            try:
                on_start and on_start(process)
                code = process.wait()
            finally:
                [signal.signal(s, old) for s, old in passed_on.items()]
            ended = time.monotonic_ns()
        finally:
            sampler.stop()
    return code, {"utc": utc, "exit code": code, "waited_for_lock_s": round(waited, 2)} | summary(sampler.rows, begun, ended, disks), sampler.rows


def main():
    at = sys.argv.index("--") if "--" in sys.argv else sys.exit(__doc__)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--idle", type=float, default=3.0)
    parser.add_argument("--lock", type=Path)
    parser.add_argument("--rows", type=Path, help="keeps every sample")
    parser.add_argument("--disk", type=Path, action="append", default=[])
    parser.add_argument("--git", type=Path, action="append", default=[])
    parser.add_argument("--note", action="append", default=[], metavar="KEY=VALUE")
    o, command = parser.parse_args(sys.argv[1:at]), sys.argv[at + 1 :]
    code, told, rows = measured(command, o.disk, o.idle, o.lock)
    record = {"command": command, "cwd": os.getcwd()} | told
    record |= {"machine": machine(), "trees": {str(x): commit_of(x) for x in o.git}} | ({"notes": dict(x.split("=", 1) for x in o.note)} if o.note else {})
    record |= {"measured": "all but what 'derived' names", "derived": ["mean_w", "energy_above_idle_wh"]}
    o.receipt.write_text(json.dumps(record, indent=1) + "\n")
    if o.rows:
        o.rows.write_text("".join(json.dumps(x) + "\n" for x in rows))
    sys.exit(code if code >= 0 else 128 - code)


if __name__ == "__main__":
    main()
