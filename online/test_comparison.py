"""Study design and client-side accounting controls, no live hardware required."""

from types import SimpleNamespace

import pytest
from comparison import requests_for
from compare_study import per_reply
from routing_trial import normalize, schedule, render_3b, PROMPTS, install
from load_trial import QUESTIONS, EXTRA


def test_plan():
    assert len(PROMPTS) == len(set(PROMPTS)) == 40
    assert not set(PROMPTS) & set(QUESTIONS + EXTRA)
    plan = schedule()
    assert all(
        len(w) == 8 and len(dict(w)) == 8 and list(dict(w).values()).count("3B") == 4
        for w in plan
    )
    assert sorted(i for w in plan for i, a in w if a == "3B") == list(range(40))
    assert sorted(i for w in plan for i, a in w if a == "8B") == list(range(40))
    assert plan == schedule()


def test_scopes():
    assert requests_for(None, False) == ["whole"]
    assert requests_for([7, 22], False) == ["whole", None]
    assert requests_for(None, True) == ["whole", None]
    assert requests_for([7, 22], True) == ["whole", None, [7, 22], [7, None]]


class Bytes:
    def encode(self, s, add_special_tokens=False):
        return SimpleNamespace(ids=list(s.encode()))

    def decode(self, ids, skip_special_tokens=False):
        return bytes(ids).decode()


def test_keep_hidden_and_visible():
    s = "reasoning</think>\n\n答案"
    y, split = normalize([*s.encode(), 128009], "stop", Bytes())
    assert split and y == [*b"reasoning", 128014, *"\n\n答案".encode(), 128001]


def test_no_separator():
    assert normalize([88, 89], "length", Bytes()) == ([88, 89], False)
    assert normalize([88, 128009], "stop", Bytes()) == ([88, 128001], False)
    with pytest.raises(ValueError):
        normalize([88, 819], "stop", Bytes())


@pytest.mark.asyncio
async def test_routing_from_first_token(tmp_path, monkeypatch):
    import routing_trial as lab

    trace = []

    class Model:
        async def generate(self, q, stops):
            trace.append(("8B", q.req_id))
            return lab.Answer([1, 128014, 2, 128001], "stop", 0)

    class Other:
        def __init__(self, _):
            pass

        async def generate(self, q, stops):
            trace.append(("3B", q.req_id))
            assert bytes(q.prompt).decode() == render_3b(q.req_id)
            return lab.Answer([*b"own reasoning</think>answer", 128009], "stop", 0)

    monkeypatch.setattr(lab, "Tokenizer", SimpleNamespace(from_file=lambda _: Bytes()))
    monkeypatch.setattr(lab, "Upstream", Other)
    monkeypatch.setenv("SMALL_URL", "http://127.0.0.1:9002")
    monkeypatch.setenv("SMALL_TOKENIZER", "fixture")
    (tmp_path / "wave").write_text("0")
    gateway = SimpleNamespace(
        upstream=Model(), config=SimpleNamespace(upstream=SimpleNamespace(api_key="x"))
    )
    await install(gateway, tmp_path)
    for i, role in schedule()[0]:
        q = SimpleNamespace(
            messages=[dict(content=PROMPTS[i])],
            req_id=PROMPTS[i],
            temperature=0,
            max_tokens=640,
        )
        reply = await gateway.upstream.generate(q, [])
        tokens, _ = await lab.drain(reply)
        if role == "3B":
            assert tokens == [*b"own reasoning", 128014, *b"answer", 128001]
    assert trace == [(role, PROMPTS[i]) for i, role in schedule()[0]]


@pytest.mark.parametrize(
    "n,grade,ended,word",
    [
        (65, [0, 0, 1], "stop", "exact"),
        (98, [904, 0, 1], "stop", "consistent"),
        (90, [872, 0, 0], "stop", "consistent, ending not confirmed"),
        (26, [616, 0, 0], "stop", "too short to tell"),
        (
            127,
            [357632, 1, 0],
            "stop",
            "not passed, which accuses nobody: its score is over the limit",
        ),
        (60, [0, 0, 0], "length", "exact, but it is cut short, or a token has no text"),
        (640, [3072, 0, 0], "length", "consistent"),
    ],
)
def test_reference_translation(n, grade, ended, word):
    x = dict(tokens=n, score=grade, finish=ended, budget=640, prompt=16)
    ans = per_reply(x)
    assert ans["word"] == word and ans["passed"] == (word in ("exact", "consistent"))


def test_serving_pairs():
    from serving_cost import plan, metrics

    waves = [
        dict(
            arm=arm,
            rep=rep,
            seconds=2 if arm == "signed" else 1,
            rows=[
                dict(i=i, prompt=17, tokens=123, finish="stop", latency=0.8)
                for i in ids
            ],
        )
        for rep, arm, ids in plan()
    ]
    assert sum(w["arm"] == "signed" for w in waves[::2]) == 5
    out = metrics(waves)
    assert out["signed_slower_waves"] == 10 and out["same_lengths"] == 80
    assert out["relative"]["rps"] == -0.5
    with pytest.raises(ValueError):
        metrics(waves[:-1])
    waves[0]["rows"][0]["prompt"] += 1
    with pytest.raises(ValueError):
        metrics(waves)
