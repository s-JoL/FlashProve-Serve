"""Control cases for the single-turn signed prefix and conservative decision rule."""

import json
from dataclasses import replace
from pathlib import Path

import pytest
from decision import decide, recorded, statement, visible
from fl2serve_client import Profile, Record
from fl2serve_client.wire import PAST, canonical
from live import Queue


@pytest.fixture
def stage(tmp_path):
    root = Path(__file__).resolve().parents[1] / "demo/split"
    data = json.loads((root.parent / "live/records/records.json").read_bytes())[
        "5d170181392653aace93dc5bee00b3ab"
    ]
    profile = Profile.load(root / "profile")
    rec = Record(tmp_path / "record")
    rec.write("asked.json", canonical(data["asked"]))
    rec.write("request.body", data["body"].encode())
    rec.write("stream.sse", data["stream"].encode())
    return profile, rec, recorded(profile, rec.folder)


def test_same_prefix(stage):
    _, _, s = stage
    m = statement(s.tape, s.receipt, None)
    ids = visible(s.tape, s.receipt)
    assert len(ids) == 2 and m.reply_len == 2
    p = statement(s.tape, s.receipt, [1, ids[1] + 1])
    assert p.spans == m.spans and p.spans[1].kind == PAST
    assert p.seed == m.seed and p.temperature == m.temperature
    assert p.prompt_len == m.prompt_len + 1 and p.length == m.length
    assert p.public_tokens[:-1] == m.public_tokens[:-1]
    assert p.public_tokens[-1] != m.public_tokens[-1]


@pytest.mark.parametrize(
    "choice",
    [
        [-1, 12],
        [2, 12],
        [0, 128014],
        [True, 12],
        [0, True],
        [0, -1],
        [0, 1, 2],
        {"a": 0},
    ],
)
def test_bad_claim(stage, choice):
    _, _, s = stage
    with pytest.raises(ValueError):
        statement(s.tape, s.receipt, choice)


def test_same_candidate(stage):
    _, _, s = stage
    with pytest.raises(ValueError):
        statement(s.tape, s.receipt, [0, visible(s.tape, s.receipt)[0]])


def test_missing_visible(stage):
    _, _, s = stage
    with pytest.raises(ValueError):
        statement(replace(s.tape, think_len=0), s.receipt, None)


def test_bad_response(stage):
    profile, rec, s = stage
    stream = rec.folder / "stream.sse"
    raw = stream.read_bytes()
    changed = raw.replace(b"42", b"43", 1)
    assert changed != raw
    stream.write_bytes(changed)
    with pytest.raises(Exception):
        recorded(profile, rec.folder)


@pytest.mark.parametrize("grade", [1, 516, 2816, 4000])
def test_no_accusation(grade):
    for choice in [None, [0, 123]]:
        assert decide([789], choice, grade)["verdict"] == "UNRESOLVED"


def test_exact_candidate():
    assert decide([123, 998], None, 0)["verdict"] == "EXACT"
    assert decide([123, 998], [0, 999], 0)["verdict"] == "MISMATCH"


def test_postselection(stage, tmp_path):
    _, rec, s = stage
    req = s.receipt["req_id"]
    q = Queue(tmp_path, 0)
    with pytest.raises(ValueError):
        q.request(req)
    q.accept(q.begin(), rec, s.receipt)
    assert not (tmp_path / "selected").exists()
    q.request(req)
    first = (tmp_path / "selected" / (req + ".json")).read_bytes()
    q.request(req)
    assert first == (tmp_path / "selected" / (req + ".json")).read_bytes()


def test_all_selected(stage, tmp_path):
    _, rec, s = stage
    q = Queue(tmp_path, 1)
    q.accept(q.begin(), rec, s.receipt)
    assert (tmp_path / "selected" / (s.receipt["req_id"] + ".json")).is_file()


@pytest.mark.asyncio
async def test_one_receipt_status(stage, tmp_path):
    from types import SimpleNamespace

    from aiohttp.test_utils import TestClient, TestServer
    from live import adapter, save

    profile, rec, s = stage
    req = s.receipt["req_id"]
    queue = Queue(tmp_path, 0)
    endpoint = "/v1/answer-audits/" + req
    secret = "b" * 64
    headers = {"Authorization": "Bearer " + secret}
    app = adapter(SimpleNamespace(profile=profile), queue, secret)
    async with TestClient(TestServer(app)) as client:
        assert (await client.post(endpoint, headers=headers)).status == 404
        queue.accept(queue.begin(), rec, s.receipt)
        assert (await client.post(endpoint)).status in (401, 403)

        async def status(post=False):
            result = await (client.post if post else client.get)(
                endpoint, headers=headers
            )
            assert result.status == 200
            return (await result.json())["verdict"]

        assert await status() == "NOT_SAMPLED"
        assert await status(True) == "PENDING"
        assert await status(True) == "PENDING"
        save(
            tmp_path / "verdicts" / (req + ".json"), dict(id=req, verdict="UNRESOLVED")
        )
        assert await status() == "UNRESOLVED"


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["same", "different", "special", "short"])
async def test_reference_input(stage, monkeypatch, mode):
    from types import SimpleNamespace

    import live

    _, _, s = stage
    tape = s.tape
    prefix = [0] * (tape.prompt_len + tape.think_len) + [128014]
    body = visible(tape, s.receipt)
    req = SimpleNamespace(
        signed=s.receipt,
        prompt=prefix[: tape.prompt_len],
        reply=prefix[tape.prompt_len :] + body,
    )
    monkeypatch.setattr(live, "tape_of", lambda served: (tape, ()))
    candidate = {
        "same": body,
        "different": [body[0], body[1] + 1],
        "special": [128001],
        "short": [body[0]],
    }[mode]

    class Stream:
        ended = False
        closed = False

        async def read(self):
            if self.ended:
                return None
            self.ended = True
            return candidate

        def close(self):
            self.closed = True

    stream = Stream()

    async def generate(payload, stops):
        assert payload.prompt == prefix
        assert payload.max_tokens == len(body)
        assert payload.temperature == s.receipt["temperature"]
        assert payload.seed == bytes.fromhex(s.receipt["seed"])
        return stream

    selected = await live.alternative(SimpleNamespace(generate=generate), req, [])
    assert stream.closed
    assert selected == ([1, body[1] + 1] if mode == "different" else None)


def pair(stage, alt=0, observed=2816):
    _, _, s = stage
    key = s.receipt["req_id"]
    candidate = visible(s.tape, s.receipt)[0] + 1
    return [
        dict(id=key, choice=[0, candidate], score=[alt, 0, 0]),
        dict(id=key, choice=[0, None], score=[observed, 0, 0]),
    ], {key: s}


@pytest.mark.parametrize(
    "observed,escalate", [(1, False), (516, False), (2815, False), (2816, True)]
)
def test_dual_claim(stage, observed, escalate):
    from decision import policy

    entries, inputs = pair(stage, observed=observed)
    (result,) = policy(entries, inputs).values()
    assert result["verdict"] == "MISMATCH"
    assert result["alert"] == escalate
    s = stage[2]
    delivered = statement(s.tape, s.receipt, [0, None])
    reference = statement(s.tape, s.receipt, entries[0]["choice"])
    assert delivered.public_tokens[-1] == visible(s.tape, s.receipt)[0]
    assert delivered == replace(reference, public_tokens=delivered.public_tokens)


def test_second_bound_never_sufficient(stage):
    from decision import policy

    rows, inputs = pair(stage, alt=516)
    (result,) = policy(rows, inputs).values()
    assert not result["alert"] and result["verdict"] == "UNRESOLVED"


@pytest.mark.parametrize(
    "case", ["omit", "reorder", "offset", "both-exact", "id", "duplicate"]
)
def test_no_bad_pair(stage, case):
    from decision import policy

    rows, inputs = pair(stage)
    if case == "omit":
        rows.pop()
    if case == "reorder":
        rows.reverse()
    if case == "offset":
        rows[1]["choice"][0] = 1
    if case == "both-exact":
        rows[1]["score"][0] = 0
    if case == "id":
        rows[1]["id"] = "0" * 32
    if case == "duplicate":
        rows *= 2
    with pytest.raises(ValueError):
        policy(rows, inputs)


def test_no_redraw_after_restart(tmp_path):
    from decision import save

    for req, selected in [("a" * 32, True), ("b" * 32, False)]:
        save(tmp_path / "accepted" / (req + ".json"), dict(id=req, selected=selected))
    Queue(tmp_path, 0).recover()
    assert [p.stem for p in (tmp_path / "selected").glob("*.json")] == ["a" * 32]


def test_reference_route(tmp_path, monkeypatch):
    from fl2serve.config import Upstream
    from live import reference_settings

    u = Upstream("http://127.0.0.1:5101", "demo", "live")
    monkeypatch.delenv("REFERENCE_URL", raising=False)
    assert reference_settings(u) == u
    monkeypatch.setenv("REFERENCE_URL", "http://invalid.example:5102")
    with pytest.raises(ValueError):
        reference_settings(u)
    key = tmp_path / "k"
    key.write_text("private-replica")
    monkeypatch.setenv("REFERENCE_KEY_FILE", str(key))
    monkeypatch.setenv("REFERENCE_URL", "http://127.0.0.1:5102")
    assert reference_settings(u) == replace(
        u, api_key="private-replica", url="http://127.0.0.1:5102"
    )
