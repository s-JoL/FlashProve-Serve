"""Stands in for fl2hz on the MAC "proofs" of provider.py. Its blocks come from this package, so they cross-check nothing."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent)]
from fl2serve_client import wire
from fl2serve_client.audit import own_blocks
from fl2serve_client.tools import read_export
from provider import fake_plonk


def block(options):
    record, export = (json.loads(Path(options[name]).read_text()) for name in ("--record", "--export"))
    sets = SimpleNamespace(forbidden_sys=tuple(record["forbidden_sys"]), forbidden_think=tuple(record["forbidden_think"]))
    if "spans" in record:  # a turn of a nested chat, in version 2
        spans = tuple(wire.Span(x["kind"], x["start"], x["len"], bytes.fromhex(x["commit"])) for x in record["spans"])
        given = tuple(record["public_tokens"]), record["temperature"], bytes.fromhex(record["seed"])
        stage1 = SimpleNamespace(turn=wire.TurnTape(record["prompt_len"], record["reply_len"], spans, *given), context=bytes.fromhex(record["context"]))
        return said(*own_blocks(stage1, record | {"v": 2}, read_export(export, record["number"], sets, True)))
    names = "prompt_len", "reply_len", "sys_start", "sys_len", "think_start", "think_len"
    tape = wire.Tape(*(record[name] for name in names), tuple(record["public_tokens"]), record["temperature"], bytes.fromhex(record["seed"]))
    stage1 = SimpleNamespace(tape=tape, receipt=record, context=bytes.fromhex(record["context"]))
    return said(*own_blocks(stage1, record, read_export(export, record["number"], sets, True)))


def said(batch_block, own):
    return {"batch_block": batch_block.hex(), "request_block": own.hex(), "digest": wire.request_digest(own).hex()}


def verify(options, proof):
    if Path(proof).read_bytes() != fake_plonk(bytes.fromhex(options["--public-values"])):
        return {"verdict": "REJECT", "reason": "the proof does not verify"}
    return {}


command, *words = sys.argv[1:]
proof = words.pop(0) if command == "verify" else None
options = dict(zip(words[::2], words[1::2], strict=True))
answer = {"verdict": "ACCEPT"} | (block(options) if command == "block" else verify(options, proof))
print(json.dumps(answer))
sys.exit(answer["verdict"] != "ACCEPT")
