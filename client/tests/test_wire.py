"""The equation against real batches that FL2's CPU prover made and FL2's verifier exported (patch 0002)."""

import json
from hashlib import sha256
from pathlib import Path

import pytest

from fl2serve_client import scalar, wire
from fl2serve_client.tools import read_export
from provider import Cursor, leaf_of

DATA = Path(__file__).parent / "data"


class NoSets:
    forbidden_sys = forbidden_think = ()


def real_batch(name):
    line = json.loads((DATA / f"fl2_toy_{name}.receipt.json").read_text())
    facts = read_export(json.loads((DATA / f"fl2_toy_{name}.export.json").read_text()), line["number"], NoSets(), True)
    x = Cursor(bytes.fromhex(line["receipt"]))
    x.take(5)
    opened = dict(name=x.take(32), lid=x.take(32), salt=x.take(40), mask=x.element(), blind=x.take(60), path=x.rest)
    return line, facts, opened


def tape_of(line, **spans):
    tokens, hidden = line["prompt"] + line["reply"], set()
    for kind in ("sys", "think"):
        start, length = spans.get(kind, (0, 0))
        hidden |= {*range(start, start + length)}
    public = tuple(x for i, x in enumerate(tokens) if i not in hidden)
    places = (*spans.get("sys", (0, 0)), *spans.get("think", (0, 0)))
    tape = wire.Tape(len(line["prompt"]), len(line["reply"]), *places, public, line["temperature"], bytes.fromhex(line["seed"]))
    return tape, [(i, tokens[i]) for i in sorted(hidden)]


@pytest.mark.parametrize("name", ["greedy", "sampled"])
def test_public_part_is_fl2s_own_value(name):
    line, facts, opened = real_batch(name)
    tape, _ = tape_of(line)
    public = scalar.scalar_public(facts.batch, tape, line["score"], facts.row0(0), facts.closing_lag)
    assert (public + opened["mask"]) % wire.P == facts.value(line["number"])
    assert scalar.is_listed(line["score"], tape.reply_len, tape.temperature, facts.listed)


@pytest.mark.parametrize("name", ["greedy", "sampled"])
@pytest.mark.parametrize("spans", [{"sys": (1, 1)}, {"think": (5, 2)}, {"think": (6, 1)}, {"sys": (1, 2), "think": (5, 2)}])
def test_split_adds_up_to_fl2s_value(name, spans):
    line, facts, opened = real_batch(name)
    tape, hidden = tape_of(line, **spans)
    public = scalar.scalar_public(facts.batch, tape, line["score"], 0, facts.closing_lag)
    secret = scalar.hidden_sum(facts.batch, tape, hidden)
    assert (public + secret + opened["mask"]) % wire.P == facts.value(line["number"])
    assert (public + scalar.hidden_sum(facts.batch, tape, [(t, v + 1) for t, v in hidden]) + opened["mask"]) % wire.P != facts.value(0)


def test_seal_leads_to_fl2s_root():
    line, facts, opened = real_batch("sampled")
    path = opened.pop("path")
    node = leaf_of({"prompt_len": len(line["prompt"]), "seed": line["seed"], "temperature": line["temperature"]}, line["prompt"] + line["reply"], **opened)
    for level in range(0, len(path), 32):  # Number 0 is always on the left.
        node = wire.H(node + path[level : level + 32])
    assert node == facts.batch.root


def test_plain_python_agrees_with_numpy(monkeypatch):
    pytest.importorskip("numpy")
    line, facts, _ = real_batch("sampled")
    fast = scalar.Weights(facts.batch).noise_sum(bytes.fromhex(line["seed"]), 7, 179)
    monkeypatch.setattr(scalar, "numpy", None)
    assert scalar.Weights(facts.batch).noise_sum(bytes.fromhex(line["seed"]), 7, 179) == fast


def test_noise_table_follows_from_integer_steps():
    """Spot checks by ENDS.md's steps in exact integers; the whole table is pinned by its digest."""

    def log2(y):
        result = y.bit_length() - 1
        w = y << 63 - result
        for _ in range(48):
            w *= w
            bit = w >> 127
            result, w = 2 * result + bit, w >> 63 + bit
        return result

    def minus_ln(y, point):
        return 195_103_586_505_167 * ((point << 48) - log2(y)) >> 48

    def round24(y):
        cut = y.bit_length() - 24
        return y if cut <= 0 else (y + (1 << cut - 1) - 1 + (y >> cut & 1)) >> cut << cut

    def gumbel(x):
        u = max(round24(round24(x) * (2**24 - 1)), 2**24 - 1)
        return minus_ln(u, 60) if u < 2**39 else minus_ln(minus_ln(2**55 - u, 55), 53)

    table = scalar.noise_table()
    assert sha256(b"".join(x.to_bytes(2, "little") for x in table)).hexdigest() == scalar.NOISE_TABLE_SHA256
    for side, e, m in [(0, 30, 5), (1, 30, 1000), (0, 12, 77), (1, 1, 0), (0, 0, 0), (1, 22, 512)]:
        low, high = (-(-(k << e) >> 11) for k in (1024 + m, 1025 + m)) if e else (m, 1)
        if low < high:
            ends = [2**31 - 1 - k if side else k for k in (low, high - 1)]
            assert table[side << 15 | e << 10 | m] == sum(map(gumbel, ends)) // 2 >> 38


def test_malformed_tapes_are_refused():
    good = dict(prompt_len=4, reply_len=3, sys_start=1, sys_len=2, think_start=4, think_len=1, public_tokens=(5, 6, 7, 8), temperature=0, seed=bytes(32))
    wire.Tape(**good)
    for change in ({"sys_start": 0}, {"sys_len": 4}, {"think_start": 3}, {"think_len": 4}, {"public_tokens": (5, 6, 7)}, {"temperature": 321}, {"seed": b""},
                   {"think_len": 0, "public_tokens": (5, 6, 7, 8, 9)}, {"reply_len": 0}):
        with pytest.raises(ValueError):
            wire.Tape(**good | change)


def test_a_request_must_fit_its_rows():
    line, facts, _ = real_batch("greedy")
    tape, _ = tape_of(line)
    with pytest.raises(ValueError):
        scalar.scalar_public(facts.batch, tape, line["score"], 32 + 28, facts.closing_lag)
