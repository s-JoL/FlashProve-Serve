"""A real SDK and gateway, with a fixture inference server and fixture proofs."""

import asyncio
from contextlib import asynccontextmanager

import httpx
import openai
import pytest
from aiohttp import web
from conftest import start  # noqa: F401
from fl2serve_client import Client
from flashprove_serve.dialogue import application
from test_chats import QUESTIONS, TOOLS, say, world  # noqa: F401


@asynccontextmanager
async def listen(w, root):
    with Client(w.g.url, w.profile, root / "records", api_key="client-a") as client:
        runner = web.AppRunner(application(client, TOOLS, "session", root, poll=0.04))
        await runner.setup()
        try:
            await web.TCPSite(runner, "127.0.0.1", 0).start()
            url = f"http://127.0.0.1:{runner.addresses[0][1]}/v1"
            async with (
                openai.AsyncOpenAI(
                    base_url=url, api_key="session", max_retries=0
                ) as sdk,
                httpx.AsyncClient(
                    base_url=url, headers={"Authorization": "Bearer session"}
                ) as http,
            ):
                yield sdk, http
        finally:
            await runner.cleanup()


@pytest.mark.asyncio
async def test_sdk_chat_then_audit(world, tmp_path):  # noqa: F811
    w = await world()
    state = tmp_path / "local"
    state.mkdir()
    messages = []
    async with listen(w, state) as (sdk, http):
        opts = {
            "model": w.profile["served_model"],
            "max_tokens": 99,
            "extra_headers": {"X-FP-Chat": "sensor"},
        }
        assert (
            await http.get("/chats/sensor", headers={"Authorization": "Bearer unknown"})
        ).status_code == 401
        for i, q in enumerate(QUESTIONS):
            messages.append({"role": "user", "content": q})
            say(w.g, "private reasoning " + str(i), "\n\nanswer " + str(i))
            if i == 2:
                with pytest.raises(openai.ConflictError):
                    await sdk.chat.completions.create(
                        **opts,
                        messages=[
                            {"role": "user", "content": "changed"},
                            *messages[1:],
                        ],
                    )
            if i % 2:
                parts = [
                    x
                    async for x in await sdk.chat.completions.create(
                        **opts,
                        messages=messages,
                        stream=True,
                        stream_options={"include_usage": True},
                    )
                ]
                reply = "".join(
                    x.choices[0].delta.content or "" for x in parts if x.choices
                )
                assert parts[-1].usage.total_tokens > 0
            else:
                ans = await sdk.chat.completions.create(**opts, messages=messages)
                reply = ans.choices[0].message.content
            assert reply == "\n\nanswer " + str(i)
            messages.append({"role": "assistant", "content": reply})
        row = (await http.get("/chats/sensor")).raise_for_status().json()
        assert row["outcome"] == "SIGNED" and len(set(row["requests"])) == 4
        assert (await http.post("/chats/sensor/audit")).status_code == 202
        async with asyncio.timeout(10):
            while not (aid := (await http.get("/chats/sensor")).json()["audit_id"]):
                await asyncio.sleep(0.04)
        with pytest.raises(openai.ConflictError):
            await sdk.chat.completions.create(
                **opts, messages=messages + [{"role": "user", "content": "too late"}]
            )
    async with listen(w, state) as (_, http):
        assert (await http.post("/chats/sensor/audit")).json()["audit_id"] == aid
        assert await w.pool.round()
        async with asyncio.timeout(30):
            while (row := (await http.get("/chats/sensor")).json())[
                "outcome"
            ] == "PENDING":
                await asyncio.sleep(0.1)
        assert row["outcome"] == "VERIFIED", row
        assert all(t["verdict"] == "VERIFIED" for t in row["report"]["turns"].values())


@pytest.mark.asyncio
async def test_declined_challenge_stays_unresolved(world, tmp_path, monkeypatch):  # noqa: F811
    w = await world()
    state = tmp_path / "declined"
    state.mkdir()
    from fl2serve_client import Unsettled
    from fl2serve_client.fetch import Audits

    attempts = []

    def decline(self, ids):
        attempts.append(ids)
        raise Unsettled("proof_missing")

    monkeypatch.setattr(Audits, "challenge", decline)
    async with listen(w, state) as (sdk, http):
        say(w.g, "private reasoning", "ok")
        opts = {
            "model": w.profile["served_model"],
            "max_tokens": 99,
            "messages": [{"role": "user", "content": "hello"}],
        }
        with pytest.raises(openai.BadRequestError):
            await sdk.chat.completions.create(**opts)
        await sdk.chat.completions.create(
            **opts, extra_headers={"X-FP-Chat": "blocked"}
        )
        assert (await http.post("/chats/blocked/audit")).status_code == 202
        async with asyncio.timeout(5):
            while (row := (await http.get("/chats/blocked")).json())[
                "outcome"
            ] != "FAULT_OR_UNSETTLED":
                await asyncio.sleep(0.04)
        assert row["report"]["reason"] == "proof_missing"
        assert (await http.post("/chats/blocked/audit")).json() == row
        assert attempts == [row["requests"]]
