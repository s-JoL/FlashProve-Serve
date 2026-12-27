"""The whole service as an operator starts it: a parent, two workers and the audit pool, each a process."""

import asyncio
import hashlib
import json
import os
import signal
import socket
import sys
from pathlib import Path

import aiohttp
from aiohttp import web
from conftest import SECRET, tiny_model
from fake_vllm import FakeVLLM
from fl2serve.config import load
from fl2serve.model import Model
from test_audit import RULES


async def test_serve(tmp_path):
    folder = tiny_model(tmp_path / "model")
    model = Model(type("Settings", (), {"id": "x", "folder": folder, "stops": (), "think": ("<think>", "</think>")}))
    fake = FakeVLLM(model.pieces)
    fake.script = lambda body: ([*model.encode("a secret plan"), model.closes, *model.encode("hello"), model.stops[0]], "stop")
    runner = web.AppRunner(fake.app(), access_log=None)
    await runner.setup()
    await (site := web.TCPSite(runner, "127.0.0.1", 0)).start()
    with socket.create_server(("127.0.0.1", 0)) as free:
        port = free.getsockname()[1]
    (tmp_path / "v1.txt").write_text(SECRET)
    listed = lambda words: json.dumps(list(words))
    (tmp_path / "gateway.toml").write_text(f"""
        [server]
        port = {port}
        workers = 2
        state = "state"
        [upstream]
        url = "http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
        model = "served"
        [model]
        id = "tiny-r1@test"
        name = "tiny-r1"
        folder = "model"
        [hidden_system]
        active = "v1"
        versions = {{ v1 = "v1.txt" }}
        [audit]
        burst_tokens = 100000
        linger_s = 0.1
        prove = {listed(RULES["prove"])}
        hide = {listed(RULES["hide"])}
        check = {listed(RULES["check"])}
        [profile.hidden_zk]
        program_key = "0x00"
    """)
    assert load(tmp_path / "gateway.toml").server.state == (tmp_path / "state").resolve()
    here = Path(__file__).resolve().parents[1]
    known = {"PYTHONPATH": f"{here}:{here.parent / 'client'}", "FAKE_VOCABULARY": str(model.vocabulary)}
    parent = await asyncio.create_subprocess_exec(sys.executable, "-m", "fl2serve", "serve", str(tmp_path / "gateway.toml"), env=os.environ | known)
    url = f"http://127.0.0.1:{port}"
    try:
        async with aiohttp.ClientSession(url) as http:

            async def get(path):
                for _ in range(100):  # Workers come up, or come back.
                    try:
                        async with http.get(path) as answer:
                            return await (answer.json() if "json" in answer.content_type else answer.text())
                    except aiohttp.ClientError:
                        await asyncio.sleep(0.1)
                raise TimeoutError(path)

            assert (await get("/health"))["status"] == "ok"

            # The CLI export is a byte-for-byte pin of the profile sent over HTTP.
            export = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "fl2serve", "profile", str(tmp_path / "gateway.toml"),
                env=os.environ | known, stdout=asyncio.subprocess.PIPE,
            )
            profile, _ = await export.communicate()
            assert export.returncode == 0
            async with http.get("/v1/fp/profile") as response:
                assert response.status == 200 and await response.read() == profile

            async def ask():
                body = {"model": "tiny-r1", "messages": [{"role": "user", "content": "hi"}]}
                async with http.post("/v1/chat/completions", json=body) as answer:
                    assert answer.status == 200
                    return (await answer.json())["fp_receipt"]

            receipts = await asyncio.gather(*[ask() for _ in range(24)])
            assert len({x["req_id"] for x in receipts}) == 24 and len({x["profile_sha256"] for x in receipts}) == 1
            assert receipts[0]["profile_sha256"] == hashlib.sha256(profile).hexdigest()
            said = await get("/metrics")
            assert "\nfl2serve_receipts 24\n" in said  # summed over both workers
            async with http.post("/v1/audits/challenge", json={"items": [{"req_id": x["req_id"]} for x in receipts[:4]]}) as answer:
                audit = await answer.json()
            for _ in range(200):
                if (audit := await get(f"/v1/audits/{audit['audit_id']}"))["state"] in ("ready", "failed"):
                    break
                await asyncio.sleep(0.05)
            assert audit["state"] == "ready", audit

            children = await asyncio.create_subprocess_exec("pgrep", "-P", str(parent.pid), stdout=asyncio.subprocess.PIPE)
            workers = sorted(map(int, (await children.communicate())[0].split()))
            os.kill(workers[1], signal.SIGKILL)  # the first is multiprocessing's own helper
            await asyncio.sleep(2)
            assert (await ask())["reply_len"]
    finally:
        parent.terminate()
        assert await asyncio.wait_for(parent.wait(), 20) == 0
        await runner.cleanup()
