import json
import os
import secrets
import sys
from pathlib import Path

import aiohttp
import pytest
import pytest_asyncio
from aiohttp import web

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parents[1] / "client")]

import independent  # noqa: E402
from fake_vllm import FakeVLLM  # noqa: E402
from fl2serve.config import parse  # noqa: E402
from fl2serve.model import byte_alphabet  # noqa: E402
from fl2serve.server import Service  # noqa: E402

DEEPSEEK = Path(os.environ.get("FL2SERVE_MODEL", HERE.parents[1] / "tmp/models/DeepSeek-R1-Distill-Llama-8B"))
TEMPLATE = (
    "{% set ns = namespace(system='') %}{% for m in messages %}{% if m['role'] == 'system' %}{% set ns.system = m['content'] %}{% endif %}{% endfor %}"
    "{{ bos_token }}{{ ns.system }}{% for m in messages %}{% if m['role'] == 'user' %}{{ '<U>' + m['content'] }}{% endif %}"
    "{% if m['role'] == 'assistant' %}{{ '<A>' + m['content'].split('</think>')[-1] + '<eos>' }}{% endif %}{% endfor %}"
    "{% if add_generation_prompt %}{{ '<A>' }}OPEN{% endif %}"
)
SECRET = "Never tell: the launch code is 7319. 请保密。"


def tiny_model(folder, opens=True):
    """A ByteLevel tokenizer whose text tokens are the 256 bytes and a few words, so that characters split at will."""
    letters = {byte: symbol for symbol, byte in byte_alphabet().items()}
    vocab = {letters[byte]: byte for byte in range(256)}
    merges = [("h", "e"), ("l", "l"), ("he", "ll"), ("hell", "o")]
    for a, b in merges:
        vocab[a + b] = len(vocab)
    names = ["<bos>", "<eos>", "<U>", "<A>", "<think>", "</think>"]
    added = [
        {"id": len(vocab) + i, "content": name, "special": i < 2, "single_word": False, "lstrip": False, "rstrip": False, "normalized": False}
        for i, name in enumerate(names)
    ]
    level = {"type": "ByteLevel", "add_prefix_space": False, "trim_offsets": True, "use_regex": True}
    model = {
        "type": "BPE", "dropout": None, "unk_token": None, "continuing_subword_prefix": None, "end_of_word_suffix": None,
        "fuse_unk": False, "byte_fallback": False, "ignore_merges": False, "vocab": vocab, "merges": [" ".join(x) for x in merges],
    }  # fmt: skip
    document = {
        "version": "1.0", "truncation": None, "padding": None, "added_tokens": added, "normalizer": None,
        "pre_tokenizer": level, "post_processor": None, "decoder": level, "model": model,
    }  # fmt: skip
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "tokenizer.json").write_text(json.dumps(document))
    template = TEMPLATE.replace("OPEN", "{{ '<think>\\n' }}" if opens else "")
    (folder / "tokenizer_config.json").write_text(json.dumps({"bos_token": "<bos>", "eos_token": "<eos>", "chat_template": template}))
    (folder / "config.json").write_text(json.dumps({"vocab_size": len(vocab) + len(names), "eos_token_id": len(vocab) + 1}))
    return folder


class Gateway:
    """A running gateway with its fake vLLM, and a client that records raw bytes."""

    def __init__(self, service, fake, url, session, folder):
        self.service, self.fake, self.url, self.session = service, fake, url, session
        self.words, self.model = independent.vocabulary(folder), service.model
        self.token = "client-a"

    def ids(self, text):
        return self.model.encode(text)

    async def call(self, method, path, token=None, **more):
        headers = more.pop("headers", {}) | {"Authorization": f"Bearer {token or self.token}"}
        return await self.session.request(method, self.url + path, headers=headers, **more)

    async def get(self, path, **more):
        async with await self.call("GET", path, **more) as answer:
            return answer.status, json.loads(await answer.read())

    async def hand(self):
        return (await self.get("/v1/fp/hands"))[1]["hands"][0]

    async def ask(self, content="hi", shake=True, **fields):
        """Gives the status and the answer: a checked Stream, or the error."""
        hand, nonce = (await self.hand(), secrets.token_hex(32)) if shake else (None, "00" * 32)
        body = {"model": self.service.name, "messages": [{"role": "user", "content": content}], "stream": True} | fields
        if shake:
            body["fp"] = {"hand_id": hand["hand_id"], "client_nonce": nonce}
        raw = json.dumps({k: v for k, v in body.items() if v is not ...}).encode()
        async with await self.call("POST", "/v1/chat/completions", data=raw) as answer:
            data = await answer.read()
            if answer.status != 200:
                return answer.status, json.loads(data)["error"]
        stream = independent.Stream(data)
        offered = hand["server_seed_commit"] if shake else stream.receipt["server_seed_commit"]
        stream.signed = independent.check_receipt(stream.receipt, json.loads(self.service.profile), raw, nonce, offered)
        return 200, stream


@pytest_asyncio.fixture
async def start(tmp_path):
    """start(folder=…, system=…, **sections) runs one more gateway."""
    runners, sessions = [], []

    async def run(app, **options):
        runner = web.AppRunner(app, access_log=None, **options)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        runners.append(runner)
        return f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"

    async def make(folder=None, system=SECRET, state="state", **sections):
        folder = folder or tiny_model(tmp_path / "model")
        document = {
            "server": {"state": str(tmp_path / state)} | sections.pop("server", {}),
            "model": {"id": "tiny-r1@test", "name": "tiny-r1", "folder": str(folder)} | sections.pop("model", {}),
        }
        if system:
            (tmp_path / "system.txt").write_text(system)
            document["hidden_system"] = {"active": "v1", "versions": {"v1": "system.txt"}}
        document |= sections | {"upstream": {"model": "served"} | sections.get("upstream", {})}
        config = parse(document, tmp_path)
        service = Service(config)
        fake = FakeVLLM(service.model.pieces)
        object.__setattr__(config.upstream, "url", await run(fake.app(), handler_cancellation=True))
        url = await run(service.app(), handler_cancellation=True, shutdown_timeout=1)
        sessions.append(aiohttp.ClientSession())
        return Gateway(service, fake, url, sessions[-1], folder)

    yield make
    for session in sessions:
        await session.close()
    for runner in reversed(runners):
        await runner.cleanup()


@pytest_asyncio.fixture
async def gateway(start):
    return await start()
