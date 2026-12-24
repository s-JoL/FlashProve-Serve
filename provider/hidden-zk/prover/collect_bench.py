#!/usr/bin/env python3
"""benchmarks/hidden_zk_gpu_bench.json from the receipts of sweep.sh, with each proof checked again on this machine.

    collect_bench.py RUN --fl2hz FL2HZ [--runs 20] [--wasm-runs 5]

RUN holds the node's run/sweep_*/ folders. FL2HZ is hidden-zk/verifier's program, built here. Every proof must commit the digest that the native
statement gave for the same input (hidden_zk_execute.json), count the same instructions and pass both fl2hz and fl2hz.wasm here; else
nothing is written. The proofs go to benchmarks/hidden_zk_gpu_bench/, so that anybody can check them again.
"""
import argparse, datetime, hashlib, json, pathlib, platform, shutil, statistics, subprocess, sys, tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
BENCH = ROOT / "benchmarks"
FROM_GRID = "requests", "batches", "prompt_len", "hidden_system", "hidden_think", "visible", "temperature_256ths", "gas", "committed"
OF_RUN = ("host", "threads", "cpus", "sample_interval_s", "versions", "elf_sha256", "program_key", "plonk_vk_sha256", "memory_limit_bytes")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def spread(values, digits=3):
    values = sorted(values)
    out = {"n": len(values), "min": values[0], "median": statistics.median(values), "max": values[-1]}
    return {k: v if k == "n" else round(v, digits) for k, v in out.items()}


def line(pairs):
    """Least squares y = a + b x, and the largest distance from it."""
    n = len(pairs)
    x0, y0 = sum(x for x, _ in pairs) / n, sum(y for _, y in pairs) / n
    b = sum((x - x0) * (y - y0) for x, y in pairs) / sum((x - x0) ** 2 for x, _ in pairs)
    a = y0 - b * x0
    return a, b, max(abs(y - a - b * x) for x, y in pairs)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run", type=pathlib.Path)
    parser.add_argument("--fl2hz", type=pathlib.Path, required=True)
    parser.add_argument("--runs", type=int, default=20)
    parser.add_argument("--wasm-runs", type=int, default=5)
    args = parser.parse_args()
    grid = {row["name"]: row for row in json.loads((BENCH / "hidden_zk_execute.json").read_text())["measured"]}
    pins = json.loads((ROOT / "hidden-zk/PINS.json").read_text())
    common, runs, warm_ups, starts, calls, files = None, [], [], [], [], {}
    for path in sorted(args.run.glob("sweep_*/*/receipt.json"), key=lambda p: json.loads(p.read_text())["utc"]):
        receipt, label = json.loads(path.read_text()), path.parent.parent.name
        warm_up = receipt["case"] == "warmup"
        case, _, repeat = receipt["case"].partition(".r")
        shape = grid["think48_T0" if warm_up else case]
        proof, public = (path.parent / "plonk.bin").read_bytes(), (path.parent / "public_values.bin").read_bytes()
        assert receipt["ok"] and receipt["statistical_zero_knowledge_log_lines"] == 1, path
        assert len(proof) == receipt["proof_bytes"] == 964 and sha256(proof) == receipt["proof_sha256"], path
        assert public.hex() == shape["committed"] and receipt["input_sha256"] == shape["input_sha256"], path
        assert receipt["instructions"] == shape["instructions"], path
        assert (receipt["elf_sha256"], receipt["program_key"], receipt["plonk_vk_sha256"]) == (
            pins["guest_elf_sha256"], pins["program_key"], pins["plonk_vk_sha256"]), path
        of_run = {key: receipt[key] for key in OF_RUN}
        assert common in (None, of_run), f"{path} was made in another setting"
        common = of_run
        ask = ["--public-values", public.hex()]
        native = json.loads(subprocess.run([args.fl2hz, "bench", path.parent / "plonk.bin", *ask, "--runs", str(args.runs)],
                                           check=True, capture_output=True, text=True).stdout)
        assert native["verdict"] == "ACCEPT", path
        calls.append({"op": "verify", "proof": proof.hex(), "public_values": public.hex()})
        phases = receipt["phases"]
        gpu = phases["core_compress"]["wall_s"] + phases["shrink_wrap"]["wall_s"]
        row = {
            "name": f"warm-up of {label}" if warm_up else receipt["case"], "case": "think48_T0" if warm_up else case, "repeat": int(repeat or 1),
            "batch": label, "utc": receipt["utc"], **{key: shape[key] for key in FROM_GRID},
            "instructions": receipt["instructions"], "input_bytes": receipt["input_bytes"], "input_sha256": receipt["input_sha256"],
            "seconds": {"core_compress": phases["core_compress"]["wall_s"], "shrink_wrap": phases["shrink_wrap"]["wall_s"], "gpu": round(gpu, 3),
                        "plonk": phases["plonk"]["wall_s"], "proving": receipt["total"]["proving_wall_s"]},
            "cpu_s": receipt["total"]["proving_cpu_s"], "gpu_energy_wh": receipt["total"]["gpu_energy_wh"],
            "gpu_energy_wh_of_gpu_phases": round(phases["core_compress"]["gpu_energy_wh"] + phases["shrink_wrap"]["gpu_energy_wh"], 4),
            "peak_vram_bytes": receipt["total"]["peak_vram_bytes"], "peak_ram_bytes": receipt["total"]["peak_ram_anon_shmem_bytes"],
            "proof_bytes": len(proof), "proof_sha256": sha256(proof), "statistical_zero_knowledge": True,
            "verify_ms": {"node, in the prover's process, once": round(receipt["verify_ms"], 1), "mac_rust": native["verify_ms"]}, "phases": phases}
        if warm_up:
            warm_ups.append(row)
            starts.append(receipt["warm_start"]["start"]["wall_s"] + receipt["warm_start"]["setup"]["wall_s"])
        else:
            runs.append(row)
            files[f"{receipt['case']}.plonk"] = proof
        print(f"{row['name']:<28}{row['instructions']:>12,}{gpu:>9.2f} s{row['seconds']['plonk']:>9.1f} s{native['verify_ms']['p50']:>8.0f} ms", flush=True)
    missing = {name for name in grid if name.startswith(("think", "system", "joint"))} - {row["name"] for row in runs}
    if missing:
        sys.exit(f"not proved: {', '.join(sorted(missing))}")
    with tempfile.TemporaryDirectory() as folder:
        ask, answer = pathlib.Path(folder) / "calls.json", pathlib.Path(folder) / "answers.json"
        ask.write_text(json.dumps([calls[0], *(call for call in calls for _ in range(args.wasm_runs))]))  # the first call also compiles the module
        subprocess.run(["node", ROOT / "hidden-zk/e2e/wasm_calls.mjs", ROOT / "hidden-zk/verifier/fl2hz.mjs", ask, answer], check=True)
        answers = json.loads(answer.read_text())[1:]
    assert {x["verdict"] for x in answers} == {"ACCEPT"}
    ordered = sorted(runs + warm_ups, key=lambda row: row["utc"])
    for i, row in enumerate(ordered):
        mine = [x["ms"] for x in answers[i * args.wasm_runs:(i + 1) * args.wasm_runs]]
        row["verify_ms"]["mac_wasm"] = {"runs": len(mine), "min": round(min(mine), 3), "p50": round(statistics.median(mine), 3), "max": round(max(mine), 3)}
    fit = lambda phase: dict(zip(("fixed", "per_million_instructions", "largest_distance_s"), (  # noqa: E731
        round(x, 4) for x in line([(row["instructions"] / 1e6, row["seconds"][phase]) for row in runs])))) | {"points": len(runs), "from": "least squares over `runs`"}
    wraps = [row["seconds"]["shrink_wrap"] for row in runs + warm_ups]
    repeats = {}
    for row in runs:
        repeats.setdefault(row["case"], []).append(row["seconds"])
    everything = runs + warm_ups
    cpu = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True).stdout.strip() or platform.processor()
    result = {
        "about": "HiddenZK proofs made on one RTX PRO 6000 Blackwell and checked again on a Mac: SP1 6.10.0, core to wrap on the GPU, PLONK on 22 CPU cores "
                 "with gnark's statistical zero-knowledge option. The statements are the synthetic FL2-shaped instances of hidden_zk_execute.json, not FL2 "
                 "proofs. Real FL2 batches are in e2e_closure.json, and the check of the zero-knowledge option in hidden_zk_zk_option.json.",
        "utc": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "commands": {"node": "hidden-zk/prover/sweep.sh", "this_file": "python3 hidden-zk/prover/collect_bench.py RUN --fl2hz fl2hz "
                                                                      f"--runs {args.runs} --wasm-runs {args.wasm_runs}"},
        "prover": common,
        "verifier": {"machine": f"{cpu}, {platform.system()} {platform.release()}, one thread", "node": subprocess.run(
                         ["node", "--version"], capture_output=True, text=True, check=True).stdout.strip(),
                     "fl2hz_sha256": sha256(args.fl2hz.read_bytes()), "fl2hz_wasm_sha256": sha256((ROOT / "hidden-zk/verifier/fl2hz.wasm").read_bytes())},
        "definitions": {
            "tag": "measured, but for `derived`",
            "seconds.gpu": "core, compress, shrink and wrap: the phases that hold the card",
            "seconds.shrink_wrap": "the same circuits for every statement. SP1 6.10.0 searches for 22 bits of proof of work in each of the two "
                                   "(SP1_SHRINK_WRAP_POW_BITS), so the time is a matter of luck",
            "seconds.plonk": "gnark on 22 CPU cores. The card is idle and could begin the next request's core proof; this prover does not",
            "seconds.proving": "their sum. A provider needs neither the execute phase nor the start of the prover for each proof",
            "peak_vram_bytes": "NVML, the whole card, sampled each 0.1 s over the case. The prover keeps memory between cases, and the cases of a batch ascend in size",
            "peak_ram_bytes": "anonymous and shared memory of the whole container, sampled alike",
            "gpu_energy_wh": "NVML's counter over all proving phases, the idle card beside PLONK included",
            "verify_ms.mac_rust": f"fl2hz bench, {args.runs} runs of the PLONK check in one process",
            "verify_ms.mac_wasm": f"fl2hz.wasm in Node, {args.wasm_runs} runs after a first one that compiles the module",
            "warm_ups": "the first proof of each fresh prover. Its times hold one-time work and stand apart from `runs`"},
        "runs": runs, "warm_ups": warm_ups,
        "prover_start_s": spread(starts),
        "derived": {
            "gpu_seconds": fit("gpu"), "core_compress_s": fit("core_compress"),
            "shrink_wrap_s": spread(wraps) | {"mean": round(statistics.mean(wraps), 3), "sd": round(statistics.stdev(wraps), 3)},
            "plonk_s": spread([row["seconds"]["plonk"] for row in everything]),
            "proving_s": spread([row["seconds"]["proving"] for row in runs]),
            "plonk_share_of_proving": spread([row["seconds"]["plonk"] / row["seconds"]["proving"] for row in runs]),
            "peak_vram_gib": spread([row["peak_vram_bytes"] / 2**30 for row in runs]),
            "peak_ram_gib": spread([row["peak_ram_bytes"] / 2**30 for row in everything]),
            "mac_rust_p50_ms": spread([row["verify_ms"]["mac_rust"]["p50"] for row in everything]),
            "mac_wasm_p50_ms": spread([row["verify_ms"]["mac_wasm"]["p50"] for row in everything]),
            "repeats": {case: {"gpu_s": spread([x["gpu"] for x in rows]), "plonk_s": spread([x["plonk"] for x in rows])} for case, rows in repeats.items() if len(rows) > 1}},
        "ok": True}
    folder = BENCH / "hidden_zk_gpu_bench"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    for name, proof in files.items():
        (folder / name).write_bytes(proof)
    (BENCH / "hidden_zk_gpu_bench.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result["derived"], indent=1))


main()
