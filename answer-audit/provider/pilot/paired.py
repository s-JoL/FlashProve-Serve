"""Private paired latency test on the provider host, never exports model input IDs or generated text."""

import argparse
import hashlib
import json
import os
import secrets
import shutil
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
from fl2serve.config import load
from fl2serve.model import Model
from fl2serve.upstream import body_of
from fl2serve_client import Client, Profile, Unsettled, Verdict

PIN = "05eabf8a3ac5cc435cb0abf957680792bfecdb376d78d900b3c48d1b05184643"
QUESTIONS = [
    "What is 4 + 8? Give only the number.",
    "How many wheels does a bicycle have? One word.",
    "What is 6 + 1? Number only.",
    "What comes after Friday? One word.",
    "Write the plural of cat. One word.",
    "How many hours in a day? Number only.",
    "What language is 'bonjour'? One word.",
    "What is 10 minus 3? Number only.",
]
LIMIT = 96


def measure(live, output, mode):
    private = live / "private/online"
    c = load(private / "provider.toml")
    model = Model(c.model)
    secret = model.hidden_system(
        c.hidden_system.versions[c.hidden_system.active].read_text()
    )
    out = output.resolve()
    out.mkdir(mode=0o700)
    profile = out / "pin"
    profile.mkdir()
    shutil.copyfile(live / "customer-profile.json", profile / "profile.json")
    for f in ["tokenizer.json", "tokenizer_config.json"]:
        shutil.copyfile(c.model.folder / f, profile / f)
    shutil.copytree(live / "online/pins/kit", profile / "kit")
    pinned = Profile.load(profile, PIN)
    assert len(secret) == pinned["system_lengths"]["v1"]
    plan = {
        "profile": PIN,
        "mode": mode,
        "temperature": 0,
        "max_tokens": LIMIT,
        "parallel": 1,
        "questions": QUESTIONS,
    }
    raw = json.dumps(plan, indent=2).encode()
    (out / "plan.json").write_bytes(raw)
    print("plan", hashlib.sha256(raw).hexdigest(), flush=True)
    if mode == "check":
        return

    def direct(messages):
        public = model.prompt(messages)
        request = SimpleNamespace(
            prompt=[public[0], *secret, *public[1:]],
            temperature=0,
            max_tokens=LIMIT,
            req_id=secrets.token_hex(16),
        )
        body = body_of(request, c.upstream, model.stops)
        assert "vllm_xargs" not in body
        done, usage = False, None
        with native.stream("POST", "/v1/completions", json=body) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                if not line.startswith("data: "):
                    continue
                if line == "data: [DONE]":
                    done = True
                    break
                chunk = json.loads(line[6:])
                if chunk.get("usage"):
                    usage = chunk["usage"]
        if not done or not usage or usage["prompt_tokens"] != len(request.prompt):
            raise ValueError("Partial baseline")
        return {"prompt": usage["prompt_tokens"], "reply": usage["completion_tokens"]}

    def signed(messages):
        stream = customer.chat.completions.create(
            messages=messages, max_tokens=LIMIT, temperature=0, stream=True
        )
        for _ in stream:
            pass
        if stream.report.verdict != Verdict.VERIFIED or not stream.stage1:
            raise ValueError("Missing stage one receipt")
        receipt = stream.stage1.receipt
        return {
            "prompt": receipt["prompt_len"],
            "reply": receipt["reply_len"],
            "visible": receipt["usage"]["visible"],
        }

    with (
        httpx.Client(
            base_url=c.upstream.url,
            headers={"Authorization": "Bearer " + c.upstream.api_key},
            timeout=300,
            trust_env=False,
        ) as native,
        Client(
            f"http://127.0.0.1:{c.server.port}",
            pinned,
            out / "records",
            (private / "gateway.token").read_text().strip(),
        ) as customer,
        (out / "latency.jsonl").open("x", buffering=1) as log,
    ):
        for index, question in enumerate(["What is 2+2?", *QUESTIONS], start=-1):
            pair = ["direct", "signed"] if index % 2 == 0 else ["signed", "direct"]
            for variant in pair:
                if mode != "pairs" and variant != mode:
                    continue
                row = {
                    "arm": variant,
                    "pair": index,
                    "warmup": index < 0,
                    "start": time.time(),
                }
                begin = time.monotonic()
                try:
                    row.update(
                        (signed if variant == "signed" else direct)(
                            [{"role": "user", "content": question}]
                        )
                    )
                except (httpx.HTTPError, ValueError, Unsettled, KeyError) as e:
                    row["failure"] = type(e).__name__
                row.update(wall_s=round(time.monotonic() - begin, 4), end=time.time())
                print(json.dumps(row), file=log)
                print(row, flush=True)
                if "failure" in row:
                    raise SystemExit("Incomplete run retained")


if __name__ == "__main__":
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("live", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("mode", choices=["check", "pairs", "direct", "signed"])
    a = p.parse_args()
    measure(a.live.resolve(), a.output, a.mode)
