"""Synthetic provider saturation with real SQLite, local HTTP and the customer's SDK."""

import asyncio
import json
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from dataclasses import replace

import pytest
from fl2serve import admission, config, store
from fl2serve.chat import ApiError
from fl2serve.wire import sha256_hex
from fl2serve_client import Client, Unsettled
from test_audit import RULES, challenge, say
from test_dispatch import ACCOUNTS, add, parse

LIMIT = config.Audit(queue_tokens=96, dispute_tokens=32, burst_tokens=200)


def ask(q, *names, key=None, now=10, rules=LIMIT):
    return q.call(store.challenge(names[0][0], key or names[0], names, rules, now=now)).result()


def blocked(q, *names, **opts):
    with pytest.raises(ApiError) as why:
        ask(q, *names, **opts)
    assert why.value.status == 429 and why.value.body["error"]["code"] == "audit_queue_full"


def test_config():
    for total, reserved in ((-1, 0), (0, 1), (32, 32), (64, -1), (32, 1), (33, 32)):
        with pytest.raises(ValueError):
            parse(ACCOUNTS, queue_tokens=total, dispute_tokens=reserved)
    with pytest.raises(ValueError):
        parse({}, queue_tokens=32)
    with pytest.raises(ValueError):
        parse(ACCOUNTS, queue_tokens=32, queue_floor_tokens=0)
    assert parse(ACCOUNTS, queue_tokens=64, dispute_tokens=32).audit.queue_tokens == 64


def test_concurrent_connections(tmp_path):
    with closing(store.Store(tmp_path)) as a, closing(store.Store(tmp_path)) as b:
        for i in range(40):
            add(a, f"a{i}")
        jobs = [
            (a if i % 2 else b).call(store.challenge("a", str(i), [f"a{i}"], LIMIT, now=10)) for i in range(40)
        ]
        errors = [x.exception() for x in jobs if x.exception()]
        assert len(errors) == 38 and all(x.body["error"]["code"] == "audit_queue_full" for x in errors)
        assert a.call(store.counts).result() == {"queued": 2}
        assert b.call(lambda db: store.budget_of(db, "a", LIMIT, 10)).result()[0] == 4
        assert b.call(admission.metrics(LIMIT)).result()["refused_sets"] == 38


def test_grants_restart_and_retry(tmp_path):
    with closing(store.Store(tmp_path)) as q:
        for name in ("a1", "a2", "a3", "b1", "b2"):
            add(q, name)
        first = ask(q, "a1", "a2")[0]
        blocked(q, "b1")
        blocked(q, "b1")
        with pytest.raises(ValueError):
            q.call(admission.grant("a", ["b1"], LIMIT, 10)).result()
        assert q.call(admission.grant("b", ["b1"], LIMIT, 10)).result() == 310
        blocked(q, "b2")
        with pytest.raises(ApiError) as why:
            ask(q, "b1", rules=replace(LIMIT, burst_tokens=0))
        assert why.value.body["error"]["code"] == "audit_budget_exceeded"
        ask(q, "b1")
        assert ask(q, "a1", "a2") == (first, False)
        with pytest.raises(ApiError) as why:
            ask(q, "a3", key="a1")
        assert why.value.body["error"]["code"] == "idempotency_conflict"
        assert q.call(store.take("one", 3, 0)).result()
        assert q.call(store.counts).result() == {"proving": 3}
        q.call(admission.grant("b", ["b2"], LIMIT, 11)).result()
        blocked(q, "b2", now=11)
    with closing(store.Store(tmp_path)) as q:
        assert q.call(store.recover).result() == 3
        m = q.call(admission.metrics(LIMIT)).result()
        assert (m["refused_sets"], m["refusal_attempts"], m["unadmitted_sets"]) == (2, 4, 1)
        assert (m["occupied"], m["dispute_work"]) == (96, 32)
        assert ask(q, "b1", key="another")[1]
        assert q.call(store.take("two", 3, 0)).result()
        q.call(store.settle({}, {"b1": "proof_error"}, 2)).result()
        blocked(q, "b1", key="reopen")
        ask(q, "b2", now=12)
        q.call(store.settle({"a1": {}}, {}, 2)).result()
        ask(q, "b1", key="reopen")
        assert q.call(store.audit(first, "a", now=13)).result()["state"] == "proving"
        assert q.call(lambda db: store.budget_of(db, "b", LIMIT, 13)).result()[0] == 4
        assert q.call(admission.metrics(LIMIT)).result()["unadmitted_sets"] == 0


def test_expiry_and_no_partial_group(tmp_path):
    rules = replace(LIMIT, retention_s=600, bundle_s=500)
    with closing(store.Store(tmp_path)) as q:
        add(q, "a1")
        add(q, "b1", "same", 1)
        add(q, "b2", "same", 2)
        ask(q, "a1", rules=rules)
        q.call(admission.grant("b", ["b1"], rules, 10)).result()
        with pytest.raises(ApiError) as why:
            ask(q, "b1", rules=rules)
        assert why.value.body["error"]["code"] == "chat_incomplete"
        blocked(q, "b1", "b2", rules=rules)
        q.call(admission.grant("b", ["b1", "b2"], rules, 10)).result()
        blocked(q, "b2", "b1", rules=rules, now=310)
        assert q.call(store.counts).result() == {"queued": 1}
        q.call(store.take("inflight", 1, 0)).result()
        q.call(store.purge(rules, now=620)).result()
        assert q.call(admission.metrics(rules)).result()["occupied"] == 32
        assert q.call(admission.metrics(rules)).result()["refused_sets"] == 0
        q.call(store.settle({"a1": {}}, {}, 2)).result()
        q.call(store.purge(rules, now=630)).result()
        assert q.call(store.load("a1")).result() is None


def test_early_dispute_leaves_regular_capacity(tmp_path):
    with closing(store.Store(tmp_path)) as q:
        for name in ("a1", "a2", "a3", "b1"):
            add(q, name)
        q.call(admission.grant("b", ["b1"], LIMIT, 10)).result()
        ask(q, "b1")
        ask(q, "a1", "a2")
        blocked(q, "a3")
        assert q.call(admission.metrics(LIMIT)).result()["dispute_work"] == 32


def test_token_weight_and_atomicity(tmp_path):
    with closing(store.Store(tmp_path)) as q:
        q.call(store.keep(store.Served("a1", "a", b'{"created":1}', [1] * 32, [2], None, b""))).result()
        add(q, "a2")
        blocked(q, "a1", "a2")
        assert q.call(store.counts).result() == {}
        q.call(admission.grant("a", ["a1", "a2"], LIMIT, 10)).result()
        q.call(
            lambda db: (
                db.execute(
                    "CREATE TRIGGER abort_work BEFORE INSERT ON dispute_work BEGIN SELECT RAISE(ABORT,'stop'); END"
                ).rowcount
            )
        ).result()
        with pytest.raises(sqlite3.IntegrityError):
            ask(q, "a1", "a2")
        assert q.call(store.counts).result() == {}
        assert q.call(lambda db: store.budget_of(db, "a", LIMIT, 11)).result()[0] == 0
        q.call(lambda db: db.execute("DROP TRIGGER abort_work").rowcount).result()
        assert ask(q, "a2", "a1")[1]
        assert q.call(admission.metrics(LIMIT)).result()["occupied"] == 65


async def test_cli_and_sdk(start, tmp_path):
    digest = sha256_hex(b"client-a")
    g = await start(
        access={"clients": {"a": digest}},
        audit=RULES | {"queue_tokens": 2048, "dispute_tokens": 1024, "queue_floor_tokens": 1024},
    )
    pin = tmp_path / "pin"
    shutil.copytree(tmp_path / "model", pin)
    (pin / "profile.json").write_bytes(g.service.profile)
    say(g, "thinking", "answer")
    one, two = [(await g.ask(text))[1] for text in ("one", "two")]
    assert (await challenge(g, one))[0] == 202
    req = two.receipt["req_id"]

    def submit():
        with Client(g.url, pin, tmp_path / "records", api_key=g.token) as client:
            return client.audits.challenge([req])

    with pytest.raises(Unsettled, match="audit_queue_full"):
        await asyncio.to_thread(submit)
    async with await g.call(
        "POST", "/v1/audits/challenge", json={"items": [{"req_id": req}], "dispute": True}
    ) as resp:
        assert resp.status == 400
    path = tmp_path / "config.toml"
    path.write_text(
        f'[access.clients]\na="{digest}"\n[model]\nid="tiny"\nfolder="model"\n[upstream]\nmodel="x"\n[audit]\nqueue_tokens=2048\ndispute_tokens=1024\nqueue_floor_tokens=1024\n'
    )
    proc = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-m", "fl2serve", "grant-dispute", str(path)],
        text=True,
        input=json.dumps({"client": "a", "req_ids": [req]}),
        capture_output=True,
        check=True,
        timeout=10,
    )
    assert set(json.loads(proc.stdout)) == {"expires"} and req not in proc.stderr
    assert await asyncio.to_thread(submit) == await asyncio.to_thread(submit)
    async with await g.call("GET", "/metrics") as resp:
        body = await resp.text()
        assert "fl2serve_capacity_occupied 2048\n" in body and "fl2serve_capacity_unadmitted_sets 0\n" in body
        assert "fl2serve_capacity_refusal_attempts 1\n" in body and req not in body
