"""The equation and the blocks of turns that share spans: against a real nested batch, and against FL2's rows on random trees.

data/fl2_toy_nested.* is a batch of 7 made-up chats that FL2's CPU prover made under a toy key and FL2's verifier accepted and exported (with the
patch that adds "depths"). The .hzin file is the guest's input for its 14 turns that hide something, which hidden-zk/nested accepts.
"""

import json
import random
from pathlib import Path

import pytest

from fl2serve_client import scalar, wire
from fl2serve_client.tools import read_export
from fl2serve_client.verdict import Unsettled
from nested_provider import guest_2, read_request
from provider import Cursor
from test_wire import NoSets

DATA = Path(__file__).parent / "data"
COMMITTED = "763b809c4042aff5da24f37c792db7bac88781cc0c610c5fde0f51930b1c321b"  # by hidden-zk/nested on the same input


def toy():
    export = json.loads((DATA / "fl2_toy_nested.export.json").read_text())
    lines = [json.loads(line) for line in (DATA / "fl2_toy_nested.receipts.jsonl").read_text().splitlines()]
    return export, {line["number"]: line for line in lines}, wire.read_hzin((DATA / "fl2_toy_nested.hzin").read_bytes())


class ToySets:
    forbidden_sys, forbidden_think = (1241, 1242, 1243, 1244, 1245), (1243, 1244)


def test_blocks_of_a_real_nested_batch():
    """Byte for byte those that the Rust guest accepted: place, shared rows, value, scalar and spans of 14 turns."""
    export, lines, strings = toy()
    blocks = [read_request(x) | {"raw": x} for x in strings if x.startswith(wire.VERSION_2)]
    assert len(blocks) == 14 and sum(block["shared"] > 0 for block in blocks) == 8 and guest_2(strings).hex() == COMMITTED
    for block in blocks:
        line, facts = lines[block["number"]], read_export(export, block["number"], ToySets, True)
        tokens, opened = line["prompt"] + line["reply"], Cursor(bytes.fromhex(line["receipt"])[37:])
        lid, _, mask = opened.take(32), opened.take(40), opened.element()
        inside = {t for x in block["spans"] for t in range(x.start, x.start + x.length)}
        public = tuple(x for t, x in enumerate(tokens) if t not in inside)
        tape = wire.TurnTape(len(line["prompt"]), len(line["reply"]), block["spans"], public, line["temperature"], bytes.fromhex(line["seed"]))
        place = facts.row0(block["number"]), facts.shared(block["number"])
        known = scalar.scalar_public_turn(facts.batch, tape, line["score"], *place, facts.closing_lag)
        assert facts.batch.block() in strings
        assert block["raw"] == wire.request_block_2(facts.batch.digest(), block["number"], *place, lid, facts.value(block["number"]), known, tape, block["context"])
        secret = scalar.hidden_sum_turn(facts.batch, tape, [(t, tokens[t]) for t in sorted(inside)], *place)
        assert (known + secret + mask - facts.value(block["number"])) % wire.P == 0


def test_every_turn_of_the_real_batch_without_hidden_tokens():
    export, lines, _ = toy()
    for number, line in lines.items():
        facts = read_export(export, number, NoSets(), True)
        tape = wire.Tape(len(line["prompt"]), len(line["reply"]), 0, 0, 0, 0, (*line["prompt"], *line["reply"]), line["temperature"], bytes.fromhex(line["seed"]))
        mask = int.from_bytes(bytes.fromhex(line["receipt"])[109:125], "little")
        known = scalar.scalar_public_turn(facts.batch, tape, line["score"], facts.row0(number), facts.shared(number), facts.closing_lag)
        assert (known + mask - facts.value(number)) % wire.P == 0


def tree(rng, spans):
    """Turns in preorder: first span, shared spans, own ones. A turn may share up to as many as the span ahead of it is deep."""
    turns, s, deep = [], 0, -1
    while s < spans:
        shared, own = rng.randint(0, deep + 1), rng.randint(1, min(3, spans - s))
        turns.append((s, shared, own))
        s, deep = s + own, shared + own - 1
    return turns


@pytest.mark.parametrize("seed", range(4))
def test_random_trees(seed):
    """The client's part and the guest's part against FL2's client, which lays five numbers for each row of the slot and weighs them."""
    rng = random.Random(seed)
    vocabulary, wide, P = 40, 32, wire.P
    coins = lambda n: tuple(rng.randrange(1, P) for _ in range(n))
    seen = 0
    for _ in range(40):
        spans = rng.randint(2, 9)
        batch = wire.Batch(spans, bytes(32), coins(8), vocabulary, coins(spans), coins(wide), coins(5), coins(8), (), ())
        weights, slot, turns = scalar.Weights(batch), [rng.randrange(vocabulary) for _ in range(wide * spans)], tree(rng, spans)
        depth = [shared + i for _, shared, own in turns for i in range(own)]
        for s, shared, own in turns:
            path = [max(k for k in range(s + own) if depth[k] == d) for d in range(shared + own)]
            assert path[shared:] == [*range(s, s + own)]
            x = [slot[wide * path[t // wide] + t % wide] for t in range(wide * (shared + own) - rng.randrange(4))]
            p, n = rng.randint(max(2, wide * shared + 1), len(x) - 1), len(x)
            lag, score, temperature, draw = rng.randint(0, 1), [rng.randrange(99), rng.randrange(9), rng.randrange(2)], rng.choice([0, 179, 256]), rng.randbytes(32)
            if wide * (s - shared) + n - 2 + lag >= wide * spans:
                continue

            rows = [[0] * 5 for _ in slot]
            for t in range(wide * shared):
                rows[t] = [x[t], 0, 0, 0, 0]
            for t in range(wide * shared, n):
                after, judged, noises = x[t + 1] if t + 1 < n else 0, p - 1 <= t <= n - 2, [scalar.noise(draw, t, v, temperature) for v in range(vocabulary)]
                gaps = sum(weights.w[v] * (noises[v] - noises[after] + (v < after)) for v in range(vocabulary)) if judged else 0
                rows[wide * (s - shared) + t] = [x[t], after, judged, score[2] * (t == n - 2), gaps]
            value = batch.k[0] * score[0] + batch.k[1] * score[1] + batch.k[7] * weights.row(wide * (s - shared) + n - 2 + lag)
            value += sum(weights.row(i) * sum(a * b for a, b in zip(batch.k[2:7], row)) for i, row in enumerate(rows))

            a, b, c = sorted(rng.sample(range(p, n + 1), 2)) + [rng.randint(2, p)]  # a thought and a system prompt
            hidden = {t: x[t] for t in (*range(1, c), *range(a, b))}
            spans_ = wire.Span(wire.SYSTEM, 1, c - 1, bytes(32)), wire.Span(wire.THOUGHT, a, b - a, bytes(32))
            tape = wire.TurnTape(p, n - p, spans_, tuple(v for t, v in enumerate(x) if t not in hidden), temperature, draw)
            place = wide * s, wide * shared
            known = scalar.scalar_public_turn(batch, tape, score, *place, lag, weights)
            assert (known + scalar.hidden_sum_turn(batch, tape, hidden.items(), *place, weights) - value) % P == 0
            for other in {0, shared - 1, shared + 1} - {shared}:
                if 0 <= other <= s and wide * other < p and s - other + -(-(n + lag) // wide) <= spans:
                    moved = wide * s, wide * other
                    wrong = scalar.scalar_public_turn(batch, tape, score, *moved, lag, weights) + scalar.hidden_sum_turn(batch, tape, hidden.items(), *moved, weights)
                    assert (wrong - value) % P != 0
                    seen += 1
    assert seen > 20


def test_a_turn_that_shares_nothing_is_version_1s():
    export, lines, _ = toy()
    line, facts = lines[0], read_export(export, 0, NoSets(), True)
    tape = wire.Tape(54, 30, 1, 3, 54, 5, (*line["prompt"][:1], *line["prompt"][4:], *line["reply"][5:]), line["temperature"], bytes.fromhex(line["seed"]))
    turn = tape.turn(b"\1" * 32, b"\2" * 32)
    assert turn.tokens() == tape.tokens() and [x.kind for x in turn.spans] == [wire.SYSTEM, wire.THOUGHT]
    for row0 in 0, 64:
        assert scalar.scalar_public_turn(facts.batch, turn, [0, 0, 1], row0, 0, 6) == scalar.scalar_public(facts.batch, tape, [0, 0, 1], row0, 6)


def test_malformed_turns_are_refused():
    span = lambda kind, start, length: wire.Span(kind, start, length, bytes(32))
    whole = span(1, 1, 2), span(2, 4, 1), span(2, 5, 1), span(3, 8, 2)
    good = dict(prompt_len=8, reply_len=3, spans=whole, public_tokens=(5,) * 5, temperature=0, seed=bytes(32))
    assert wire.TurnTape(**good).tokens() == [5, None, None, 5, None, None, 5, 5, None, None, 5]
    for change in (
        {"spans": ()}, {"spans": (span(1, 0, 2), *whole[1:])}, {"spans": (whole[1], whole[0], *whole[2:])}, {"spans": (*whole[:3], span(3, 7, 2))},
        {"spans": (*whole[:3], span(3, 10, 2))}, {"spans": (whole[0], span(2, 2, 1), *whole[2:])}, {"spans": (*whole[:3], span(4, 8, 2))},
        {"spans": (span(1, 1, 2), span(1, 4, 1), *whole[2:])}, {"spans": (span(1, 1, 0), *whole[1:]), "public_tokens": (5,) * 7},
        {"public_tokens": (5,) * 6}, {"reply_len": 0}, {"temperature": 321}, {"seed": b""},
    ):
        with pytest.raises(ValueError):
            wire.TurnTape(**good | change)


def test_places_outside_the_slot_are_refused():
    export, lines, _ = toy()
    facts, line = read_export(export, 0, NoSets(), True), lines[0]
    tape = wire.Tape(54, 30, 0, 0, 0, 0, (*line["prompt"], *line["reply"]), 0, bytes(32))
    for row0, shared in (32, 64), (64, 64), (33, 32), (64, 31), (64, -32), (384 - 32, 0):
        with pytest.raises(ValueError):
            scalar.scalar_public_turn(facts.batch, tape, [0, 0, 1], row0, shared, 6)


def test_depths_of_an_export():
    export, *_ = toy()
    (line,) = export["lines"]
    read = lambda depths: read_export(export | {"lines": [line | {"depths": depths}]}, 6, NoSets(), True)
    assert read_export(export, 6, NoSets(), True).shared(6) == 64
    assert read(None).depths is None and read(None).shared(6) == 0
    flat = read_export(export | {"lines": [{key: value for key, value in line.items() if key != "depths"}]}, 6, NoSets(), True)
    assert flat.depths is None and flat.shared(6) == 0
    for depths in line["depths"][1:], [-1] * 72, ["0"] * 72, [True] * 72, 5:
        with pytest.raises(Unsettled, match="export_malformed"):
            read(depths)
