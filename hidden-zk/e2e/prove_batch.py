"""Proves one FL2 batch on the CPU under a toy key of toy.py, checks it as each side would, and exports the client's inputs.

    python prove_batch.py REQUESTS.jsonl OUT [--fl2 FL2] [--key KEY] [--verifier VERIFIER]

or with the environment's FL2SERVE_FL2, FL2SERVE_KEY and FL2SERVE_VERIFIER. FL2 is an unmodified checkout with cpu/ built, KEY is
toy.py's, VERIFIER is FL2's with patch 0002. A line of REQUESTS is {"prompt": [...], "reply": [...], "seed": hex, "temperature": 0..320,
"stops": [...]}, at most as many as the key has slots; fillers take the rest. OUT is new and gets

    proof, keep/, layout    what FL2's verifier reads, public (layout only if the key shares slots)
    export.json             patch 0002's export, written after the verifier's YES
    receipts                PRIVATE: FL2's line for each request, in the order of REQUESTS. It opens the seal of a hidden request
    times.json              seconds of each step, all measured in this run

A line may also have "sys": [start, length], "think": [start, length], their "sys_salt" and "think_salt", and the "context" of its
stage-1 receipt (PROTOCOL.md). If any does, OUT also gets

    hidden.hzin, hidden.json    PRIVATE: the guest's whole input, and for each hidden request its blocks, scalars and digest
"""

import argparse
import fcntl
import json
import os
import platform
import re
import resource
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import reference as R

ASKED = "prompt", "reply", "seed", "temperature"
STACKS = "weights", "safeguard"


def run(words, **more):
    done = subprocess.run([str(x) for x in words], capture_output=True, text=True, **more)
    if done.returncode:
        sys.exit(f"exit {done.returncode}: {words[0]}\n{(done.stdout + done.stderr)[-2000:]}")
    return done.stdout


def verifier_words(verifier, key, folder):
    """FL2's verifier on a proof folder, under the pinned key. It must say YES, with TOY."""
    kit, keep = key / "kit", folder / "keep"
    words = [verifier, kit / "proof.thin", folder / "proof", "--toy", "--seal", kit / "proof.seal"]
    for stack in STACKS:
        words += ["--head", f"{stack}={keep / stack}.proof", "--names", f"{stack}={keep / stack}.names"]
    return words + ["--layout", folder / "layout"] * (folder / "layout").exists()


def dealt(fl2, program, requests, work):
    """The batch as FL2's own batches.py deals it, with its fillers and numbers."""
    (work / "asked").write_text("".join(json.dumps(r) + "\n" for r in requests))
    said = run([sys.executable, "batches.py", program, work / "asked", work / "batches"], cwd=fl2)
    if "can't be proved" in said:
        sys.exit(f"this key does not take every request, by its length, its start token or a token number:\n{said}")
    if (work / "batches/1").exists():
        sys.exit(f"{len(requests)} requests have no room in one batch")
    return work / "batches/0"


def prove(fl2, key, requests, out, work):
    plan, home = key / "plan", key / "plan/0"
    batch = dealt(fl2, plan / "proof.jsonl", requests, work)
    # The toy's kept keys are FL2's test keys (cpu/main.cpp), but each batch draws its own salts and masks. --test-keys would repeat them.
    for name, byte in ("weights", 3), ("master", 2):
        (work / f"{name}.key").write_bytes(bytes([byte]) * 32)
    (work / "replay").mkdir()
    keep, layout = home / "cpu", work / "layout"
    words = [fl2 / "cpu/prove", plan / "proof.jsonl", work / "proof", "--weights", home / "weights", "--keep", keep]
    words += ["--index", keep / "index", "--requests", batch, "--receipts", work / "receipts"]
    words += ["--openings", work / "openings", "--layout", layout, "--model", "functions/ints/model.py", "--replay", work / "replay"]
    words += ["--weights-key", work / "weights.key", "--master-key", work / "master.key"]
    # NEW_FOLDERS is how a program tells FL2's own.py that it began this folder itself, so that calls.py may remove what it has read.
    begun = {"NEW_FOLDERS": json.dumps([os.path.realpath(work)])}
    run(words, cwd=fl2, env={"OMP_NUM_THREADS": str(min(24, os.cpu_count()))} | os.environ | begun)
    shutil.copy(work / "proof", out / "proof")
    if layout.exists() and layout.stat().st_size:
        shutil.copy(layout, out / "layout")
    shutil.copytree(key / "keep", out / "keep")


def checked(verifier, key, requests, out, work):
    """Verifies as the provider, who finds the bits, and then as clients do. Gives FL2's line for each request."""
    words = verifier_words(verifier, key, out)
    bits = dict(re.findall(r"^request (\d+): bits (\d+)$", run([*words, "--openings", work / "openings"]), re.M))
    openings = {r["number"]: r["opening"] for r in map(json.loads, open(work / "openings"))}
    free, lines = [json.loads(x) for x in open(work / "receipts")], []
    for r in requests:
        at = next(i for i, x in enumerate(free) if all(x[name] == r[name] for name in ASKED))
        line = free.pop(at)
        lines.append(line | {"bits": int(bits[str(line["number"])]), "opening": openings[line["number"]]})
    (out / "receipts").touch(mode=0o600)
    (out / "receipts").write_text("".join(json.dumps(x) + "\n" for x in lines))
    said = run([*words, "--receipts", out / "receipts", "--export-client-inputs", out / "export.json"])
    assert said.strip().splitlines()[-1].startswith("YES"), said
    return lines, said


def hidden(settings, export, lines, given):
    """The guest's input for the requests with spans, after the reference has checked every line in full."""
    rows, blocks = [], {}
    for line, r in zip(lines, given):
        coins = R.Coins(export, line["number"])
        R.accepts(coins, line)
        spans = [tuple(r.get(name) or (0, 0)) for name in ("sys", "think")]
        if not any(length for _, length in spans):
            continue
        tape, parts = line["prompt"] + line["reply"], R.receipt_of(line)
        tokens = [tape[start : start + length] for start, length in spans]
        salts = [bytes.fromhex(r[f"{name}_salt"]) if x else R.ZERO for name, x in zip(("sys", "think"), tokens)]
        seals = [R.commit(name, salt, x) if x else R.ZERO for name, salt, x in zip(("system", "think"), salts, tokens)]
        shown = [None if any(a <= t < a + n for a, n in spans) else x for t, x in enumerate(tape)]
        facts = {"number": line["number"], "lid": parts["lid"], "tape": shown, "prompt": len(line["prompt"]), "score": line["score"]}
        facts |= {"seed": bytes.fromhex(line["seed"]), "temperature": line["temperature"], "sys": spans[0], "think": spans[1]}
        facts |= {"sys_commit": seals[0], "stream_commit": seals[1], "context": bytes.fromhex(r["context"])}
        batch = R.batch_block(coins, settings["forbidden_sys"], settings["forbidden_think"])
        block, secret = R.request_block(batch, coins, facts), R.secret_block(parts, *salts, *tokens)
        blocks.setdefault(batch, []).append((block, secret))
        rows.append(
            {"req_id": r.get("req_id"), "number": line["number"], "row0": coins.row0(line["number"]), "lid": parts["lid"].hex()}
            | {"score": line["score"], "value": block[80:96].hex(), "scalar_public": block[96:112].hex()}
            | {"digest": R.H(b"fl2serve.request", block).hex(), "request_block": block.hex(), "secret_block": secret.hex()}
        )
    if not rows:
        return b"", {"requests": []}
    source = R.write_hzin(blocks.items())
    digests, committed = R.execute(source)
    order = [x["digest"] for x in rows]
    assert sorted(order) == sorted(x.hex() for x in digests)
    record = {"batch_blocks": [x.hex() for x in blocks], "requests": rows, "digests": [x.hex() for x in digests], "committed": committed.hex()}
    return source, record


def seal_off(out, settings, lines, given):
    source, record = hidden(settings, json.loads((out / "export.json").read_text()), lines, given)
    for name, data in ("hidden.hzin", source), ("hidden.json", json.dumps(record, indent=1).encode() + b"\n"):
        if source:
            (out / name).touch(mode=0o600)
            (out / name).write_bytes(data)
    return record


def main(requests, out, fl2, key, verifier):
    given = [json.loads(line) for line in open(requests)]
    asked = [{name: r[name] for name in (*ASKED, "stops") if name in r} for r in given]
    settings = json.loads((key / "toy.json").read_text())
    out.mkdir(mode=0o700, parents=True)
    times, clock = {}, time.time()

    def lap(name):
        nonlocal clock
        times[name], clock = round(time.time() - clock, 2), time.time()

    with open(key / "lock", "a") as lock, tempfile.TemporaryDirectory(prefix="prove-", dir=out) as work:
        fcntl.flock(lock, fcntl.LOCK_EX)
        lap("waited")
        prove(fl2, key, asked, out, Path(work))
        lap("prove")
        lines, said = checked(verifier, key, asked, out, Path(work))
        lap("verify twice and export")
    record = seal_off(out, settings, lines, given)
    lap("reference")
    facts = {"utc": time.strftime("%FT%TZ", time.gmtime()), "system": platform.platform(), "cores": os.cpu_count(), "requests": len(given)}
    facts |= {"proof_bytes": (out / "proof").stat().st_size, "seconds": times}
    facts |= {"largest_process_gb": round(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * 1024 / 1e9, 2)}  # Linux counts in KiB.
    (out / "times.json").write_text(json.dumps(facts) + "\n")
    print(said.strip().splitlines()[-1])
    print(f"{len(given)} requests, {len(record['requests'])} with hidden tokens; reference agrees; {times}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("requests", type=Path)
    parser.add_argument("out", type=Path)
    for name in "fl2", "key", "verifier":
        default = os.environ.get(f"FL2SERVE_{name.upper()}")
        parser.add_argument(f"--{name}", type=Path, default=default, required=default is None)
    args = parser.parse_args()
    main(args.requests, args.out.resolve(), *(Path(x).resolve() for x in (args.fl2, args.key, args.verifier)))
