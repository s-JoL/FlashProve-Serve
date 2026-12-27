"""[audit] hide for hidden-zk/prover/run_node.py, on this machine or on a GPU node by ssh.

    python -m fl2serve.node [--ssh HOST] --base DIR --elf hidden-guest --key 0x... [--lock FILE] INPUT PROOF

The witness goes through a pipe into the node's memory file system and never to one of its disks. The proof comes back the same way.
"""

import argparse
import os
import shlex
import subprocess
import sys
from pathlib import Path

SCRIPT = """
set -e
umask 077
cd {base}
elf=$(realpath {elf})
folder=$(mktemp -d {memory}/fl2serve.XXXXXX)
trap 'rm -rf "$folder"' EXIT
trap 'exit 1' HUP INT TERM
cat > "$folder/input.hzin"
{python} run_node.py --elf "$elf" --key {key} --label {label} {lock} round="$folder/input.hzin" >&2
cat run/{label}/round/plonk.bin
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("input", type=Path)
    parser.add_argument("proof", type=Path)
    parser.add_argument("--ssh", metavar="HOST")
    parser.add_argument("--base", required=True, help="where run_node.py, dist/ and plonk/ lie")
    parser.add_argument("--elf", required=True, help="from --base, or a whole path")
    parser.add_argument("--key", required=True)
    parser.add_argument("--python", default="python3", help="the node's, with pynvml")
    parser.add_argument("--lock", help="run_node.py's, if the card's own lock is held by whoever runs this")
    parser.add_argument("--memory", default="/dev/shm", help=argparse.SUPPRESS)
    args = parser.parse_args()
    names = {name: shlex.quote(getattr(args, name)) for name in ("base", "elf", "key", "python", "memory")}
    lock = f"--lock {shlex.quote(args.lock)}" if args.lock else ""
    script = SCRIPT.format(label=f"round-{os.urandom(8).hex()}", lock=lock, **names)
    remote = ["ssh", "-o", "BatchMode=yes", args.ssh, script] if args.ssh else ["sh", "-c", script]
    with open(args.input, "rb") as source:
        done = subprocess.run(remote, stdin=source, stdout=subprocess.PIPE)
    if done.returncode or not done.stdout:
        sys.exit(done.returncode or 1)
    args.proof.write_bytes(done.stdout)


if __name__ == "__main__":
    main()
