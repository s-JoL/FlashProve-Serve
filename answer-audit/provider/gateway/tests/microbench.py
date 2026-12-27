"""What the gateway costs per token on this machine, without a model. Prints one JSON object.

    python tests/microbench.py [--streams 64] [--tokens 600] [--rates 50 400] [--workers 1]

The stand-in for vLLM and the load generator run in processes of their own; only the gateway workers' CPU time counts.
"""

import argparse
import asyncio
import json
import multiprocessing
import os
import platform
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent)]
MODEL = Path(os.environ.get("FL2SERVE_MODEL", HERE.parents[1] / "tmp/models/DeepSeek-R1-Distill-Llama-8B"))

import aiohttp  # noqa: E402
import cryptography  # noqa: E402
import tokenizers  # noqa: E402
from aiohttp import web  # noqa: E402
from fl2serve.chat import Request  # noqa: E402
from fl2serve.config import Model as Settings  # noqa: E402
from fl2serve.keys import Keys, receipt_of  # noqa: E402
from fl2serve.model import Model  # noqa: E402
from fl2serve.reply import Reply  # noqa: E402
from fl2serve.server import quoted  # noqa: E402
from fl2serve.upstream import fast_ids  # noqa: E402

TEXT = "The quick brown fox jumps over 13 lazy dogs, and 多语言 text follows. "


def event(token, text, prompt=None):
    choice = {"index": 0, "text": text, "logprobs": None, "finish_reason": None, "stop_reason": None, "prompt_token_ids": prompt, "token_ids": [token], "weight_versions": None}
    head = {"id": "cmpl-" + "0" * 32 + "-0", "object": "text_completion", "created": 1766500000, "model": "r1", "choices": [choice], "kv_transfer_params": None}
    return b"data: " + json.dumps(head, ensure_ascii=False, separators=(",", ":")).encode()


def microseconds(run, items, repeat=5):
    """The best mean over the items: other work on the machine only adds."""
    best = float("inf")
    for _ in range(repeat):
        start = time.perf_counter()
        for item in items:
            run(item)
        best = min(best, (time.perf_counter() - start) / len(items))
    return round(1e6 * best, 3)


def steps(model):
    tokens = model.encode(TEXT * 400)
    events = [event(t, (model.pieces[t] or b"").decode(errors="replace")) for t in tokens]
    said = {"events": len(events), "parse_fast_us": microseconds(fast_ids, events), "parse_json_us": microseconds(lambda x: json.loads(x[6:]), events)}

    def visible():
        reply = Reply(model)
        reply.feed([model.closes])

        def run(token):
            text, entries = reply.frame(reply.feed([token]))
            return b"data: {" + f'{quoted(text)}}},"finish_reason":null}}],"fp":{{"b":[{",".join(map(str, entries))}]}}}}\n\n'.encode()

        return run

    hidden = Reply(model)
    said["hidden_token_us"] = microseconds(lambda t: hidden.feed([t]), tokens)
    said["visible_token_us"] = microseconds(visible(), tokens)
    return said


def receipts(model, folder):
    keys, found = Keys(folder / "keys"), {}
    for think, shown in (48, 0), (512, 256), (2048, 512), (16384, 1024):
        reply = Reply(model)
        tokens = (model.encode(TEXT) * 2000)[: think + shown]
        reply.feed([*tokens[:think], *([model.closes, *tokens[think + 1 :]] if shown else [])])
        request = Request([], True, 1, 179, None, bytes(32), bytes(32), "c", "m", "0" * 32, prompt=tokens[:200], server_seed=bytes(32), seed=bytes(32))
        times = []
        for _ in range(500):
            start = time.perf_counter()
            keys.sign(receipt_of(reply, request, "0" * 64, keys.key_id, "stop", 0, os.urandom(32)))
            times.append(1e6 * (time.perf_counter() - start))
        times.sort()
        found[f"think_{think}_visible_{shown}"] = {"p50_us": round(statistics.median(times), 1), "p99_us": round(times[494], 1), "max_us": round(times[-1], 1)}
    return found


def vllm(port, count, rate):
    """All streams get one token at each step, as from one batch on a GPU."""
    model = Model(Settings(id="r1", folder=MODEL))
    tokens = (model.encode(TEXT) * (1 + count // 15))[: count - 1]
    tokens[count // 2] = model.closes
    events = [event(t, (model.pieces[t] or b"").decode(errors="replace")) + b"\n\n" for t in tokens]
    last = event(model.stops[0], "").replace(b'"finish_reason":null', b'"finish_reason":"stop"') + b"\n\n"

    async def main():
        going = {}

        async def answer(http):
            body = await http.json()
            response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
            await response.prepare(http)
            done = asyncio.Event()
            going[response] = [0, body["prompt"], done]
            await done.wait()
            return response

        app = web.Application()
        app.router.add_post("/v1/completions", answer)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", port).start()
        clock = time.perf_counter()
        while True:
            clock = max(clock + 1 / rate, time.perf_counter() - 1)
            await asyncio.sleep(max(0, clock - time.perf_counter()))
            for response, state in list(going.items()):
                at, prompt, done = state
                state[0] += 1
                if at == 0:
                    await response.write(event(tokens[0], "", prompt) + b"\n\n")
                elif at < len(events):
                    await response.write(events[at])
                else:
                    await response.write(last + b'data: {"choices":[],"usage":{}}\n\ndata: [DONE]\n\n')
                    del going[response]
                    done.set()

    asyncio.run(main())


def cpu(pids):
    """Seconds of CPU time of these processes."""
    total = 0.0
    for text in subprocess.run(["ps", "-o", "time=", "-p", ",".join(map(str, pids))], capture_output=True, text=True).stdout.split():
        days, _, rest = text.rpartition("-")
        total += sum(float(x) * 60**i for i, x in enumerate(reversed(rest.split(":")))) + 86400 * float(days or 0)
    return total


async def load(url, streams):
    async def one(session):
        body = {"model": "r1", "messages": [{"role": "user", "content": TEXT}], "stream": True}
        async with session.post(url + "/v1/chat/completions", json=body) as response:
            assert response.status == 200, await response.text()
            size, tail = 0, b""
            async for data in response.content.iter_any():
                size, tail = size + len(data), (tail + data)[-16:]
            assert tail.endswith(b"data: [DONE]\n\n")

    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=0)) as session:
        await asyncio.gather(*[one(session) for _ in range(streams)])


def free():
    with socket.create_server(("127.0.0.1", 0)) as sock:
        return sock.getsockname()[1]


def served(streams, tokens, rate, workers, folder):
    upstream, port = free(), free()
    config = folder / f"rate-{rate}.toml"
    config.write_text(
        f'[server]\nport = {port}\nworkers = {workers}\nstate = "state-{rate}"\n[upstream]\nurl = "http://127.0.0.1:{upstream}"\nmodel = "r1"\n'
        f'[model]\nid = "r1"\nfolder = "{MODEL}"\nmax_context = 1000000\ndefault_max_tokens = {tokens}\n'
    )
    fake = multiprocessing.get_context("spawn").Process(target=vllm, args=(upstream, tokens, rate), daemon=True)
    fake.start()
    gateway = subprocess.Popen([sys.executable, "-m", "fl2serve", "serve", str(config)], cwd=HERE.parent, stderr=subprocess.DEVNULL)
    try:
        for at in upstream, port:
            for _ in range(200):
                try:
                    socket.create_connection(("127.0.0.1", at), 1).close()
                    break
                except OSError:
                    time.sleep(0.05)
        url = f"http://127.0.0.1:{port}"
        asyncio.run(load(url, 8 * workers))  # warms up
        pids = [int(x) for x in subprocess.run(["pgrep", "-P", str(gateway.pid)], capture_output=True, text=True).stdout.split()]
        before, start = cpu(pids), time.perf_counter()
        asyncio.run(load(url, streams))
        wall, spent = time.perf_counter() - start, cpu(pids) - before
    finally:
        gateway.terminate()
        gateway.wait()
        fake.terminate()
    count = streams * tokens
    return {
        "streams": streams, "tokens_per_stream": tokens, "offered_tokens_per_s_per_stream": rate, "workers": workers, "wall_s": round(wall, 3),
        "delivered_tokens_per_s": round(count / wall), "delivered_share_of_offered": round(tokens / rate / wall, 4),
        "gateway_cpu_s": round(spent, 3), "gateway_cpu_us_per_token": round(1e6 * spent / count, 1), "gateway_cores_used": round(spent / wall, 3),
    }  # fmt: skip


def main():
    parser = argparse.ArgumentParser(usage=__doc__)
    parser.add_argument("--streams", type=int, default=64)
    parser.add_argument("--tokens", type=int, default=600)
    parser.add_argument("--rates", type=int, nargs="+", default=[50, 400])
    parser.add_argument("--workers", type=int, default=1)
    o = parser.parse_args()
    model = Model(Settings(id="r1", folder=MODEL))
    with tempfile.TemporaryDirectory() as folder:
        report = {
            "what": "measured: CPU cost of the gateway with a stand-in for vLLM, half of each reply hidden",
            "host": f"{platform.node()} {platform.machine()} {platform.system()} {platform.release()}, {os.cpu_count()} CPUs",
            "utc": datetime.now(UTC).isoformat(timespec="seconds"),
            "versions": {"python": platform.python_version(), "aiohttp": aiohttp.__version__, "cryptography": cryptography.__version__, "tokenizers": tokenizers.__version__},
            "command": " ".join(["python", *sys.argv]),
            "tokenizer_sha256": model.tokenizer_sha256,
            "per_event": steps(model),
            "receipt_commitments_and_signature": receipts(model, Path(folder)),
            "served": [served(o.streams, o.tokens, rate, o.workers, Path(folder)) for rate in o.rates],
        }
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
