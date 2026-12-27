"""Dispatch only. All receipts here are synthetic and no prover runs."""

import signal
import subprocess
import sys
from contextlib import closing

import pytest
from fl2serve import config, store
from fl2serve.wire import sha256_hex

RULES = config.Audit(burst_tokens=1000)
ACCOUNTS = {x: sha256_hex(x.encode()) for x in ("a", "b")}


def parse(clients, **audit):
    return config.parse(
        {"model": {"id": "x"}, "upstream": {"model": "x"}, "access": {"clients": clients}, "audit": audit}
    )


def test_policy():
    assert parse({}).audit.dispatch == "fifo"
    assert parse(ACCOUNTS, dispatch="round_robin").audit.dispatch == "round_robin"
    for clients in ({}, {"a": "x"}, {"a": sha256_hex(b"")}, ACCOUNTS | {"c": ACCOUNTS["a"]}):
        with pytest.raises(ValueError):
            parse(clients, dispatch="round_robin")
    for rules in (
        {"dispatch": "other"},
        {"dispatch": "round_robin", "batch_requests": 0},
        {"dispatch": "round_robin", "round_batches": -1},
    ):
        with pytest.raises(ValueError):
            parse(ACCOUNTS, **rules)


def add(q, name, chat=None, turn=0):
    x = store.Served(name, name[0], b'{"created":1}', [1], [2], None, b"", chat, turn)
    q.call(store.keep(x)).result()


def admit(q, *names):
    return q.call(store.challenge(names[0][0], names[0], names, RULES)).result()


def lease(q, n=1, **opts):
    return [x.req_id for x in q.call(store.take("test", n, dispatch="round_robin", **opts)).result()]


def test_linger_and_indivisible_groups(tmp_path):
    with closing(store.Store(tmp_path)) as q:
        add(q, "a0")
        admit(q, "a0")
        assert not lease(q, 2, linger=1, now=0)
        assert q.call(store.counts).result() == {"queued": 1}
        for name in ("a1", "b1", "b2", "b3"):
            add(q, name, "same", int(name[1]))
        admit(q, "a1")
        admit(q, "b3", "b1", "b2")
        assert lease(q, 2, linger=0) == ["a0"]
        assert lease(q, 2, linger=0) == ["b1", "b2", "b3"]
        assert lease(q, 2, linger=0) == ["a1"]
        assert not lease(q, 2, linger=0)
        assert q.call(store.counts).result() == {"proving": 5}


def test_atomic_on_unreadable_group(tmp_path):
    with closing(store.Store(tmp_path)) as q:
        for name in ("a0", "b0"):
            add(q, name, "same")
            admit(q, name)
        q.call(lambda db: db.execute("UPDATE turns SET client='a' WHERE req_id='b0'").rowcount).result()
        with pytest.raises(ValueError, match="account mismatch"):
            lease(q, 2, linger=0)
        assert q.call(store.counts).result() == {"queued": 2}
        assert q.call(lambda db: db.execute("SELECT SUM(attempts) FROM proofs").fetchone()[0]).result() == 0
        q.call(lambda db: db.execute("UPDATE turns SET client='b' WHERE req_id='b0'").rowcount).result()
        assert lease(q, 2, linger=0) == ["a0", "b0"]


def test_worker_loss_after_commit(tmp_path):
    with closing(store.Store(tmp_path)) as q:
        for name in ("a1", "a2", "b1", "c1"):
            add(q, name)
            admit(q, name)
    code = """
from fl2serve import store
import sys, signal, os
q = store.Store(sys.argv[1])
x, = q.call(store.take('lost', 1, 0, dispatch='round_robin')).result()
assert x.req_id == 'a1'
os.kill(os.getpid(), signal.SIGKILL)
"""
    child = subprocess.run([sys.executable, "-c", code, str(tmp_path)], check=False, timeout=10)
    assert child.returncode == -signal.SIGKILL
    with closing(store.Store(tmp_path)) as q:
        assert q.call(store.counts).result() == {"proving": 1, "queued": 3}
        assert q.call(store.recover).result() == 1
        assert q.call(store.recover).result() == 0
        assert not admit(q, "a1")[1]
        assert lease(q, 1, linger=0) == ["b1"]
        add(q, "d1")
        admit(q, "d1")
        assert lease(q, 3, linger=0) == ["c1", "d1", "a1"]
        assert lease(q, 1, linger=0) == ["a2"]
        assert q.call(lambda db: dict(db.execute("SELECT req_id,attempts FROM proofs"))).result() == {
            "a1": 2,
            "a2": 1,
            "b1": 1,
            "c1": 1,
            "d1": 1,
        }
        assert q.call(
            lambda db: db.execute("SELECT COUNT(*),SUM(tokens) FROM audits").fetchone()[:]
        ).result() == (5, 10)
