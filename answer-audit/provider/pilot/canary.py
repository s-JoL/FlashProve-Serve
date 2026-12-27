"""A fixed streaming workload for a fresh pilot ledger. Never send private prompts here."""

import argparse
import asyncio
import hashlib
import json
import os
import time
from pathlib import Path

import httpx
from openai import AsyncOpenAI, __version__

from flashprove_serve.local_auth import local_token


def workload():
    subjects = ["train", "coffee", "book", "desk", "bridge", "cat", "bell", "river", "garden", "boat"]
    prompts = []
    for i, word in enumerate(subjects):
        prompts.extend(
            [
                f"Return just the sum of {31 + i} and {14 + 3 * i}.",
                f"Translate this to Spanish. I can see a {word}.",
                f"Write a seven-word sentence with the word {word}.",
                f"用一句中文解释什么是 {word}。",
                f"Give just the plural form of the word {word}.",
                f"Convert {i + 2} hours and 12 minutes to minutes. Reply with the number.",
                f"Return a JSON object with name set to {word} and count set to {i + 2}.",
                f"标签为 A{i + 10} 的包裹重 {i + 1} 千克。请只提取标签。",
                f"What Python expression capitalizes the first letter of '{word}'? One line.",
                f"Sort {91 - i}, {23 + i}, {61 - i} in ascending order. List numbers only.",
            ]
        )
    return prompts


def plan(pin, model, limit):
    return {
        "pin": pin,
        "model": model,
        "temperature": 0.7,
        "max_tokens": limit,
        "parallel": 8,
        "window": 100,
        "draws": 5,
        "prompts": workload(),
        "queued_probe": "What is the capital of Italy? One word.",
        "overlap_probe": "What is the capital of France? One word.",
    }


def seal(folder, obj):
    folder.mkdir(exist_ok=True, parents=True, mode=0o700)
    content = (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode()
    with (folder / "plan.json").open("xb") as f:
        f.write(content)
    digest = hashlib.sha256(content).hexdigest()
    (folder / "plan.sha256").write_text(digest + "\n")
    print("Prepared", len(obj["prompts"]), "requests", digest)


async def run(base, folder, phase):
    data = (folder / "plan.json").read_bytes()
    if hashlib.sha256(data).hexdigest() != (folder / "plan.sha256").read_text().strip():
        raise ValueError("Plan changed")
    p = json.loads(data)
    token = local_token()
    async with (
        AsyncOpenAI(base_url=base, api_key=token, max_retries=0, timeout=600) as sdk,
        httpx.AsyncClient(headers={"Authorization": "Bearer " + token}, timeout=15) as client,
    ):

        async def status():
            return (await client.get(base + "/audits")).raise_for_status().json()

        start = await status()
        if (start["profile_sha256"], start["window_requests"], start["sample_requests"]) != (
            p["pin"],
            p["window"],
            p["draws"],
        ):
            raise ValueError("Pilot policy does not match plan")
        if phase == "window" and start["receipts"]:
            raise ValueError("Use a new ledger for the workload")
        path = folder / (phase + ".jsonl")
        slots = asyncio.Semaphore(p["parallel"])
        with path.open("x", buffering=1) as log:

            async def ask(index, question, kind):
                async with slots:
                    row = dict(index=index, kind=kind, started=time.time(), first_s=None, openai=__version__)
                    then = time.monotonic()
                    parts = []
                    try:
                        answer = await sdk.chat.completions.create(
                            model=p["model"],
                            messages=[{"role": "user", "content": question}],
                            max_tokens=p["max_tokens"],
                            temperature=p["temperature"],
                            stream=True,
                            stream_options={"include_usage": True},
                        )
                        async with answer:
                            async for chunk in answer:
                                row["id"] = chunk.id
                                for choice in chunk.choices:
                                    text = choice.delta.content or ""
                                    if text.strip() and row["first_s"] is None:
                                        row["first_s"] = round(time.monotonic() - then, 4)
                                    parts.append(text)
                                    if choice.finish_reason:
                                        row["finish"] = choice.finish_reason
                                if chunk.usage:
                                    row["total"] = chunk.usage.total_tokens
                        if "finish" not in row or "total" not in row:
                            raise ValueError("Incomplete stream")
                    except Exception as exc:
                        row["error"] = type(exc).__name__
                    row.update(
                        seconds=round(time.monotonic() - then, 4), ended=time.time(), answer="".join(parts)
                    )
                    log.write(json.dumps(row, ensure_ascii=False) + "\n")
                    if index % 10 == 0 or kind != "workload" or "error" in row:
                        print(
                            index,
                            kind,
                            row.get("error", row.get("finish")),
                            row["seconds"],
                            len(row["answer"]),
                            flush=True,
                        )

            if phase == "window":
                # Stop after the first wave if the provider is unavailable.
                for offset in range(0, len(p["prompts"]), p["parallel"]):
                    await asyncio.gather(
                        *(
                            ask(i, p["prompts"][i], "workload")
                            for i in range(offset, min(offset + p["parallel"], len(p["prompts"])))
                        )
                    )
                    if not (await status())["receipts"].get("SIGNED"):
                        raise RuntimeError("No usable receipts")
                for n in range(8):
                    state = await status()
                    if state["receipts"].get("SIGNED", 0) >= p["window"]:
                        break
                    await ask(100 + n, f"Return just the number {51 + n} in English words.", "replacement")
                for _ in range(30):
                    state = await status()
                    if state["recent_jobs"] and state["recent_jobs"][0]["audit_id"]:
                        break
                    await asyncio.sleep(0.5)
                else:
                    raise RuntimeError("No challenge acknowledgement, inspect state")
                (folder / "before-probe.json").write_text(json.dumps(state))
                await ask(0, p["queued_probe"], "queued_probe")
            else:
                if start["audits"].get("PENDING") != p["draws"]:
                    raise ValueError("Expected a pending proof")
                await ask(0, p["overlap_probe"], "overlap_probe")
            snapshot = await status()
            (folder / (phase + "-end.json")).write_text(json.dumps(snapshot))
            print(snapshot["receipts"], snapshot["audits"])


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "window", "overlap"))
    parser.add_argument("folder", type=Path)
    parser.add_argument("--pin")
    parser.add_argument("--port", type=int, default=8181)
    parser.add_argument("--model", default="ds-r1-8b")
    parser.add_argument("--limit", type=int, default=650)
    args = parser.parse_args()
    if args.phase == "prepare":
        if not args.pin:
            parser.error("--pin is required")
        seal(args.folder, plan(args.pin, args.model, args.limit))
    else:
        asyncio.run(run(f"http://127.0.0.1:{args.port}/v1", args.folder, args.phase))
