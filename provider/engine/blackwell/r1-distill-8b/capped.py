"""capped.py GB LOG COMMAND ...: runs it in a session of its own, writes LOG, and kills it if its processes hold more than GB of memory.
LOG.peak says the most they held together, when, and by which processes."""

import os
import signal
import subprocess
import sys
import time

limit, log, begun, most = float(sys.argv[1]) * 1e9, open(sys.argv[2], "w"), time.time(), 0
process = subprocess.Popen(sys.argv[3:], stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
while process.poll() is None:
    held = {}
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            if os.getsid(int(pid)) == process.pid:
                words = open(f"/proc/{pid}/cmdline").read().split("\0")
                held[pid] = 4096 * int(open(f"/proc/{pid}/statm").read().split()[1]), " ".join(words)[:160]
        except (OSError, IndexError):
            pass
    if (total := sum(n for n, _ in held.values())) > most:
        most, large = total, sorted(held.values())[:-4:-1]
        with open(sys.argv[2] + ".peak", "w") as file:
            print(f"{most / 1e9:.2f} GB at {time.time() - begun:.0f} s", *(f"  {n / 1e9:.2f} {name}" for n, name in large), sep="\n", file=file)
    if total > limit:
        os.killpg(process.pid, signal.SIGKILL)
        print("KILLED: over the limit", file=log)
    time.sleep(1)
print(f"exit {process.returncode}, {most / 1e9:.2f} GB at most, {time.time() - begun:.0f} s", file=log)
sys.exit(process.returncode if process.returncode >= 0 else 128 - process.returncode)
