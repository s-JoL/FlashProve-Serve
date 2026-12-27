"""Writes data/proof.json for proof.rs and wasm.mjs from a prover's run of a synthetic request.

    python3 proof_fixture.py RUN CASE.json      RUN has plonk.bin, public_values.bin and receipt.json; CASE is fl2hz-synth's
"""
import json
import sys
from pathlib import Path

run, case = Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text())
receipt = json.loads((run / "receipt.json").read_text())
assert receipt["program_key"] == json.loads((Path(__file__).parents[1] / "PINS.json").read_text())["program_key"]
fixture = {
    "source": {name: receipt.get(name) for name in ("utc", "host", "command", "versions", "input_sha256", "elf_sha256")},
    "synthetic": case["synthetic"],
    "proof": (run / "plonk.bin").read_bytes().hex(),
    "public_values": (run / "public_values.bin").read_bytes().hex(),
    "record": case["records"][0][0],
    "export": case["exports"][0],
    "digests": case["digests"],
    "index": 0,
}
assert fixture["public_values"] == case["digest"], "the proof is of another case"
(Path(__file__).parent / "data/proof.json").write_text(json.dumps(fixture) + "\n")
