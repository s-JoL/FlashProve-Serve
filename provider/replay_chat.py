"""Exercise the adapter over HTTP on the recorded pilot. Only network transport to the provider is replaced."""

import argparse
import asyncio
from pathlib import Path
from types import SimpleNamespace

import httpx
from aiohttp import web
from fl2serve_client import FL2Verifier, HiddenZKVerifier, Profile, Tools
from flashprove_serve.dialogue import application
from flashprove_serve.numbering import check_tokenizer

PIN = "09a12d0cc5654ba18e13d5d8c6c290ebe8c5c5946ece7c3e3f40087ba4c0e77b"


class Recorded:
    def challenge(self, ids):
        assert len(set(ids)) == 4
        return "offline"

    def wait(self, name, timeout):
        assert name == "offline"

    def fetch(self, name, record):
        assert name == "offline"
        return record.folder / "audit" / "one"


async def run(args):
    profile = Profile.load(args.folder / "profile", PIN)
    check_tokenizer(profile.folder)
    client = SimpleNamespace(
        profile=profile, records=args.folder / "records", audits=Recorded()
    )
    tools = Tools(
        FL2Verifier((str(args.fl2.resolve()),)),
        HiddenZKVerifier((str(args.hz.resolve()),)),
    )
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        runner = web.AppRunner(
            application(client, tools, "offline", Path(tmp), poll=0.1)
        )
        await runner.setup()
        try:
            await web.TCPSite(runner, "127.0.0.1", 0).start()
            url = f"http://127.0.0.1:{runner.addresses[0][1]}/v1/chats/document-chat"
            async with httpx.AsyncClient(
                headers={"Authorization": "Bearer offline"}, trust_env=False
            ) as local:
                before = (await local.get(url)).raise_for_status().json()
                assert before["outcome"] == "SIGNED"
                assert (await local.post(url + "/audit")).status_code == 202
                async with asyncio.timeout(300):
                    while True:
                        result = (await local.get(url)).raise_for_status().json()
                        if result["outcome"] not in ("QUEUED", "SENDING", "PENDING"):
                            break
                        await asyncio.sleep(0.25)
                assert (
                    result["outcome"] == "VERIFIED"
                    and result["requests"] == before["requests"]
                ), result
                print(
                    "Offline adapter",
                    result["outcome"],
                    len(result["requests"]),
                    "turns",
                )
        finally:
            await runner.cleanup()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("folder", "fl2", "hz"):
        p.add_argument(arg, type=Path)
    asyncio.run(run(p.parse_args()))
