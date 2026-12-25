"""Integration with the actual gateway and SDK. Only model generation is scripted here."""

import asyncio
import json
import shutil

import httpx
import openai
import pytest
from aiohttp import web
from conftest import start  # noqa: F401  (register the gateway fixture)
from fl2serve_client import Client, Profile
from flashprove_serve.ledger import Ledger
from flashprove_serve.serve import application
from test_audit import RULES, say


@pytest.mark.asyncio
async def test_openai_streams_with_pending_proof(start, tmp_path):  # noqa: F811
    gateway = await start(audit=RULES)
    say(gateway, "unpublished plan", "hello 你好")
    pinned = tmp_path / "pinned"
    shutil.copytree(tmp_path / "model", pinned)
    (pinned / "profile.json").write_bytes(gateway.service.profile)
    profile = Profile.load(pinned)
    db = tmp_path / "ledger.db"
    ledger = Ledger(db, profile.sha256, 20, 1)
    with Client(gateway.url, profile, tmp_path / "records") as upstream:
        # The real gateway accepts challenges, but no proving pool is running.
        runner = web.AppRunner(application(upstream, ledger, None, "test-client", poll=0.02))
        await runner.setup()
        try:
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            base = "http://127.0.0.1:%s/v1" % runner.addresses[0][1]
            async with (
                openai.AsyncOpenAI(base_url=base, api_key="test-client", max_retries=0) as sdk,
                httpx.AsyncClient() as http,
            ):
                auth = {"Authorization": "Bearer test-client"}
                assert (await http.get(base + "/audits")).status_code == 401
                ask = {"model": "tiny-r1", "messages": [{"role": "user", "content": "hi"}], "max_tokens": 90}
                with pytest.raises(openai.BadRequestError):
                    await sdk.chat.completions.create(**ask, top_p=0.5)
                for _ in range(4):
                    answers = await asyncio.gather(*(sdk.chat.completions.create(**ask) for i in range(5)))
                    assert all(x.choices[0].message.content == "hello 你好" for x in answers)
                async with asyncio.timeout(5):
                    while not ledger.status()["recent_jobs"][0]["audit_id"]:
                        await asyncio.sleep(0.02)
                chunks = [
                    x
                    async for x in await sdk.chat.completions.create(
                        **ask, stream=True, stream_options={"include_usage": True}
                    )
                ]
                assert "".join(x.choices[0].delta.content or "" for x in chunks if x.choices) == "hello 你好"
                assert chunks[-1].usage.total_tokens > 0
                row = (await http.get(base + "/receipts/" + chunks[-1].id, headers=auth)).json()
                assert row["receipt"] == "SIGNED" and row["outcome"] == "WAITING_WINDOW"
                data = (await http.get(base + "/audits", headers=auth)).json()
                assert data["audits"] == {"PENDING": 1, "NOT_SELECTED": 19, "WAITING_WINDOW": 1}
                assert data["receipts"] == {"SIGNED": 21}
                assert "unpublished plan" not in json.dumps(data)
                assert len({r["vllm_xargs"]["fl2_seed"] for r in gateway.fake.bodies}) == 21
                gateway.fake.status = 503
                with pytest.raises(openai.APIError):
                    await sdk.chat.completions.create(**ask)
                assert ledger.status()["receipts"]["UNSETTLED"] == 1
        finally:
            await runner.cleanup()
        # Polling changes due times and observations until runner.cleanup() completes.
        stopped = ledger.status()
        for field in ("id", "roster_hash", "chosen", "audit_id", "state"):
            assert stopped["recent_jobs"][0][field] == data["recent_jobs"][0][field]
        ledger.db.close()
        recovered = Ledger(db, profile.sha256, 20, 1)
        assert recovered.status() == stopped
        job = recovered.status()["recent_jobs"][0]
        assert len(job["chosen"]) == 1
        assert recovered.lookup(job["chosen"][0])["outcome"] == "PENDING"
        with pytest.raises(ValueError):
            Ledger(db, "different", 20, 1)
        recovered.db.close()


@pytest.mark.asyncio
async def test_canary_and_invoice(start, tmp_path, monkeypatch):  # noqa: F811
    import canary

    gateway = await start(audit=RULES)
    say(gateway, "private", "hello")
    pinned = tmp_path / "pinned"
    shutil.copytree(tmp_path / "model", pinned)
    (pinned / "profile.json").write_bytes(gateway.service.profile)
    profile = Profile.load(pinned)
    ledger = Ledger(tmp_path / "ledger.db", profile.sha256, 100, 5)
    monkeypatch.delenv("PILOT_TOKEN", raising=False)
    monkeypatch.setenv("FL2SERVE_LOCAL_TOKEN", "pilot")
    with Client(gateway.url, profile, tmp_path / "records") as upstream:
        runner = web.AppRunner(application(upstream, ledger, None, "pilot", poll=0.1, allow_requested=True))
        await runner.setup()
        try:
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            base = "http://127.0.0.1:%s/v1" % runner.addresses[0][1]
            folder = tmp_path / "trial"
            canary.seal(folder, canary.plan(profile.sha256, "tiny-r1", 90))
            await canary.run(base, folder, "window")
            await canary.run(base, folder, "overlap")
            assert ledger.status()["audits"] == {"PENDING": 5, "NOT_SELECTED": 95, "WAITING_WINDOW": 2}
            index = json.loads((folder / "overlap.jsonl").read_text())["id"]
            async with httpx.AsyncClient(headers={"Authorization": "Bearer pilot"}) as http:
                target = base + "/receipts/" + index
                job = (await http.post(target + "/audit")).raise_for_status().json()
                assert job == (await http.post(target + "/audit")).json()
                assert (await http.get(target)).json()["requested"]["outcome"] == "PENDING"
                assert ledger.status()["audits"]["PENDING"] == 5
                invoice = (await http.get(base + "/usage.csv?cohort=1")).raise_for_status().text
                assert len(invoice.splitlines()) == 101
                rec = base + "/reconcile?cohort=1"
                report = (await http.post(rec, content=invoice)).json()
                assert report["invoice_match"] == "VERIFIED" and report["proof_verified_requests"] == 0
                lines = invoice.strip().splitlines()
                repeat = invoice + lines[1] + "\n"
                assert (await http.post(rec, content=repeat)).json()["invoice_match"] == "FAULT_OR_UNSETTLED"
                values = lines[1].split(",")
                values[3] = str(int(values[3]) + 1)
                lines[1] = ",".join(values)
                wrong = (await http.post(rec, content="\n".join(lines))).json()
                assert wrong["invoice_match"] == "REJECTED"
                assert wrong["findings"][0]["reason"] == "tokens_moved_between_fields"
        finally:
            await runner.cleanup()

def test_local_token_selection(monkeypatch):
    from flashprove_serve.local_auth import local_token

    for key in ("PILOT_TOKEN", "FL2SERVE_LOCAL_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(ValueError, match="FL2SERVE_LOCAL_TOKEN"):
        local_token()
    monkeypatch.setenv("PILOT_TOKEN", "legacy")
    assert local_token() == "legacy"
    monkeypatch.setenv("FL2SERVE_LOCAL_TOKEN", "current")
    assert local_token() == "current"
    monkeypatch.setenv("FL2SERVE_LOCAL_TOKEN", "")
    with pytest.raises(ValueError, match="FL2SERVE_LOCAL_TOKEN"):
        local_token()
