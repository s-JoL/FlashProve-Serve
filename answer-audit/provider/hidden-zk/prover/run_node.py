#!/usr/bin/env python3
"""Prove a list of cases on the GPU node with one warm prover, and measure every phase.

run_node.py --elf hidden-guest --key 0x... --label first name=/dev/shm/x/case.hzin ...

Holds the shared GPU lock for the whole list. An input holds a secret block, so it must lie in /dev/shm with mode 0600; it is
moved into a private directory there, deleted once read, and gnark's witness file goes to the same directory. --fixture
copies inputs from any path instead and is for synthetic data only. Writes run/<label>/<case>/{plonk.bin,
public_values.bin,receipt.json}, run/<label>/{telemetry.csv,prover.log,gnark.log}; none of them has statement contents.
"""
import argparse, csv, datetime, fcntl, hashlib, json, os, pathlib, platform, resource, shutil, signal, stat, subprocess, sys
import tempfile, threading, time

import pynvml

CGROUP = pathlib.Path("/sys/fs/cgroup")
ZK_LINE = "gnark plonk: statistical_zero_knowledge=true"
FIELDS = ["unix", "vram", "power_mw", "energy_mj", "cgroup_current", "cgroup_anon", "cgroup_shmem"]

home = pathlib.Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("cases", nargs="+", metavar="name=input.hzin")
parser.add_argument("--elf", required=True)
parser.add_argument("--key", required=True, help="pinned program key; the prover refuses any other")
parser.add_argument("--label", required=True)
parser.add_argument("--base", type=pathlib.Path, default=home)
parser.add_argument("--params", type=pathlib.Path)
parser.add_argument("--lock", default="/srv/flashprove-serve/locks/gpu.lock")
parser.add_argument("--threads", type=int, default=22, help="RAYON_NUM_THREADS and GOMAXPROCS; more than cpu.max grants is slower")
parser.add_argument("--cpus", default="0-51", help="cores for the prover, best the physical ones of the GPU's NUMA node")
parser.add_argument("--interval", type=float, default=0.1, help="seconds between samples")
parser.add_argument("--memory-guard", type=float, default=104, help="GiB of anon + shmem at which the prover is killed")
parser.add_argument("--fixture", action="store_true")
parser.add_argument("--keep-wrap", action="store_true", help="keep wrap.bin, which is not zero-knowledge; needs --fixture")
args = parser.parse_args()
if args.keep_wrap and not args.fixture:
    parser.error("--keep-wrap needs --fixture")
elf, base = pathlib.Path(args.elf).resolve(), args.base.resolve()  # the prover runs in another directory
params, binary = (args.params or base / "plonk/v6.1.0").resolve(), base / "dist/bin/hidden-prover"
cases = [case.split("=", 1) for case in args.cases]
for path in (elf, binary, params / "plonk_pk.bin", *(path for _, path in cases)):
    if not os.path.isfile(path):
        parser.error(f"there is no file {path}")

os.umask(0o077)
run = base / "run" / args.label
run.mkdir(parents=True)
pynvml.nvmlInit()
card = pynvml.nvmlDeviceGetHandleByIndex(0)
rows, state = [], {"stop": False, "child": None, "killed": None}


def sha256(path):
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def sample():
    memory = dict(line.split() for line in (CGROUP / "memory.stat").read_text().splitlines())
    return [time.time(), pynvml.nvmlDeviceGetMemoryInfo(card).used, pynvml.nvmlDeviceGetPowerUsage(card),
            pynvml.nvmlDeviceGetTotalEnergyConsumption(card), int((CGROUP / "memory.current").read_text()),
            int(memory["anon"]), int(memory["shmem"])]


def watch():
    while not state["stop"]:
        row = sample()
        rows.append(row)
        if state["child"] and row[5] + row[6] > args.memory_guard * 2**30:
            state["killed"] = f"memory guard at {row[5] + row[6]} bytes"
            os.killpg(state["child"].pid, signal.SIGKILL)
        time.sleep(args.interval)


def energy_at(moment):
    """Millijoules on NVML's counter at a moment, interpolated between samples."""
    after = next((i for i, row in enumerate(rows) if row[0] >= moment), len(rows) - 1)
    a, b = rows[max(after - 1, 0)], rows[after]
    share = 0 if b[0] == a[0] else min(max((moment - a[0]) / (b[0] - a[0]), 0), 1)
    return a[3] + share * (b[3] - a[3])


def measure(event):
    mine = [row for row in rows if event["start"] <= row[0] <= event["end"]] or [rows[-1]]
    return {"device": event["device"], "wall_s": round(event["seconds"], 3), "cpu_s": round(event["cpu_seconds"], 2),
            "peak_vram_bytes": max(row[1] for row in mine), "peak_ram_anon_shmem_bytes": max(row[5] + row[6] for row in mine),
            "peak_cgroup_current_bytes": max(row[4] for row in mine), "samples": len(mine),
            "gpu_energy_wh": round((energy_at(event["end"]) - energy_at(event["start"])) / 3.6e6, 4)}


def events(until):
    phases = {}
    for line in state["child"].stdout:
        if not line.startswith("{"):  # gnark logs sizes and durations to standard output
            with open(run / "gnark.log", "a") as log:
                log.write(line)
            continue
        event = json.loads(line)
        if event["event"] == "phase":
            time.sleep(2 * args.interval)  # one sample past the end, for the energy
            phases[event["name"]] = measure(event)
            print(f"  {event['name']:<14}{phases[event['name']]['wall_s']:>9.2f} s", flush=True)
        elif event["event"] == until:
            return phases, event
    raise RuntimeError(state["killed"] or f"the prover ended, see {run}/prover.log")


def take_input(path):
    source, target = pathlib.Path(path), private / "input.hzin"
    if args.fixture:
        shutil.copyfile(source, target)
    else:
        info = source.stat()
        if not str(source.resolve()).startswith("/dev/shm/") or stat.S_IMODE(info.st_mode) != 0o600:
            raise RuntimeError(f"{source} must lie in /dev/shm with mode 0600")
        source.rename(target)
    target.chmod(0o600)
    return target


def zk_lines():
    return (run / "prover.log").read_text(errors="replace").count(ZK_LINE)


def peak_file():
    try:
        return int((CGROUP / "memory.peak").read_text())
    except OSError:
        return None


for number in (signal.SIGTERM, signal.SIGHUP):
    signal.signal(number, lambda *_: sys.exit(1))  # so that the clean-up below runs
runner_sha256 = sha256(__file__)  # now, since the file may be replaced while this run waits
lock = open(args.lock, "a")
queued = time.time()
fcntl.flock(lock, fcntl.LOCK_EX)
locked = time.time()
private = pathlib.Path(tempfile.mkdtemp(prefix="hidden-zk.", dir="/dev/shm"))
code = 1
try:
    idle = sample()
    while idle[1] > 2**30 and time.time() < locked + 120:  # the last holder may still be shutting down
        time.sleep(2)
        idle = sample()
    if idle[1] > 2**30:
        raise RuntimeError(f"the card is in use: {idle[1]} bytes")
    threading.Thread(target=watch, daemon=True).start()
    environment = {  # TMPDIR gets SP1's executor binary, which cannot run from /dev/shm, and nothing else
        "PATH": "/usr/bin:/bin", "HOME": str(private), "TMPDIR": str(base / "tmp"), "LC_ALL": "C",
        "RUST_LOG": "warn,sp1_prover::worker::prover::recursion=info",
        "CUDA_VISIBLE_DEVICES": "0", "RAYON_NUM_THREADS": str(args.threads), "GOMAXPROCS": str(args.threads)}
    prover_sha256 = sha256(binary)
    command = ["taskset", "-c", args.cpus, str(binary), "serve", str(elf), args.key, str(params), str(private)]
    with open(run / "prover.log", "wb") as log:
        state["child"] = subprocess.Popen(
            command, env=environment, cwd=private, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, text=True,
            start_new_session=True, preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_CORE, (0, 0)))
    print(f"lock held after {locked - queued:.0f} s", flush=True)
    startup, ready = events("ready")
    common = {
        "measured": True, "host": f"{pynvml.nvmlDeviceGetName(card)}, {platform.node()}, cpu.max {(CGROUP / 'cpu.max').read_text().strip()}",
        "command": " ".join([pathlib.Path(sys.argv[0]).name, *sys.argv[1:]]), "prover_command": " ".join(command),
        "threads": args.threads, "cpus": args.cpus, "sample_interval_s": args.interval,
        "versions": {"sp1": "6.10.0", "gnark": "github.com/p4u/gnark v0.0.0-20251217225531-cd7874155e26 + patches/gnark_stat_zk.patch",
                     "driver": pynvml.nvmlSystemGetDriverVersion(), "cuda_runtime": "12.8.90", "kernel": platform.release(),
                     "prover_sha256": prover_sha256, "runner_sha256": runner_sha256},
        "elf_sha256": ready["elf_sha256"], "program_key": ready["program_key"], "plonk_vk_sha256": sha256(params / "plonk_vk.bin"),
        "warm_start": startup,
        "memory_limit_bytes": int((CGROUP / "memory.max").read_text()),
        "before_start": {"vram_bytes": idle[1], "anon_shmem_bytes": idle[5] + idle[6]},
        "notes": "RAM is the whole container's, sampled; peaks between samples can be missed. verify_ms is one run of sp1-verifier in "
                 "the prover's process. The execute phase counts instructions and refuses bad inputs; a proof does not need it."}
    failed = 0
    for name, path in cases:
        print(name, flush=True)
        output, before = run / name, zk_lines()
        output.mkdir()
        source = take_input(path)
        request = {"input": str(source), "output": str(output)}
        input_facts = {"input_bytes": source.stat().st_size, "input_sha256": sha256(source)}
        if args.keep_wrap:
            request["wrap"] = str(output / "wrap.bin")
        started = time.time()
        state["child"].stdin.write(json.dumps(request) + "\n")
        state["child"].stdin.flush()
        phases, proof = events("proof")
        ended = time.time()
        mine = [row for row in rows if started <= row[0] <= ended] or [sample()]
        proof.pop("event")
        needed = [phase for name, phase in phases.items() if name != "execute"]
        receipt = {
            "case": name, "utc": datetime.datetime.fromtimestamp(started, datetime.timezone.utc).isoformat(timespec="seconds"),
            **proof, **input_facts, "statistical_zero_knowledge_log_lines": zk_lines() - before, "phases": phases,
            "total": {"proving_wall_s": round(sum(p["wall_s"] for p in needed), 3), "proving_cpu_s": round(sum(p["cpu_s"] for p in needed), 2),
                      "gpu_energy_wh": round(sum(p["gpu_energy_wh"] for p in needed), 4),
                      "peak_vram_bytes": max(row[1] for row in mine), "peak_ram_anon_shmem_bytes": max(row[5] + row[6] for row in mine),
                      "peak_cgroup_current_bytes": max(row[4] for row in mine), "cgroup_memory_peak_file": peak_file()},
            **common}
        (output / "receipt.json").write_text(json.dumps(receipt, indent=1) + "\n")
        failed += not proof["ok"]
        print(f"  {'ok' if proof['ok'] else proof['error']}", flush=True)
    code = 1 if failed else 0
finally:
    state["stop"] = True
    if state["child"]:
        try:
            os.killpg(state["child"].pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        state["child"].wait()
    shutil.rmtree(private, ignore_errors=True)
    fcntl.flock(lock, fcntl.LOCK_UN)
    with open(run / "telemetry.csv", "w", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(FIELDS)
        writer.writerows(rows)
sys.exit(code)
