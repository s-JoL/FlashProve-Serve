"""Challenges, budget, rounds and bundles, with stand-ins for both provers that run as commands."""

import asyncio
import hashlib
import io
import json
import sys
import tarfile
import time
from dataclasses import replace
from pathlib import Path

import pytest
import pytest_asyncio
from conftest import SECRET
from fake_provers import h, words
from fl2serve import store
from fl2serve.audit import Pool, secrets_of
from independent import digest

FAKE = [sys.executable, str(Path(__file__).with_name("fake_provers.py"))]
RULES = {
    "burst_tokens": 10**6, "linger_s": 0.0, "batch_requests": 3, "round_batches": 2, "prove": [*FAKE, "prove", "{requests}", "{out}"],
    "hide": [*FAKE, "hide", "{input}", "{proof}"], "check": [*FAKE, "check", "{proof}", "{public_values}"],
}  # fmt: skip


@pytest_asyncio.fixture
async def audited(start, monkeypatch):
    """audited(**rules) gives a gateway and its pool."""

    async def make(system=SECRET, state="state", fl2={}, **rules):
        g = await start(system=system, state=state, audit=RULES | rules, profile={"fl2": fl2} if fl2 else {})
        monkeypatch.setenv("FAKE_VOCABULARY", str(fl2.get("vocabulary", g.model.vocabulary)))
        monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parents[2] / "client"))
        return g, Pool(g.service.config, g.service.store, g.model.stops, g.model.forbidden_sys, g.model.forbidden_think)

    return make


def say(g, thought, said, end=True):
    reply = [*g.ids(thought), g.model.closes, *g.ids(said), *[g.model.stops[0]] * end]
    g.fake.script = lambda body: (reply, "stop" if end else "length")


async def challenge(g, *streams, key=None, token=None):
    items = [{"req_id": x if isinstance(x, str) else x.receipt["req_id"]} for x in streams]
    body = {"items": items, "client_token": token or g.token} | ({"idempotency_key": key} if key else {})
    async with await g.call("POST", "/v1/audits/challenge", json=body, token=token) as answer:
        return answer.status, await answer.json()


async def bundle(g, audit_id, req_id):
    async with await g.call("GET", f"/v1/audits/{audit_id}/bundle?req_id={req_id}") as answer:
        data = await answer.read()
        assert answer.status == 200, data
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        files = {x.name: tar.extractfile(x).read() for x in tar.getmembers()}
        assert all(x.mtime == 0 and x.isreg() for x in tar.getmembers())
    head = json.loads(files["bundle.json"])
    assert {k: hashlib.sha256(v).hexdigest() for k, v in files.items() if k != "bundle.json"} == head["files"]
    return data, head, files


async def test_one_round(audited):
    """Hidden and plain requests share FL2 batches, and one HiddenZK proof serves all that hide anything."""
    g, pool = await audited()
    streams = []
    for i, temperature in enumerate((0, 0.7, 1, 0, 0.7)):
        say(g, f"thought number {i}, at some length", f"\n\nanswer {i}", end=i % 2 == 0)
        streams.append((await g.ask(f"question {i}", temperature=temperature))[1])
    status, audit = await challenge(g, *streams)
    assert status == 202 and audit["state"] == "queued"
    async with await g.call("GET", f"/v1/audits/{audit['audit_id']}/bundle") as answer:
        assert answer.status == 400  # several requests, and none named
    req_id = streams[0].receipt["req_id"]
    async with await g.call("GET", f"/v1/audits/{audit['audit_id']}/bundle?req_id={req_id}") as answer:
        assert (answer.status, (await answer.json())["error"]["code"]) == (409, "proof_not_ready")
    assert await pool.round() and not await pool.round()
    _, audit = await g.get(f"/v1/audits/{audit['audit_id']}")
    assert audit["state"] == "ready" and {x["state"] for x in audit["items"]} == {"ready"}

    proofs, places, everything = set(), set(), b""
    for stream in streams:
        data, head, files = await bundle(g, audit["audit_id"], stream.receipt["req_id"])
        assert data == (await bundle(g, audit["audit_id"], stream.receipt["req_id"]))[0]
        assert sorted(files) == ["bundle.json", "fl2/keep/weights.names", "fl2/keep/weights.proof", "fl2/proof", "hidden.plonk", "stage1.json"]
        assert files["stage1.json"] == json.dumps(stream.receipt, sort_keys=True, separators=(",", ":")).encode()
        assert head["audit_id"] == audit["audit_id"] and len(head["digests"]) == 5 and head["count"] == 6
        # The proof's public bytes are those over the whole list of digests.
        listed = words([5]) + b"".join(map(bytes.fromhex, head["digests"]))
        assert files["hidden.plonk"][:32] == digest("fl2serve.proof", listed)
        proofs.add(files["hidden.plonk"])
        places.add(head["index"])
        everything += data
    assert len(proofs) == 1 and places == {0, 1, 2, 3, 4}

    # Nothing in any bundle opens a seal or shows a hidden token.
    receipts = await lines_of(g, pool, streams)
    for stream, line in zip(streams, receipts):
        served = await g.service.store.ask(store.load(stream.receipt["req_id"]))
        assert len(secrets_of(served, line)) >= 9
        r, tokens = stream.receipt, served.prompt + served.reply
        think, system = tokens[r["think_start"] :][: r["think_len"]], tokens[1 : 1 + r["sys_len"]]
        for tokens in think, system:
            for form in g.model.tokenizer.decode(tokens).encode(), json.dumps(tokens)[1:-1].encode(), words(tokens), words(tokens[:4]):
                assert form not in everything
    assert SECRET.encode() not in everything
    assert not [x for x in (g.service.state / "rounds").rglob("private")]


async def lines_of(g, pool, streams):
    """What the prover would tell of the same requests: it draws its randomness from them alone, in this stand-in."""
    from fake_provers import prove

    from fl2serve.audit import deal, fl2_line

    found = []
    served = [await g.service.store.ask(store.load(x.receipt["req_id"])) for x in streams]
    for k, members in enumerate(deal(served, 3, 1 << 20)):
        folder = g.service.state / f"again-{k}"
        folder.mkdir()
        (folder / "requests").write_text("".join(json.dumps(fl2_line(x, g.model.stops)) + "\n" for x in members))
        await asyncio.to_thread(prove, folder / "requests", folder / "out")
        lines = [json.loads(x) for x in (folder / "out/receipts").read_text().splitlines()]
        found += [Pool.own_line(lines, x) for x in members]
    return found


async def test_the_blocks_are_those_of_the_client(audited):
    """The client rebuilds its digest from its own record and the export alone."""
    from fl2serve_client.scalar import scalar_public
    from fl2serve_client.tools import read_export
    from fl2serve_client.wire import Tape, request_block, request_digest

    g, pool = await audited()
    say(g, "deep thought", "shallow answer")
    _, stream = await g.ask("why", temperature=1)
    _, audit = await challenge(g, stream)
    await pool.round()
    _, head, files = await bundle(g, audit["audit_id"], stream.receipt["req_id"])
    r, (line,) = stream.receipt, await lines_of(g, pool, [stream])
    export = json.loads((g.service.state / "again-0/out/export.json").read_text())
    sets = type("Sets", (), {"forbidden_sys": tuple(g.model.forbidden_sys), "forbidden_think": tuple(g.model.forbidden_think)})
    facts = read_export(export, head["number"], sets, True)
    public = g.model.prompt([{"role": "user", "content": "why"}]) + stream.tokens(g.words)
    spans = r["sys_start"], r["sys_len"], r["think_start"], r["think_len"]
    tape = Tape(r["prompt_len"], r["reply_len"], *spans, tuple(public), r["temperature"], bytes.fromhex(r["seed"]))
    scalar = scalar_public(facts.batch, tape, head["score"], facts.row0(head["number"]), facts.closing_lag)
    commits = bytes.fromhex(r["sys_commit"]), bytes.fromhex(r["stream_commit"])
    block = request_block(
        facts.batch.digest(), head["number"], 0, bytes.fromhex(head["lid"]), facts.value(head["number"]), scalar, tape, *commits,
        digest("fl2serve.context", stream.signed),
    )  # fmt: skip
    assert request_digest(block).hex() == head["digests"][head["index"]] and line["score"] == head["score"]


async def test_a_class_key_has_its_own_start_token(audited, start):
    """Both provers are given the key's number for the start token. The store and the receipt keep the tokenizer's."""
    from fl2serve_client.scalar import scalar_public
    from fl2serve_client.tools import read_export
    from fl2serve_client.wire import Tape, request_block, request_digest

    size = (await start(state="other")).model.vocabulary
    g, pool = await audited(state="class", fl2={"start_token": size + 40, "vocabulary": size + 64})
    say(g, "deep thought", "shallow answer")
    _, stream = await g.ask("why", temperature=1)
    _, audit = await challenge(g, stream)
    prove, batches = pool.prove, []

    async def watched(private, public, members):
        batches.append((*await prove(private, public, members), members))
        return batches[-1][:2]

    pool.prove = watched
    assert await pool.round()
    (((line,), export, (served,)),) = batches
    assert (export["lines"][0]["start"], export["lines"][0]["vocabulary"], served.prompt[0], line["prompt"][0]) == (size + 40, size + 64, size + 40, size + 40)
    assert (await g.service.store.ask(store.load(stream.receipt["req_id"]))).prompt[0] == g.model.bos == json.loads(g.service.profile)["start_token"]
    _, head, _ = await bundle(g, audit["audit_id"], stream.receipt["req_id"])
    r, sets = stream.receipt, type("Sets", (), {"forbidden_sys": tuple(g.model.forbidden_sys), "forbidden_think": tuple(g.model.forbidden_think)})
    facts = read_export(export, head["number"], sets, True)
    public = [size + 40, *g.model.prompt([{"role": "user", "content": "why"}])[1:], *stream.tokens(g.words)]
    spans = r["sys_start"], r["sys_len"], r["think_start"], r["think_len"]
    tape = Tape(r["prompt_len"], r["reply_len"], *spans, tuple(public), r["temperature"], bytes.fromhex(r["seed"]))
    scalar = scalar_public(facts.batch, tape, head["score"], facts.row0(head["number"]), facts.closing_lag)
    block = request_block(
        facts.batch.digest(), head["number"], 0, bytes.fromhex(head["lid"]), facts.value(head["number"]), scalar, tape,
        bytes.fromhex(r["sys_commit"]), bytes.fromhex(r["stream_commit"]), digest("fl2serve.context", stream.signed),
    )  # fmt: skip
    assert [request_digest(block).hex()] == head["digests"]


async def test_plain_requests_carry_fl2_receipts(audited):
    g, pool = await audited(system=None, hide=[], check=[])
    g.fake.script = lambda body: ([g.model.closes, *g.ids("hello"), g.model.stops[0]], "stop")
    _, stream = await g.ask()
    _, audit = await challenge(g, stream)
    assert await pool.round()
    _, head, files = await bundle(g, audit["audit_id"], stream.receipt["req_id"])
    assert "hidden.plonk" not in files and (head["digests"], head["index"]) == ([], 0)
    line = json.loads(files["fl2/receipt"])
    raw = bytes.fromhex(line["receipt"])
    assert set(line) == {"number", "score", "receipt", "bits", "opening"} and line["number"] == head["number"]
    # The seal opens to the request that the client has.
    prompt, reply, r = g.model.prompt([{"role": "user", "content": "hi"}]), stream.tokens(g.words), stream.receipt
    text = words([len(prompt) + 9]) + bytes.fromhex(r["seed"]) + words([r["temperature"], *prompt, len(reply), *reply])
    assert h(raw[69:125] + h(raw[125:185], 23) + text, 6) == bytes.fromhex(line["opening"])[4:36]


async def test_missing_provers(audited, start):
    g, pool = await audited(hide=[], check=[])
    say(g, "deep thought", "answer")
    _, stream = await g.ask()
    _, audit = await challenge(g, stream)
    while await pool.round():
        pass
    item = (await g.get(f"/v1/audits/{audit['audit_id']}"))[1]["items"][0]
    assert (item["state"], item["error"]) == ("failed", "hidden_zk_missing")
    g = await start(state="without", audit={"rate": 0.05})
    say(g, "deep thought", "answer")
    _, stream = await g.ask()
    status, refusal = await challenge(g, stream)
    assert (status, refusal["error"]["code"]) == (503, "audits_off")


async def test_budget_and_idempotency(audited):
    g, _ = await audited(burst_tokens=0, rate=0.05)
    say(g, "t" * 80, "answer")
    streams = [(await g.ask())[1] for _ in range(40)]
    tokens = [x.receipt["usage"]["total"] for x in streams]
    allowed = int(0.05 * sum(tokens))
    assert tokens[0] <= allowed < 3 * tokens[0]
    status, first = await challenge(g, streams[0], key="a")
    assert status == 202 and first["tokens"] == tokens[0]
    status, again = await challenge(g, streams[0], key="a")
    assert status == 200 and again == first
    status, said = await challenge(g, streams[1], key="a")
    assert (status, said["error"]["code"]) == (409, "idempotency_conflict")
    status, same = await challenge(g, streams[0], key="b")  # Charged once.
    assert status == 202 and same["tokens"] == 0 and same["audit_id"] != first["audit_id"]
    status, said = await challenge(g, streams[1], streams[2], key="c")
    assert status == 429 and said["error"]["code"] == "audit_budget_exceeded"
    assert said["error"]["budget"] == {"tokens": allowed, "used": tokens[0], "asked": tokens[1] + tokens[2], "rate": 0.05, "window_s": 86400}
    assert (await challenge(g, streams[1], key="d"))[0] == 202
    assert (await challenge(g, streams[2], key="e"))[0] == 429
    # Another client has a budget of its own, and cannot tell that a request exists.
    status, said = await challenge(g, streams[3], token="client-b")
    assert (status, said["error"]["code"]) == (404, "request_not_found")
    assert (await g.get(f"/v1/audits/{first['audit_id']}", token="client-b"))[0] == 404
    for rate in 0.009, 0.051:
        with pytest.raises(ValueError, match="rate"):
            await audited(state="x", rate=rate)


async def test_malformed_challenges(audited):
    g, _ = await audited()
    for body in {}, {"items": []}, {"items": ["x"]}, {"items": [{"req_id": 5}]}, {"items": [{"req_id": "a"}] * 2}, {"items": [{"req_id": "a"}], "x": 1}:
        async with await g.call("POST", "/v1/audits/challenge", json=body) as answer:
            assert answer.status == 400
    assert (await challenge(g, "nothing"))[0] == 404
    assert (await g.get("/v1/audits/aud_0"))[0] == 404


@pytest.mark.parametrize("variable, value, code", [
    ("FAKE_PROVE", "fail", "fl2_prover_failed"), ("FAKE_HIDE", "fail", "hidden_zk_failed"), ("FAKE_PROVE", "leak", "hidden_data_in_public_files"),
])  # fmt: skip
async def test_a_failed_prover(audited, monkeypatch, variable, value, code):
    g, pool = await audited(attempts=2)
    say(g, "deep thought", "answer")
    _, stream = await g.ask()
    _, audit = await challenge(g, stream)
    monkeypatch.setenv(variable, value)
    states = []
    for _ in range(3):
        states.append(await pool.round())
        states.append((await g.get(f"/v1/audits/{audit['audit_id']}"))[1]["state"])
    assert states == [True, "queued", True, "failed", False, "failed"]
    found = (await g.get(f"/v1/audits/{audit['audit_id']}"))[1]
    assert found["items"][0]["error"] == code
    monkeypatch.delenv(variable)
    _, again = await challenge(g, stream, key="again")  # A failed proof can be asked for anew.
    assert again["state"] == "queued" and await pool.round()
    assert (await g.get(f"/v1/audits/{again['audit_id']}"))[1]["state"] == "ready"


async def test_rounds_wait_and_recover(audited):
    g, pool = await audited(linger_s=3600, batch_requests=2, round_batches=1)
    say(g, "deep thought", "answer")
    streams = [(await g.ask())[1] for _ in range(3)]
    _, audit = await challenge(g, streams[0])
    assert not await pool.round()  # It waits for company.
    await challenge(g, *streams[1:])
    assert await pool.round()  # full
    assert not await pool.round()
    pool.rules = replace(pool.rules, linger_s=0.0)  # The third has waited long enough.
    task = asyncio.create_task(pool.run(pause=0.01))
    while (await g.service.store.ask(store.counts)).get("proving") != 1:
        await asyncio.sleep(0.002)
    task.cancel()  # in the middle of a round
    await asyncio.wait([task])
    assert (await g.service.store.ask(store.counts)) == {"ready": 2, "queued": 1}
    task = asyncio.create_task(pool.run(pause=0.01))
    for _ in range(300):
        await asyncio.sleep(0.02)
        if (await g.service.store.ask(store.counts)) == {"ready": 3}:
            break
    task.cancel()
    await asyncio.wait([task])
    assert (await g.service.store.ask(store.counts)) == {"ready": 3} and (await g.get(f"/v1/audits/{audit['audit_id']}"))[1]["state"] == "ready"


async def test_expiry(audited):
    g, pool = await audited()
    say(g, "deep thought", "answer")
    streams = [(await g.ask())[1] for _ in range(2)]
    _, audit = await challenge(g, streams[0])
    await pool.round()
    await bundle(g, audit["audit_id"], streams[0].receipt["req_id"])
    later, rules, client = time.time() + 8 * 86400, g.service.config.audit, g.service.name
    seen = await g.service.store.ask(store.audit(audit["audit_id"], hashlib.sha256(g.token.encode()).hexdigest(), later))
    assert seen["state"] == "expired" and client
    rounds, audits = await g.service.store.ask(store.purge(rules, later))
    assert rounds == audits == set() and not await g.service.store.ask(store.load(streams[1].receipt["req_id"]))
    await pool.purge()
    assert not [*(g.service.state / "rounds").iterdir()]
    assert (await challenge(g, streams[1]))[0] == 404
