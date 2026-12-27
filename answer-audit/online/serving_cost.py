"""Time the signed SDK path against direct vLLM on identical input tokens.

This test uses only the fixed public load_trial questions. Capture the incoming
token arrays for the direct path during warm-up and keep them private. Signed
calls run with selection off. The separate sampling trial measures selection.
"""

import asyncio
import argparse
import os
import json
import math
import statistics
import time
import secrets
from pathlib import Path
from types import SimpleNamespace

BUDGET = 640


def plan():
    # Same eight prompts, once per path, then reverse the order on the next pass.
    for rep in range(2):
        for i in range(5):
            arms = ["direct", "signed"]
            if (rep + i) % 2:
                arms.reverse()
            for arm in arms:
                yield rep, arm, list(range(8 * i, 8 * i + 8))


async def capture(gateway, home):
    from load_trial import QUESTIONS
    from decision import ensure, save

    upstream = gateway.upstream.generate
    seen = {}

    async def record(req, stops):
        i = QUESTIONS.index(req.messages[-1]["content"])
        cfg = dict(
            prompt=list(req.prompt),
            stops=list(stops),
            max_tokens=req.max_tokens,
            temperature=req.temperature,
        )
        ensure(
            cfg["temperature"] == 0 and cfg["max_tokens"] == BUDGET,
            "bad request profile",
        )
        if i not in seen:
            save(home / "inputs" / f"{i}.json", cfg)
            seen[i] = cfg
        ensure(seen[i] == cfg, "backend inputs changed")
        return await upstream(req, stops)

    gateway.upstream.generate = record


async def run(home):
    from decision import ensure, read, save
    from load_trial import QUESTIONS, sdk
    from fl2serve.upstream import Upstream
    from fl2serve.config import Upstream as Settings
    from interventions import drain

    client = sdk(
        "http://127.0.0.1:" + os.environ["ADAPTER_PORT"],
        (home / "adapter.key").read_text().strip(),
    )
    bare = Upstream(
        Settings(
            os.environ["UPSTREAM"],
            "ds-r1-8b",
            Path(os.environ["UPSTREAM_KEY"]).read_text().strip(),
            swap=(2822, 3775),
        )
    )
    inputs = {}

    async def signed(i):
        t = time.perf_counter()
        stream = await client.chat.completions.create(
            model="ds-r1-8b",
            messages=[dict(role="user", content=QUESTIONS[i])],
            temperature=0,
            stream=True,
            stream_options={"include_usage": True},
            max_tokens=BUDGET,
        )
        usage = finish = req = None
        async for chunk in stream:
            req = chunk.id.removeprefix("chatcmpl-")
            usage = chunk.usage or usage
            if chunk.choices:
                finish = chunk.choices[0].finish_reason or finish
        elapsed = time.perf_counter() - t
        ensure(req and usage and finish in ("stop", "length"), "stream incomplete")
        return dict(
            i=i,
            latency=elapsed,
            prompt=usage.prompt_tokens,
            tokens=usage.completion_tokens,
            finish=finish,
        ), req

    async def direct(i):
        t = time.perf_counter()
        q = SimpleNamespace(req_id=secrets.token_hex(16), **inputs[i])
        tokens, finish = await drain(await bare.generate(q, q.stops))
        return dict(
            i=i,
            latency=time.perf_counter() - t,
            prompt=len(q.prompt),
            tokens=len(tokens),
            finish=finish,
        ), None

    async def wave(arm, indices):
        call = signed if arm == "signed" else direct
        t = time.perf_counter()
        results = await asyncio.gather(*(call(i) for i in indices))
        wall = time.perf_counter() - t
        rows = []
        for row, req in results:
            if req:
                a = read(home / "accepted" / (req + ".json"))
                ensure(a["id"] == req and not a["selected"], "receipt failed")
            rows.append(row)
        return dict(arm=arm, seconds=wall, rows=rows)

    try:
        ensure(not (home / "waves").exists(), "use a fresh private directory")
        for start in range(0, 40, 8):
            indices = list(range(start, start + 8))
            await wave("signed", indices)
            for i in indices:
                inputs[i] = read(home / "inputs" / f"{i}.json")
            await wave("direct", indices)
        print("WARMED", flush=True)
        waves = []
        for j, (rep, arm, indices) in enumerate(plan()):
            result = await wave(arm, indices)
            result["rep"] = rep
            save(home / "waves" / f"{j:02}.json", result)
            print(j, arm, round(result["seconds"], 3), flush=True)
            waves.append(result)
        metrics(waves)
        save(home / "serving_waves.json", waves)
    finally:
        await client.close()
        await bare.close()


def metrics(waves):
    def need(x):
        if not x:
            raise ValueError("incomplete benchmark")

    need(len(waves) == 20)
    paired = {}
    for w, (rep, arm, ids) in zip(waves, plan()):
        need(w["rep"] == rep and w["arm"] == arm and [x["i"] for x in w["rows"]] == ids)
        for x in w["rows"]:
            need(
                0 < x["tokens"] <= BUDGET
                and 0 < x["latency"] <= w["seconds"]
                and x["finish"] in ("stop", "length")
            )
            p = paired.setdefault((rep, x["i"]), {})
            need(not p or next(iter(p.values()))["prompt"] == x["prompt"])
            p[arm] = x
    need(len(paired) == 80 and all(len(x) == 2 for x in paired.values()))
    out = {}
    for name in ["direct", "signed"]:
        ws = [x for x in waves if x["arm"] == name]
        sec = sum(w["seconds"] for w in ws)
        lat = sorted(x["latency"] for w in ws for x in w["rows"])
        tokens = sum(x["tokens"] for w in ws for x in w["rows"])
        out[name] = dict(
            calls=len(lat),
            tokens=tokens,
            seconds=sec,
            rps=len(lat) / sec,
            tokens_per_s=tokens / sec,
            p50=statistics.median(lat),
            p95=lat[math.ceil(0.95 * len(lat)) - 1],
        )
    out["relative"] = {
        k: out["signed"][k] / out["direct"][k] - 1
        for k in ("rps", "tokens_per_s", "p50", "p95")
    }
    out["same_lengths"] = sum(
        p["direct"]["tokens"] == p["signed"]["tokens"] for p in paired.values()
    )
    out["signed_slower_waves"] = sum(
        a["seconds"] > b["seconds"]
        if a["arm"] == "signed"
        else b["seconds"] > a["seconds"]
        for a, b in zip(waves[::2], waves[1::2])
    )
    return out


if __name__ == "__main__":
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["serve", "run", "report"])
    a = p.parse_args()
    if a.action == "report":
        print(
            json.dumps(
                metrics(
                    json.loads(
                        Path(__file__).with_name("serving_waves.json").read_text()
                    )
                ),
                indent=2,
                sort_keys=True,
            )
        )
    else:
        from live import serve

        home = Path(os.environ["HOME_DIR"])
        asyncio.run(serve(home, 0, capture) if a.action == "serve" else run(home))
