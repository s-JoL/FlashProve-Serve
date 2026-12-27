#!/usr/bin/env python3
"""Instruction counts and gas of the version 2 guest for synthetic chats of 1 to 16 turns, beside those of version 1's grid.py.

    nested_grid.py --synth fl2hz-synth --exec fl2hz-exec --elf nested-guest --pins PINS.json --tokens TOKENS --work DIR --commit COMMIT --out RESULT.json

Build both tools with RUSTFLAGS="-C target-cpu=native".
"""

import argparse
import hashlib
import json
import platform
import subprocess
from datetime import datetime, timezone
from pathlib import Path

TURNS, SYSTEMS, MODES = (1, 2, 4, 8, 16), (2048, 8192), ("strip", "keep")
QUESTION, THINK, ANSWER, TEMPERATURE, ROWS, VOCABULARY = 60, 512, 200, 179, 65536, 128_256


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def cpu():
    text = Path("/proc/cpuinfo").read_text()
    return next(line.split(":", 1)[1].strip() for line in text.splitlines() if line.startswith("model name"))


def measure(a, mode, system, turns):
    name = f"{mode}{turns}_system{system}"
    out = a.work / name
    options = {"turns": turns, "keep": int(mode == "keep"), "sys": system, "question": QUESTION, "think": THINK, "visible": ANSWER,
               "temperature": TEMPERATURE, "vocabulary": VOCABULARY, "rows": ROWS, "tokens": a.tokens}
    command = [a.synth, out, *(str(x) for key, value in options.items() for x in (f"--{key}", value))]
    subprocess.run(command, check=True, stdout=subprocess.DEVNULL)
    run = json.loads(subprocess.run([a.exec, "run", "--nested", a.elf, f"{out}.hzin"], check=True, capture_output=True, text=True).stdout)
    chat = json.loads(Path(f"{out}.json").read_text())
    assert run["exit_code"] == 0 and run["committed"] == run["native"]["Ok"] == chat["digest"], name
    print(name, f"{run['instructions']:,}", flush=True)
    return {
        "name": name, "mode": mode, "turns": turns, "hidden_system": system, "question": QUESTION, "hidden_think": THINK, "answer": ANSWER,
        "temperature_256ths": TEMPERATURE, "rows": chat["rows"], "requests_in_batch": chat["count"], "tokens_of_each_turn": chat["tokens"],
        "shared_of_each_turn": chat["shared"], "instructions": run["instructions"], "gas": run["gas"],
        "input_bytes": Path(f"{out}.hzin").stat().st_size, "input_sha256": sha256(f"{out}.hzin"), "committed": run["committed"],
        "synth": " ".join(f"--{key} {value.name if key == 'tokens' else value}" for key, value in options.items()),
    }


def main():
    parser = argparse.ArgumentParser()
    for name in "synth", "exec", "elf", "pins", "tokens", "work", "out":
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--commit", required=True, help="where the guest's sources are")
    a = parser.parse_args()
    pins = json.loads(a.pins.read_text())
    assert pins["protocol"] == 2 and sha256(a.elf) == pins["guest_elf_sha256"], "the guest is not the pinned one"
    a.work.mkdir(exist_ok=True)
    cases = [measure(a, mode, system, turns) for mode in MODES for system in SYSTEMS for turns in TURNS]
    of = {(x["mode"], x["hidden_system"], x["turns"]): x["instructions"] for x in cases}
    derived = {
        "from": "differences and quotients of the measured instruction counts",
        "instructions_per_more_turn": {f"{mode}_system{system}, {small} to {large} turns": round((of[mode, system, large] - of[mode, system, small]) / (large - small))
                                       for mode in MODES for system in SYSTEMS for small, large in zip(TURNS, TURNS[1:])},
        "instructions_per_hidden_system_token_and_turn": {f"{mode}, {turns} turns": round((of[mode, SYSTEMS[1], turns] - of[mode, SYSTEMS[0], turns]) / (SYSTEMS[1] - SYSTEMS[0]) / turns, 1)
                                                          for mode in MODES for turns in TURNS},
        "keep_over_strip": {f"system{system}, {turns} turns": round(of["keep", system, turns] / of["strip", system, turns], 3) for system in SYSTEMS for turns in TURNS},
    }
    result = {
        "about": "SP1 execute of the pinned version 2 guest, without a proof. One proof covers all turns of one chat. Synthetic FL2-shaped chats, not FL2 "
                 "proofs: random coins, a made-up batch of one slot, values from the full equation over the whole tape of each turn.",
        "modes": {"strip": "earlier thoughts leave the history, and a turn shares the prompt of the one before",
                  "keep": "earlier thoughts stay in the prompt, hidden, and a turn shares the whole tape of the one before"},
        "host": f"{platform.node()}, {cpu()}", "utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "pins": pins, "commit": a.commit,
        "command": "python3 hidden-zk/exec/nested_grid.py --synth fl2hz-synth --exec fl2hz-exec --elf hidden-zk/nested/guest/nested-guest "
                   "--pins hidden-zk/nested/PINS.json --tokens TOKENS --work DIR --commit COMMIT --out benchmarks/hidden_zk_nested_execute.json",
        "tokens": {"what": "DeepSeek-R1-Distill-Llama-8B token numbers of English prose", "sha256": sha256(a.tokens)},
        "measured": cases,
        "derived": derived,
    }
    a.out.write_text(json.dumps(result, indent=1) + "\n")


main()
