"""Candidate selection is a search heuristic. Every alert still needs the two verified statements."""

import pytest
from prefill import nominate


def pair(received, top, gap):
    if received == top:
        return {str(top): dict(rank=1, logprob=-1)}
    return {
        str(received): dict(rank=2, logprob=-1 - gap),
        str(top): dict(rank=1, logprob=-1),
    }


def test_strongest_split_and_signed_offset():
    prompt = [128000, 1, 128014, 10, 14, 27]
    rows = [
        None,
        pair(1, 9, 19),
        None,
        pair(10, 5, 0.25),
        pair(14, 2822, 7),
        pair(27, 8, 1),
    ]
    assert nominate(rows, prompt, 3, (2822, 3775)) == [1, 3775]


def test_stable_tie_and_special_token():
    rows = [None, pair(2, 128001, 9), pair(3, 4, 3), pair(5, 6, 3)]
    assert nominate(rows, [1, 2, 3, 5], 1, ()) == [1, 4]


def test_no_distinct_ordinary_maximum():
    assert nominate([None, pair(2, 2, 0), pair(3, 128001, 2)], [1, 2, 3], 1, ()) is None


@pytest.mark.parametrize(
    "bad",
    [
        [],
        [None, {}],
        [None, pair(3, 5, 3)],
        [None, pair(2, 4, float("nan"))],
        [None, {"2": {"rank": 3, "logprob": -0.5}}],
        [None, pair(2, 999999, 8)],
    ],
)
def test_malformed(bad):
    with pytest.raises(ValueError):
        nominate(bad, [1, 2], 1, ())


@pytest.mark.asyncio
async def test_greedy_only(monkeypatch):
    from types import SimpleNamespace

    import prefill

    monkeypatch.setattr(prefill, "tape_of", lambda s: (None, None))
    monkeypatch.setattr(prefill, "visible", lambda t, r: [1])
    with pytest.raises(ValueError, match="greedy"):
        await prefill.prefill(
            None, SimpleNamespace(signed=dict(temperature=1)), [128001]
        )
