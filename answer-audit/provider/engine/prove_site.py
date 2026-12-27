"""The gateway's `prove` command for a site of FlashProve 2 on a GPU node: one batch by the site's own run/prove.py.

    python prove_site.py REQUESTS OUT --fl2 FL2 --site SITE [--tokens N] [--lock FILE ...] [--python PY] [--meter PY] [--times DIR] [--kept DIR]
    python prove_site.py REQUESTS OUT --ssh HOST [--env FILE] ...        the same on HOST: all other paths are HOST's, but for --times

FL2 has patches/flashprove2-v2 and build/prove, and `./build.sh proved road verifier` has run there: run/prove.py holds back what the clients' check doesn't
take. SITE is of its run/setup.py, whose $XDG_STATE_HOME this program needs too (own.py), from the gateway's environment or from --env.
A line of REQUESTS is the gateway's: prompt, reply, seed, temperature, stops, and for a nested key chat and common. OUT is new and gets what
hidden-zk/e2e/prove_batch.py gives for a toy:

    proof, keep/, layout    what FL2's verifier reads, public (layout only if the key shares slots)
    export.json             patch 0002's export, by FL2's verifier after its YES
    receipts                PRIVATE: FL2's line for each request, in the order of REQUESTS, with its bits and opening
    times.json              seconds, bytes, what the prover says of its batches, and measure.py's receipt; no contents of any request. The prover reserves
                            nearly the whole card, which is NVML's number; gb_a_card is what the program fills of it, by the prover's own plan

It ends with an error, and leaves no OUT, if any request got no receipt, or if FL2 used a linked copy of the weights, whose links clients don't read yet.

--tokens books the site's shortest room that takes requests of N tokens, for all of them; else run/prove.py books by the longest reply, or by "limit".
A class key may name the model's start token by a number of its own (131071 for Llama 3's 128000). Requests may have either; the receipts repeat the request's.
It gives two tokens each other's number too (3775 and that of "No"). A request with one of them is refused, unless --numbered says that the service uses the
key's numbers all along: its [model] folder is of numbered.py, and it has [upstream] swap.
--lock, once or more, is held (flock) while run/prove.py runs. --python has FL2's packages, --meter has pynvml. --times keeps a copy of times.json
there. --kept keeps a copy of OUT, which is as PRIVATE as the requests, for hidden-zk/e2e/chat_closure.py.

--without-ecc sets PROVE_WITHOUT_ECC=1, which a prover with patches/flashprove2-v2/blackwell/0005-ecc-off needs on a card whose ECC is off. A fault of the
card's memory can spoil a proof there; nothing leaves this program that FL2's verifier hasn't said YES to.
"""

import argparse
import contextlib
import fcntl
import json
import os
import platform
import re
import resource
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
KEYS = "prompt", "reply", "seed", "temperature"
STACKS = "weights", "safeguard"
SHIPPED = "prove_site.py", "measure.py", "telemetry.py"
THERE = "fl2", "site", "kept", "tokens", "python", "meter", "idle"  # options that HOST takes, besides the flags


def lines(path):
    return [json.loads(x) for x in open(path)]


def write(path, rows):
    path.touch(mode=0o600)
    path.write_text("".join(json.dumps(x) + "\n" for x in rows))


def run(words, **more):
    done = subprocess.run([str(x) for x in words], capture_output=True, text=True, **more)
    if done.returncode:
        sys.exit(f"exit {done.returncode}: {words[0]}\n{(done.stdout + done.stderr)[-2000:]}")
    return done.stdout


def in_its_numbers(chat, requests, numbered=False):
    """The requests with the key's own start token, for all tokens as the key numbers them. `numbered`: they come from a service that uses those numbers."""
    if not numbered and (moved := {t for r in requests for t in r["prompt"] + r["reply"]} & {*chat["moved"]}):
        sys.exit(f"the site gives tokens {chat['moved']} each other's number (run/text.py), and a request holds {sorted(moved)}")
    if odd := {r["prompt"][0] for r in requests} - {chat["start"], chat["own_start"]}:
        sys.exit(f"a prompt begins with {sorted(odd)}, not with the start token")
    return [r | {"prompt": [chat["start"], *r["prompt"][1:]]} for r in requests]


def apart(requests):
    """run/prove.py takes all requests without a "chat" for turns of one, and a key that nests lets those share their first rows. Here each is alone."""
    return [{"chat": f"alone {i}"} | r for i, r in enumerate(requests)]


def told_by_prover(texts):
    """What build/prove says: ms and bytes of each batch, FL2's trials among them, seconds to load, and the GB that the program fills on each card."""
    found = lambda pattern: [x for text in texts for x in re.findall(pattern, text, re.M)]
    batches = [{"batch": int(a), "ms": float(b), "bytes": int(c)} for a, b, c in found(r"^batch (\d+): ([\d.]+) ms, (\d+) bytes")]
    room, loaded = found(r"^\d+ instructions, ([\d.]+) GB a card"), found(r"^loaded in ([\d.]+) s")
    return {"batches": batches, "loaded_s": [*map(float, loaded)], "gb_a_card": max(map(float, room), default=None)}


@contextlib.contextmanager
def listening(private):
    """The prover's logs, which run/prove.py erases at its end."""
    found, over, starts = {}, threading.Event(), lambda: {*private.glob("turn.*/start*")}
    earlier = starts()

    def look():
        for path in starts() - earlier:
            with contextlib.suppress(OSError):
                if (text := (path / "log").read_text(errors="replace")).strip():  # An erased file is empty or zero.
                    found[str(path)] = max(found.get(str(path), ""), text, key=len)

    def watch():
        while not over.wait(0.05):
            look()

    (thread := threading.Thread(target=watch, daemon=True)).start()
    try:
        yield found
    finally:
        over.set()
        thread.join()


def metered(o, work, command):
    """Runs the command in FL2's root, under all locks and measure.py. Gives its exit code, what it said, and the measurements."""
    receipt, begun = work / "measure.json", time.time()
    words = [o.meter, HERE / "measure.py", "--idle", o.idle, "--disk", work, "--git", o.fl2, receipt, "--", *command]
    with contextlib.ExitStack() as stack:
        for path in o.lock:
            fcntl.flock(stack.enter_context(open(path, "a")), fcntl.LOCK_EX)
        waited = round(time.time() - begun, 2)
        with listening(o.site / "private") as logs:
            done = subprocess.run([str(x) for x in words], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, cwd=o.fl2)
    if not receipt.exists():
        sys.exit(f"measure.py failed:\n{done.stdout[-2000:]}")
    return done.returncode, done.stdout, json.loads(receipt.read_text()) | {"waited_for_locks_s": waited, "prover": told_by_prover(logs.values())}


def by_site(o, asked, work, out):
    """Gives FL2's lines, the kit's files as (folder, prefix), whether it is a toy, and the measurements."""
    private = o.site / "private"
    if o.tokens:
        asked = [r | {"limit": o.tokens - len(r["prompt"])} for r in asked]
    write(work / "requests", asked)
    code, said, told = metered(o, work, [o.python, "run/prove.py", o.site, work / "requests", work / "made", "--given"])
    if code == 2:
        sys.exit("a request came back without a receipt, so this batch is worth nothing:\n" + "\n".join(x for x in said.splitlines() if x.startswith("Line ")))
    if code:
        sys.exit(f"run/prove.py ended with {code}:\n{said[-2000:]}")
    made = work / "made/verifier"
    for name in "proof", "layout":
        (made / name).exists() and shutil.move(made / name, out / name)
    if links := [x.name for x in (made / "keep").glob("*.link")]:
        sys.exit(f"the site is at a linked copy of its weights ({links}), and the client's tools take no links yet")
    (out / "keep").mkdir()
    for name in (f"{stack}.{ending}" for stack in STACKS for ending in ("proof", "names")):
        shutil.copyfile(made / "keep" / name, out / "keep" / name)
    prefix = f"{room.read_text().strip()}." if (room := made / "room").exists() else ""
    toy = json.loads((private / "site.json").read_text())["toy"]
    return lines(made / "receipts"), (private / "kit", prefix), toy, told


def verifier_words(fl2, kit, folder, toy):
    """FL2's verifier on OUT, with what a client has: the kit and OUT's public files."""
    (home, prefix), keep = kit, folder / "keep"
    words = [fl2 / "verifier/target/release/verifier", home / f"{prefix}proof.thin", folder / "proof", "--seal", home / f"{prefix}proof.seal"]
    for stack in STACKS:
        words += ["--head", f"{stack}={keep / stack}.proof", "--names", f"{stack}={keep / stack}.names"]
    return words + ["--layout", folder / "layout"] * (folder / "layout").exists() + ["--toy"] * bool(toy)


def prove(o):
    given = lines(o.requests)
    if not given:
        sys.exit("REQUESTS is empty")
    asked = apart(in_its_numbers(json.loads((o.site / "text/chat.json").read_text()), given, o.numbered))
    o.out.mkdir(mode=0o700, parents=True)
    done = False
    try:
        with tempfile.TemporaryDirectory(prefix=".prove-", dir=o.out) as work:
            work = Path(work)
            found, kit, toy, told = by_site(o, asked, work, o.out)
            same = lambda r: [r[key] for key in KEYS]
            if len(found) != len(asked) or any(same(line) != same(r) for line, r in zip(found, asked)):
                have = [same(x) for x in found]
                sys.exit(f"{len(found)} receipts for {len(asked)} requests; none for line {[i for i, r in enumerate(asked, 1) if same(r) not in have]}")
            write(work / "own", found)
            clock = time.time()
            words = [*verifier_words(o.fl2, kit, o.out, toy), "--receipts", work / "own", "--export-client-inputs", o.out / "export.json"]
            last = run(words).strip().splitlines()[-1]
            verified = time.time() - clock
            if not last.startswith("YES" if toy else "YES:"):
                sys.exit(f"FL2's verifier: {last}")
            write(o.out / "receipts", [line | {"prompt": r["prompt"]} for line, r in zip(found, given)])
        prover = told.pop("prover")
        seconds = {"waited": told.pop("waited_for_locks_s"), "prove": round(told["wall_s"], 2), "verify and export": round(verified, 2)}
        facts = {"utc": told["utc"], "system": platform.platform(), "cores": len(os.sched_getaffinity(0)), "requests": len(given)}
        facts |= {"tokens": sum(len(r["prompt"] + r["reply"]) for r in given), "proof_bytes": (o.out / "proof").stat().st_size, "seconds": seconds}
        facts |= {"largest_process_gb": round(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * 1024 / 1e9, 2), "toy": toy, "verifier": last}
        facts |= {"room": kit[1].rstrip("."), "ecc": told["machine"]["ecc"], "prover": prover, "measure": told}
        facts["measure"]["command"] = [Path(x).name if x.startswith("/") else x for x in told["command"]]  # The paths are the site's own.
        (o.out / "times.json").write_text(json.dumps(facts) + "\n")
        done = True
    finally:
        done or shutil.rmtree(o.out, ignore_errors=True)
    if o.kept:
        o.kept.mkdir(mode=0o700, parents=True, exist_ok=True)
        shutil.copytree(o.out, home := o.kept / time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))
        shutil.copyfile(o.requests, home / "requests")
    print(f"{last}\n{len(given)} requests, all with receipts; {seconds}; {prover}")


REMOTE = """
set -e
umask 077
d=$(mktemp -d)
trap 'rm -rf "$d"' EXIT
trap 'exit 1' HUP INT TERM
tar -C "$d" -xf -
{env}
python3=$(command -v python3 || command -v python)
"$python3" "$d/prove_site.py" "$d/requests" "$d/out" {words} >&2
tar -C "$d/out" -cf - .
"""


def over_ssh(o):
    o.out.mkdir(mode=0o700, parents=True)
    words = [word for name in THERE if getattr(o, name) is not None for word in (f"--{name}", str(getattr(o, name)))]
    words += [word for path in o.lock for word in ("--lock", path)] + ["--without-ecc"] * o.without_ecc + ["--numbered"] * o.numbered
    done = False
    try:
        with tempfile.TemporaryDirectory(prefix=".ship-", dir=o.out) as folder:
            folder = Path(folder)
            for name in SHIPPED:
                shutil.copy(next(x for x in (HERE / name, HERE.parent / "gateway/bench" / name) if x.exists()), folder / name)
            shutil.copyfile(o.requests, folder / "requests")
            pack, env = ["tar", "-C", folder, "--no-xattrs", "-cf", "-", *SHIPPED, "requests"], os.environ | {"COPYFILE_DISABLE": "1"}
            source = subprocess.Popen(pack, stdout=subprocess.PIPE, env=env)
            script = REMOTE.format(env=f". {shlex.quote(o.env)}" if o.env else "", words=shlex.join(words))
            with open(folder / "back", "wb") as back:
                code = subprocess.run(["ssh", "-o", "BatchMode=yes", o.ssh, script], stdin=source.stdout, stdout=back).returncode
            if code:
                sys.exit(f"{o.ssh}: exit {code}")
            run(["tar", "-C", o.out, "-xf", folder / "back"])
        done = True
    finally:
        done or shutil.rmtree(o.out, ignore_errors=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    parser.add_argument("requests", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--ssh", metavar="HOST")
    parser.add_argument("--env", help="with --ssh: a file that HOST's shell sources first")
    parser.add_argument("--times", type=Path)
    for name in "--fl2", "--site", "--kept":
        parser.add_argument(name, type=Path, required=name != "--kept")
    parser.add_argument("--without-ecc", action="store_true")
    parser.add_argument("--tokens", type=int)
    parser.add_argument("--numbered", action="store_true")
    parser.add_argument("--lock", action="append", default=[])
    parser.add_argument("--python")
    parser.add_argument("--meter")
    parser.add_argument("--idle", type=float, default=2.0, help="seconds of the idle card ahead of the prover, under the lock")
    o, _ = parser.parse_args(), os.umask(0o077)
    if o.ssh:
        o.out = o.out.resolve()
        over_ssh(o)
    else:
        for name in "requests", "out", "fl2", "site", "kept":
            getattr(o, name) and setattr(o, name, getattr(o, name).resolve())
        o.python, o.meter = o.python or sys.executable, o.meter or o.python or sys.executable
        os.environ["PATH"] = f"{Path(o.python).parent}:{os.environ['PATH']}"  # FL2 calls python3 itself.
        if o.without_ecc:
            os.environ["PROVE_WITHOUT_ECC"] = "1"
        prove(o)
    if o.times:
        o.times.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(o.out / "times.json", o.times / f"{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.fl2.json")


if __name__ == "__main__":
    main()
