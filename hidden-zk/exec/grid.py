#!/usr/bin/env python3
"""Instruction counts and gas of the guest over the grid of ACCEPTANCE.md, gate 1, on synthetic instances.

    grid.py --synth fl2hz-synth --exec fl2hz-exec --elf hidden-guest --pins PINS.json --tokens TOKENS --work DIR --out RESULT.json
"""

import argparse
import hashlib
import json
import platform
import subprocess
from datetime import datetime, timezone
from pathlib import Path

VOCABULARY = 128_256


def shapes():
    """name, prompt, hidden system, hidden reasoning, visible, temperature (256ths), requests, FL2 batches"""
    for think in 48, 512, 2048, 7000, 16384:
        for temperature in 0, 179, 256:
            yield f"think{think}_T{temperature}", 200, 0, think, 250, temperature, 1, 1
    for system in 256, 2048, 8192:
        yield f"system{system}", system + 200, system, 0, 250, 0, 1, 1
    for temperature in 0, 179, 256:
        yield f"joint1024_2048_T{temperature}", 1224, 1024, 2048, 250, temperature, 1, 1
    for temperature in 0, 179:
        for requests in 1, 8, 32, 100:
            yield f"many{requests}x1000_T{temperature}", 200, 0, 1000, 250, temperature, requests, 1
    # For benchmarks/fleet_cost_model.py: eight requests of each workload, in as many batches as FL2's fastest needs for them.
    for name, prompt, system, think, visible, batches in (
        ("1K", 406, 256, 512, 82, 1), ("8K", 456, 256, 7000, 712, 1), ("32K", 24000, 2048, 7000, 1744, 2), ("agent", 35688, 2048, 512, 300, 4),
    ):
        yield f"fleet_{name}", prompt, system, think, visible, 179, 8, batches


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser()
    for name in "synth", "exec", "elf", "pins", "tokens", "work", "out":
        parser.add_argument(f"--{name}", type=Path, required=True)
    a = parser.parse_args()
    pins = json.loads(a.pins.read_text())
    assert sha256(a.elf) == pins["guest_elf_sha256"], "the guest is not the pinned one"
    a.work.mkdir(exist_ok=True)
    cases = []
    for name, prompt, system, think, visible, temperature, requests, batches in shapes():
        rows = max(1024, 1 << (prompt + think + visible + 24 - 1).bit_length())
        out = a.work / name
        options = {"prompt": prompt, "sys": system, "think": think, "visible": visible, "temperature": temperature, "requests": requests, "batches": batches,
                   "count": 128, "vocabulary": VOCABULARY, "rows": rows, "tokens": a.tokens}
        command = [a.synth, out, *(str(x) for key, value in options.items() for x in (f"--{key}", value))]
        subprocess.run(command, check=True, stdout=subprocess.DEVNULL)
        run = json.loads(subprocess.run([a.exec, "run", a.elf, f"{out}.hzin"], check=True, capture_output=True, text=True).stdout)
        assert run["exit_code"] == 0 and run["committed"] == run["native"]["Ok"], name
        cases.append({
            "name": name, "requests": requests, "batches": batches, "prompt_len": prompt, "hidden_system": system, "hidden_think": think, "visible": visible,
            "temperature_256ths": temperature, "rows": rows, "instructions": run["instructions"], "gas": run["gas"],
            "input_bytes": Path(f"{out}.hzin").stat().st_size, "input_sha256": sha256(f"{out}.hzin"), "committed": run["committed"],
            "synth": " ".join(f"--{key} {value.name if key == 'tokens' else value}" for key, value in options.items()),
        })
        print(name, f"{run['instructions']:,}", flush=True)
    by = {case["name"]: case["instructions"] for case in cases}
    derived = {
        f"instructions_per_hidden_{what}": round((by[large] - by[small]) / tokens, 1)
        for what, large, small, tokens in (
            ("think_token_T0", "think16384_T0", "think7000_T0", 9384), ("think_token_T179", "think16384_T179", "think7000_T179", 9384),
            ("system_token", "system8192", "system2048", 6144), ("request_of_1000_T0", "many100x1000_T0", "many1x1000_T0", 99),
            ("request_of_1000_T179", "many100x1000_T179", "many1x1000_T179", 99),
        )
    }
    result = {
        "about": "SP1 execute of the pinned guest, without a proof. Synthetic FL2-shaped instances, not FL2 proofs: random coins, "
                 "a made-up batch of 128 requests, values from the full equation over the whole tape.",
        "host": f"{platform.node()}, {cpu()}", "utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "pins": pins,
        "command": "python3 hidden-zk/exec/grid.py --synth fl2hz-synth --exec fl2hz-exec --elf hidden-zk/guest/hidden-guest "
                   "--pins hidden-zk/PINS.json --tokens TOKENS --work DIR --out benchmarks/hidden_zk_execute.json",
        "tokens": {"what": "DeepSeek-R1-Distill-Llama-8B token numbers of English prose", "sha256": sha256(a.tokens)},
        "measured": cases,
        "derived": {"from": "differences of the measured instruction counts", **derived},
    }
    a.out.write_text(json.dumps(result, indent=1) + "\n")


def cpu():
    text = Path("/proc/cpuinfo").read_text()
    return next(line.split(":", 1)[1].strip() for line in text.splitlines() if line.startswith("model name"))


main()
