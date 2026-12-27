"""Tests for the staged gateway. Install this file next to test_audit.py."""
import asyncio
from contextlib import closing
from dataclasses import replace
import json
from pathlib import Path
import signal
import subprocess
import sys
import time

import pytest
from test_audit import audited, bundle, challenge, say
from fl2serve import bounded, guarded, store
from fl2serve.audit import ProverError
from fl2serve.chat import ApiError
from fl2serve.config import Audit

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/"hidden-zk/prover"))
import observation as ob

ISOLATED = dict(batch_requests=5, round_batches=1, attempts=2, isolated_deadline_s=3600)
RULES = Audit(linger_s=0, burst_tokens=100000, **ISOLATED)


def everything(db):
    return [dict(r) for r in db.execute(
        "SELECT p.*,w.first_at,w.deadline,w.first_audit FROM proofs p JOIN audit_windows w USING(req_id) ORDER BY req_id")]


@pytest.fixture
def ledger(tmp_path):
    with closing(store.Store(tmp_path)) as server:
        def call(cmd):
            return server.call(cmd).result(5)
        for name in "abcdefg":
            call(store.keep(store.Served(name,"client",b'{"created":50}',[1],[2],None,b"")))
        yield call


def open_audit(call, names="abcdefg", key="one", now=100, rules=RULES, client="client"):
    return call(store.challenge(client, key, list(names), rules, now))


def test_interrupt_restart_stale_and_expired(ledger):
    original, fresh = open_audit(ledger, "ab")
    assert fresh
    assert open_audit(ledger, "ab", now=180) == (original, False)
    assert open_audit(ledger, "ba", now=199) == (original, False)
    with pytest.raises(ApiError) as exc:
        open_audit(ledger, "ac", now=200)
    assert exc.value.status == 409
    with pytest.raises(ApiError) as exc:
        open_audit(ledger, "ab", client="other")
    assert exc.value.status == 404
    first, cutoff = ledger(bounded.take(RULES, "r1", now=200))
    assert [s.req_id for s in first] == ["a","b"] and cutoff == 3700
    with pytest.raises(RuntimeError):
        ledger(bounded.take(RULES, "duplicate", now=201))
    with pytest.raises(RuntimeError):
        ledger(bounded.settle("r1", {"a":{}}, {"c":"fail"}, now=201))
    assert ledger(bounded.recover(RULES, now=210)) == 2
    assert ledger(bounded.recover(RULES, now=211)) == 0
    with pytest.raises(RuntimeError):
        ledger(store.recover)
    second, _ = open_audit(ledger,"ab","different",now=212)
    assert second != original
    assert {(r["first_audit"],r["attempts"],r["deadline"]) for r in ledger(everything)} == {(original,1,3700)}
    with pytest.raises(RuntimeError):
        ledger(bounded.take(RULES,"r1",now=219))
    retry, same = ledger(bounded.take(RULES,"r2",now=220))
    assert [x.req_id for x in retry] == ["a"] and same == cutoff
    with pytest.raises(RuntimeError):
        ledger(bounded.settle("r1",{"a":{}, "b":{}},{},now=221))
    with pytest.raises(RuntimeError):
        ledger(bounded.settle("r2",{"a":{}},{"a":"failed"},now=221))
    assert ledger(bounded.recover(RULES, now=222)) == 1
    with pytest.raises(ApiError) as exc:
        open_audit(ledger,"a","third",223)
    assert exc.value.body["error"]["code"] == "audit_window_closed"
    assert open_audit(ledger,"ab",now=224) == (original,False)
    assert ledger(bounded.take(RULES,"r3",now=3700)) == ([],None)
    assert [(r["attempts"],r["state"],r["error"]) for r in ledger(everything)] == [
        (2,"failed","interrupted"), (1,"failed","deadline_elapsed")]
    ledger(store.purge(RULES, now=RULES.bundle_s+300))
    assert ledger(everything) == []


def test_retention_and_policy(ledger):
    rules = replace(RULES, bundle_s=3600, retention_s=7200)
    open_audit(ledger,"a",rules=rules)
    with pytest.raises(RuntimeError):
        ledger(bounded.take(replace(rules, attempts=1),"x",now=101))
    with pytest.raises(ApiError):
        open_audit(ledger,"a","legacy",101,replace(rules,isolated_deadline_s=0))
    ledger(store.purge(rules, now=3701))
    with pytest.raises(ApiError):
        open_audit(ledger,"a","new-key",3701,rules)
    ledger(store.keep(store.Served("nested","client",b'{"created":50}',[1],[2],None,b"","chat",0)))
    with pytest.raises(ApiError) as exc:
        open_audit(ledger,["nested"],"n",120,rules)
    assert exc.value.status==422
    for bad in (dict(round_batches=2),dict(attempts=3),dict(batch_requests=17),
                dict(isolated_deadline_s=True),dict(dispatch="round_robin"),dict(linger_s=.1)):
        with pytest.raises(ValueError):
            bounded.check(replace(RULES, **bad))


@pytest.mark.parametrize("why", ["resource_hold","monitor_failed","site_halted"])
def test_safety_stop_is_persistent(ledger, why):
    a = open_audit(ledger,"abcdef")[0]
    members, _ = ledger(bounded.take(RULES,"r1",now=101))
    ledger(bounded.settle("r1",{},{x.req_id:why for x in members},now=102))
    assert [x["error"] for x in ledger(everything)] == [why]*5 + ["safety_stop"]
    assert ledger(bounded.recover(RULES, now=103)) == 0
    assert ledger(bounded.take(RULES,"r2",now=104)) == ([],None)
    assert open_audit(ledger,"abcdef",now=105) == (a,False)
    with pytest.raises(ApiError) as error:
        open_audit(ledger,"g","new",106)
    assert error.value.status == 503


async def test_twenty_actual_gateway(audited, monkeypatch):
    g, pool = await audited(**ISOLATED)
    streams = []
    for i in range(20):
        say(g, "reason for item "+str(i), "answer")
        streams.append((await g.ask("task "+str(i)))[1])
    ids = [s.receipt["req_id"] for s in streams]
    code, head = await challenge(g,*streams,key="original")
    assert code == 202
    aid = head["audit_id"]
    async def states():
        _, head = await g.get("/v1/audits/"+aid)
        assert [r["req_id"] for r in head["items"]] == ids
        return [r["state"] for r in head["items"]]
    monkeypatch.setenv("FAKE_HIDE","fail")
    assert await pool.round()
    assert await states() == ["queued"]*20
    monkeypatch.delenv("FAKE_HIDE")
    assert await pool.round()
    assert await states() == ["queued"]*5 + ["ready"]*5 + ["queued"]*10
    first = (await bundle(g,aid,ids[5]))[0]
    assert await pool.round() and await pool.round()
    monkeypatch.setenv("FAKE_HIDE","fail")
    assert await pool.round()
    monkeypatch.delenv("FAKE_HIDE")
    assert await pool.round() and not await pool.round()
    assert await states() == ["failed"]*3 + ["ready"]*17
    assert first == (await bundle(g,aid,ids[5]))[0]
    assert (await challenge(g,*streams,key="original"))[1]["audit_id"] == aid
    assert (await challenge(g,ids[0],key="again"))[0] == 409
    seen = {}
    for s in streams[3:]:
        req = s.receipt["req_id"]
        _, meta, files = await bundle(g,aid,req)
        assert json.loads(files["stage1.json"]) == s.receipt and meta["req_id"] == req
        assert meta["audit_id"] == aid
        seen.setdefault(files["hidden.plonk"],[]).append(req)
    assert list(seen.values()) == [ids[3:5],ids[5:10],ids[10:15],ids[15:]]
    attempts = {r["req_id"]:r["attempts"] for r in await pool.store.ask(everything)}
    assert [attempts[i] for i in ids] == [2]*5+[1]*15


async def test_cancelled_inflight_counted(audited,monkeypatch):
    g,pool = await audited(**ISOLATED)
    say(g,"hidden reason","text")
    assert (await challenge(g,(await g.ask())[1]))[0]==202
    started=asyncio.Event()
    async def block(*a,**kw):
        started.set()
        await asyncio.Future()
    monkeypatch.setattr(pool,"prove",block)
    for n in (1,2):
        task=asyncio.create_task(pool.round())
        await asyncio.wait_for(started.wait(),3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        row, = await pool.store.ask(everything)
        assert row["attempts"] == n and row["state"] == ("queued" if n==1 else "failed")
        started.clear()
    assert not await pool.round()


@pytest.mark.parametrize("behavior,expected",[
    ("raise SystemExit(75)", "resource_hold"), ("raise SystemExit(76)", "monitor_failed"),
    ("raise SystemExit(77)", "site_halted"), ("import time; time.sleep(30)", "test_timeout"),
    ("import os; os.kill(os.getpid(),9)", "test_failed"), ("expired", "deadline_elapsed")
])
async def test_bounded_process(tmp_path,behavior,expected):
    log=tmp_path/"rounds/lease/private/batch-0/log"
    log.parent.mkdir(parents=True)
    deadline=time.time()+(-1 if behavior=="expired" else 10)
    with pytest.raises(ProverError,match=expected):
        await guarded.command([sys.executable,"-c",behavior],log,"test",deadline,.6,ProverError)
    trail=records(tmp_path/"guarded/lease.jsonl")
    assert behavior not in json.dumps(trail)
    if behavior == "expired":
        assert [x["event"] for x in trail] == ["not_started"]
    elif expected == "test_timeout":
        assert [x["event"] for x in trail] == ["started","timeout","cleanup","exit"]
        assert trail[-1]["returncode"] == -signal.SIGTERM
    elif expected=="test_failed":
        assert trail[-1]["returncode"] == -signal.SIGKILL and len(trail)==2
    else:
        assert trail[-1]["returncode"] == int(behavior[-3:-1])


def records(path):
    return list(map(json.loads,path.read_text().splitlines()))


def test_capacity_guard_and_counter_scope():
    unit=ob.GIB
    fields=dict(anon=unit,shmem=47*unit,high=118*unit,maximum=120*unit,trace=Path(ob.__file__).with_name("memory-traces.json"),
                guard=112,gpu_used=0,data=unit,overlay=unit,shm=4*unit,card="NVIDIA H800 PCIe",count=1,halted=False,
                events=dict(max=0,oom=0,oom_kill=0,high=648911))
    assert ob.assess(**fields)["reasons"] == []
    for change in (dict(anon=unit+1),dict(high=111*unit),dict(shm=unit),dict(count=2),dict(gpu_used=unit),
                   dict(data=0),dict(overlay=0),dict(halted=True),dict(events=fields["events"]|dict(max=1))):
        assert ob.assess(**(fields|change))["admission"]=="HOLD"
    with pytest.raises(ValueError):
        ob.assess(**(fields|dict(guard=113)))


@pytest.mark.parametrize("mode",["success","voluntary","signal","pressure","inbound"])
def test_child_cause_before_cleanup(tmp_path,mode):
    events=tmp_path/"memory.events"
    events.write_text("high 61\nmax 0\noom 0\noom_kill 0\n")
    trace=ob.Trace(tmp_path/"log",tmp_path)
    child=subprocess.Popen([sys.executable,"-c",dict(
        voluntary="raise SystemExit(7)",signal="import os; os.kill(os.getpid(),9)"
    ).get(mode,"import time; time.sleep(30)")],start_new_session=True)
    try:
        eof=mode in ("voluntary","signal")
        if eof:
            child.wait(timeout=4)
        if mode=="pressure":
            events.write_text("high 65\nmax 1\noom 0\noom_kill 0\n")
            assert trace.observe(child)
            trace.terminate(child,"cgroup_event")
        else:
            events.write_text("high 67\nmax 0\noom 0\noom_kill 0\n")
            assert not trace.observe(child)
        assert trace.finish(child,"wrap",15 if mode=="inbound" else None,mode=="success",eof) == (mode=="pressure")
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()
    trail=records(trace.path)
    before, = [x for x in trail if x["event"]=="before_cleanup"]
    final=trail[-1]
    assert before["status"] == dict(voluntary=7,signal=-9).get(mode,before["status"] if mode=="pressure" else None)
    assert before["inbound_signal"] == (15 if mode=="inbound" else None)
    assert before["proof_ready"] == (mode=="success")
    assert final["kill_reasons"] == ([] if eof else ["cgroup_event" if mode=="pressure" else "cleanup"])
    assert final["returncode"] == (7 if mode=="voluntary" else -9)
