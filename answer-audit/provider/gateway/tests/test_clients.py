"""Clients that others wrote: openai-python, and this repository's own SDK."""

import asyncio
import json
import secrets
import shutil
from pathlib import Path

import pytest
from fl2serve.audit import Pool
from test_audit import RULES, say


async def test_openai_python(gateway):
    openai = pytest.importorskip("openai")
    g = gateway
    say(g, "a secret plan", "\n\nhello 你好")
    async with openai.AsyncOpenAI(base_url=g.url + "/v1", api_key=g.token) as client:
        ask = {"model": "tiny-r1", "messages": [{"role": "user", "content": "hi"}], "temperature": 0.7}
        fp = {"hand_id": (await g.hand())["hand_id"], "client_nonce": secrets.token_hex(32)}
        chunks = [x async for x in await client.chat.completions.create(**ask, stream=True, extra_body={"fp": fp})]
        assert "".join(x.choices[0].delta.content or "" for x in chunks if x.choices) == "\n\nhello 你好"
        assert [x.choices[0].finish_reason for x in chunks if x.choices][-1] == "stop"
        usage = chunks[-1].usage
        assert usage.completion_tokens_details.reasoning_tokens == len(g.ids("a secret plan")) and usage.total_tokens == usage.prompt_tokens + usage.completion_tokens
        assert chunks[-1].fp_receipt["client_nonce"] == fp["client_nonce"]
        whole = await client.chat.completions.create(**ask)  # as any client that knows nothing of FlashProve
        assert whole.choices[0].message.content == "\n\nhello 你好" and whole.fp_receipt["think_len"] == len(g.ids("a secret plan"))
        with pytest.raises(openai.BadRequestError, match="top_p"):
            await client.chat.completions.create(**ask, top_p=0.5)
        g.fake.cut_after = 20
        with pytest.raises(openai.APIError):
            [x async for x in await client.chat.completions.create(**ask, stream=True)]


async def test_our_own_sdk(start, tmp_path, monkeypatch):
    """The SDK pins the profile, asks, rebuilds the tokens, checks the receipt, opens an audit and unpacks its bundle."""
    sdk = pytest.importorskip("fl2serve_client.client")
    g = await start(audit=RULES)
    monkeypatch.setenv("FAKE_VOCABULARY", str(g.model.vocabulary))
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parents[2] / "client"))
    pinned = tmp_path / "pinned"
    shutil.copytree(tmp_path / "model", pinned)
    (pinned / "profile.json").write_bytes(g.service.profile)
    say(g, "a secret plan", "\n\nhello 你好")

    def use():
        with sdk.Client(g.url, pinned, tmp_path / "records", api_key=g.token) as client:
            stream = client.chat.completions.create(messages=[{"role": "user", "content": "hi"}], stream=True, max_tokens=99, temperature=0.7)
            text = "".join(x.choices[0].delta.content or "" for x in stream if x.choices)
            return client, stream, text

    client, stream, text = await asyncio.to_thread(use)
    assert text == "\n\nhello 你好" and stream.report.verdict == "VERIFIED", json.dumps(stream.report.as_dict())
    assert stream.stage1.tape.think_len == len(g.ids("a secret plan"))

    fetch = pytest.importorskip("fl2serve_client.fetch")

    def audit(step):
        with sdk.Client(g.url, pinned, tmp_path / "records", api_key=g.token) as client:
            return step(fetch.Audits(client))

    audit_id = await asyncio.to_thread(audit, lambda x: x.challenge([stream.record.req_id]))
    pool = Pool(g.service.config, g.service.store, g.model.stops, g.model.forbidden_sys, g.model.forbidden_think)
    assert await pool.round()
    await asyncio.to_thread(audit, lambda x: x.wait(audit_id, 5))
    folder = await asyncio.to_thread(audit, lambda x: x.fetch(audit_id, stream.record))
    assert {"bundle.json", "stage1.json", "hidden.plonk", "fl2"} == {x.name for x in folder.iterdir()}
