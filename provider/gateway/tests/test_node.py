"""fl2serve.node around a stand-in for hidden-zk/prover/run_node.py with the same options and the same folders."""

import subprocess
import sys

RUNNER = """
import argparse, os, pathlib, sys
parser = argparse.ArgumentParser()
parser.add_argument("cases", nargs="+")
for name in "elf", "key", "label":
    parser.add_argument("--" + name, required=True)
args = parser.parse_args()
name, path = args.cases[0].split("=", 1)
print("progress goes to the log")
os.chdir("/")  # as the prover itself starts in a folder of its own
assert pathlib.Path(args.elf).read_bytes() == b"program"
os.chdir(pathlib.Path(__file__).parent)
assert args.key == "0x12" and os.stat(path).st_mode & 0o777 == 0o600
data = pathlib.Path(path).read_bytes()
if data == b"bad":
    sys.exit(1)
out = pathlib.Path("run", args.label, name)
out.mkdir(parents=True)
(out / "plonk.bin").write_bytes(b"proof of " + data)
"""


def test_a_round_on_the_node(tmp_path):
    (base := tmp_path / "base dir").mkdir()
    (memory := tmp_path / "shm").mkdir()
    (base / "run_node.py").write_text(RUNNER)
    (base / "guest").write_bytes(b"program")
    source, proof = tmp_path / "x.hzin", tmp_path / "hidden.plonk"
    words = [sys.executable, "-m", "fl2serve.node", "--base", base, "--elf", "guest", "--key", "0x12", "--python", sys.executable]
    words += ["--memory", memory, source, proof]
    source.write_bytes(b"\0\xff witness")
    subprocess.run(words, check=True)
    assert proof.read_bytes() == b"proof of \0\xff witness" and not list(memory.iterdir())
    proof.unlink()
    source.write_bytes(b"bad")
    assert subprocess.run(words).returncode and not proof.exists() and not list(memory.iterdir())
