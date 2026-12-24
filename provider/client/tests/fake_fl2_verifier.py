"""Stands in for FL2's verifier with patch 0002: the same options, output and exit codes, on the MAC "proofs" of provider.py."""

import json
import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent)]
from fl2serve_client import scalar, wire
from fl2serve_client.tools import read_export
from provider import Cursor, leaf_of, mac


class Pins:
    forbidden_sys = forbidden_think = ()


def no(why):
    print(f"NO: at the end: {why}")
    sys.exit(1)


def main():
    program, proof, *words = sys.argv[1:]
    options, toy = {}, False
    while words:
        name = words.pop(0)
        if name == "--toy":
            toy = True
        else:
            options.setdefault(name, []).append(words.pop(0))
    if not Path(program).is_file() or not Path(options["--seal"][0]).is_file():
        print("NO VERDICT: a file is missing", file=sys.stderr)
        sys.exit(3)
    try:
        outer = json.loads(Path(proof).read_bytes())
        inner = outer["inner"].encode()
    except (ValueError, KeyError):
        no("the proof is malformed")
    if mac(inner).hex() != outer["mac"]:
        no("line 7, check: the sum differs")
    document = json.loads(inner)
    if "--receipts" in options:
        for own, line in zip(*(Path(options[name][0]).read_text().splitlines() for name in ("--requests", "--receipts")), strict=True):
            check(json.loads(own), json.loads(line), document["export"])
    print("program ints " + "00" * 32 + "\nbatch " + "00" * 32)
    for stack, identity in document["ids"].items():
        print(stack, identity, "44" * 32)
    if "--export-client-inputs" in options:
        Path(options["--export-client-inputs"][0]).write_text(json.dumps(document["export"]))
    print(f"YES TOY UNCERTIFIED: {len(inner)} bytes, 4 checks, 0 requests, 0.1 s")
    sys.exit(0 if toy else 3)


def check(own, line, export):
    x = Cursor(bytes.fromhex(line["receipt"]))
    kind, number, name, lid, salt = x.take(1), x.u32(), x.take(32), x.take(32), x.take(40)
    mask, blind = x.element(), x.take(60)
    facts = read_export(export, number, Pins(), True)
    tape = wire.Tape(len(own["prompt"]), len(own["reply"]), 0, 0, 0, 0, (*own["prompt"], *own["reply"]), own["temperature"], bytes.fromhex(own["seed"]))
    node, m, at = leaf_of(own | {"prompt_len": tape.prompt_len}, own["prompt"] + own["reply"], name, lid, salt, mask, blind), facts.batch.count, number
    while m > 1:
        if at ^ 1 < m:
            other = x.take(32)
            node = wire.H(other + node if at % 2 else node + other)
        at, m = at // 2, (m + 1) // 2
    if kind != b"\0" or number != line["number"] or node != facts.batch.root or x.rest:
        no(f"request {number} does not lead to the batch's root")
    place = facts.row0(number), facts.shared(number)
    if (scalar.scalar_public_turn(facts.batch, tape, line["score"], *place, facts.closing_lag) + mask) % wire.P != facts.value(number):
        no(f"line 90, request {number}, check: the sum differs")


main()
