"""The --turn of FL2's run/setup.py on a node with one card: one GPU command under the lock, measured.

    python turn.py OUT LOCK COMMAND ...

OUT/gpu.jsonl gets one line for each command that ends (engine/measure.py's summary), OUT/samples.jsonl a line each 0.1 s, with the command's number.
The command stays in this process group and inherits the locks that FL2 hands on. FL2 signals the group, so this process only waits for the command's end.
"""

import fcntl
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1])]
import measure


def named(words):
    """The prover's program, or what else runs."""
    for i, word in enumerate(words):
        if word.endswith("/build/prove"):
            return words[i + 1].partition("/programs/")[2] or words[i + 1].lstrip("-")
    return words[words.index("-m") + 1] if "-m" in words else Path(words[0]).name


def main(out, lock, *command):
    out, asked = Path(out), time.time()
    with open(lock, "a") as gate:
        fcntl.flock(gate, fcntl.LOCK_EX)
        os.set_inheritable(gate.fileno(), True)  # The lock lasts as long as the command, even if this process is killed.
        waited, sampler = time.time() - asked, measure.Sampler([out])
        sampler.start()
        time.sleep(0.5)
        begun, utc = time.monotonic_ns(), time.strftime("%FT%TZ", time.gmtime())
        process = subprocess.Popen(command, close_fds=False)
        sampler.pid = process.pid
        [signal.signal(x, lambda *_: None) for x in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)]
        code = process.wait()
        ended = time.monotonic_ns()
        sampler.stop()
    with open(out / "gpu.jsonl", "a") as file:
        number = sum(1 for _ in open(file.name))
        row = {"number": number, "program": named(command), "second time": "--shift" in command, "exit": code, "utc": utc, "waited_for_lock_s": round(waited, 1)}
        wall = (ended - begun) / 1e9
        file.write(json.dumps(row | (measure.summary(sampler.rows, begun, ended, [out]) if wall > 0.5 else {"wall_s": round(wall, 3)})) + "\n")
    with open(out / "samples.jsonl", "a") as file:
        file.writelines(json.dumps({"number": number} | x) + "\n" for x in sampler.rows)
    sys.exit(code if code >= 0 else 128 - code)


if __name__ == "__main__":
    main(*sys.argv[1:])
