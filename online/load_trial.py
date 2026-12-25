"""Four matched SDK conditions and two pre-signing interventions. Isolated lab only."""

import asyncio
import hashlib
import os
import time
from pathlib import Path

import openai
from decision import ensure, read, save

QUESTIONS = [
    "What number comes after 73? Give only the number.",
    "Complete the word pair with one word. Hot and ...",
    "How many days are in a week? Answer in one short sentence.",
    "Name the capital of Japan. Answer in one word.",
    "Translate hello into Spanish. Output the translation only.",
    "What is 7 plus 6? Answer briefly.",
    "Give one synonym for fast.",
    "Which planet is known as the red planet? Name only.",
    "How many hours are in two days? Give only the number.",
    "Which is larger, 19 or 23? Give the larger number only.",
    "Give the chemical symbol for gold.",
    "Write one short sentence about rain.",
    "Name the ocean between California and Japan.",
    "What is the plural form of mouse? One word.",
    "How many sides does a square have?",
    "Translate good morning into French. Give only the translation.",
    "Name one fruit that is usually yellow.",
    "How many seconds are in one minute? Give just the number.",
    "Write the word cloud in uppercase.",
    "What color is fresh snow? One word.",
    "用一个词概括春天。",
    "中国的首都是哪里？只回答城市名。",
    "把 apple 翻译成中文，只输出译文。",
    "五加三等于几？只回答数字。",
    "What is eight times three? Give the result.",
    "Name the capital of Italy. One word.",
    "How many months make a year?",
    "Write one sentence about a boat.",
    "Translate goodbye into Spanish. Only the translation.",
    "Which is smaller, 12 or 18?",
    "What does a thermometer measure? One word.",
    "What is the past tense of walk? Give only the verb.",
    "Give the next number in the sequence 2, 4, 6, 8.",
    "How many legs does a spider have?",
    "What is the square root of 81? Answer briefly.",
    "Give a short definition of a river.",
    "一小时有多少分钟？只回答数字。",
    "法国的首都是哪里？只回答城市名。",
    "将 water 翻译成中文。",
    "写一句关于月亮的话。",
]


def sdk(base, secret):
    return openai.AsyncOpenAI(
        api_key=secret, base_url=base + "/v1", timeout=120, max_retries=0
    )


EXTRA = [
    "Write the number 247 in digits. Answer only with the number.",
    "Which number comes immediately before 81? Give the number.",
    "What is 3 plus 4? Explain in one sentence.",
    "How many days are in two weeks? Include the number in digits.",
    "What is 12 times 4? Show one line of work.",
    "How many minutes are there in three hours? Use digits.",
    "What is half of 96? Give the result as a number.",
    "A box has 15 pencils. I take 2. How many are left? Give a number.",
]
ARMS = ["short", "signed", "sampled", "all"]


def schedule():
    # Rotate the order within each block. Eight simultaneous SDK calls per wave.
    rows = []
    for i in range(5):
        offset = i % 4
        indices = list(range(8 * i, 8 * i + 8))
        for arm in ARMS[offset:] + ARMS[:offset]:
            rows.append((arm, indices))
    for i in range(5):
        indices = list(range(8 * i, 8 * i + 8))
        for arm in ["sampled", "signed"] if i % 2 == 0 else ["signed", "sampled"]:
            rows.append((arm, indices))
    for arm in ("digit", "suffix"):
        rows.append((arm, list(range(40, 48))))
    return rows


async def main(home):
    ensure(
        len(QUESTIONS) == 40 and os.getenv("REFERENCE_MODE") == "prefill",
        "unexpected configuration",
    )
    dest = home / "load"
    dest.mkdir(mode=0o700)
    prompts = QUESTIONS + EXTRA
    save(
        dest / "plan.json",
        dict(
            prompts=prompts,
            schedule=schedule(),
            budget=640,
            short=256,
            concurrency=8,
            temperature=0,
            reference="largest positive gap among ordinary top tokens in one teacher-forced prefill",
            sample=0.05,
            metric="Count every request and every signed receipt. Compare the short and signed long budgets on the first 40 calls each. Compare 5% and 0% on all 80 pairs. Wait for candidates, not proofs, between waves. Separate both interventions.",
        ),
    )
    token = (home / "adapter.key").read_text().strip()
    clients = {
        name: sdk("http://127.0.0.1:" + os.environ[name], token)
        for name in ("ADAPTER_PORT", "CONTROL_PORT", "SAMPLED_PORT")
    }

    async def call(arm, i):
        client = clients[
            {
                "short": "CONTROL_PORT",
                "signed": "CONTROL_PORT",
                "sampled": "SAMPLED_PORT",
            }.get(arm, "ADAPTER_PORT")
        ]
        start = time.perf_counter()
        row = dict(arm=arm, i=i, started=time.time(), state="failed", first=None)
        try:
            events = await client.chat.completions.create(
                model="ds-r1-8b",
                messages=[dict(role="user", content=prompts[i])],
                temperature=0,
                stream=True,
                stream_options={"include_usage": True},
                max_tokens=256 if arm == "short" else 640,
            )
            pieces = []
            summary = None
            finish = None
            req = None
            async for e in events:
                if req is None:
                    req = e.id.removeprefix("chatcmpl-")
                if e.usage:
                    summary = e.usage
                if not e.choices:
                    continue
                c = e.choices[0]
                finish = c.finish_reason or finish
                if c.delta.content:
                    pieces.append(c.delta.content)
                    if row["first"] is None and c.delta.content.strip():
                        row["first"] = time.perf_counter() - start
            elapsed = time.perf_counter() - start
            text = "".join(pieces)
            a = read(home / "accepted" / (req + ".json"))
            ensure(a["id"] == req and summary is not None, "invalid stream")
            row.update(
                req=req,
                latency=elapsed,
                selected=a["selected"],
                signed_at=a["received"],
                chars=len(text),
                nonblank=bool(text.strip()),
                output_sha256=hashlib.sha256(text.encode()).hexdigest(),
                tokens=summary.completion_tokens,
                prompt=summary.prompt_tokens,
                finish=finish,
                state="ok",
            )
        except Exception as exc:
            row.update(error=type(exc).__name__, latency=time.perf_counter() - start)
        return row

    try:
        (home / "experiment-arm").write_text("native")
        warm = await call("signed", 0)
        ensure(warm["state"] == "ok", "warmup failed")
        for w, (arm, indices) in enumerate(schedule()):
            (home / "experiment-arm").write_text(
                arm if arm in ("digit", "suffix") else "native"
            )
            t = time.perf_counter()
            rows = await asyncio.gather(*(call(arm, i) for i in indices))
            serving = time.perf_counter() - t
            for r in rows:
                if r.get("selected"):
                    f = r["req"] + ".json"
                    for _ in range(2400):
                        if any(
                            (home / d / f).exists() for d in ("pending", "declined")
                        ):
                            break
                        await asyncio.sleep(0.025)
                    else:
                        raise TimeoutError("no decision from candidate search")
            save(
                dest / f"wave-{w:02}.json",
                dict(
                    wave=w,
                    arm=arm,
                    rows=rows,
                    serving=serving,
                    drained=time.perf_counter() - t,
                ),
            )
            print(
                w,
                arm,
                round(serving, 2),
                sum(x.get("selected", False) for x in rows),
                sum(x.get("nonblank", False) for x in rows),
                [x.get("error") for x in rows if x["state"] != "ok"],
                flush=True,
            )
            ensure(any(x["state"] == "ok" for x in rows), "route unavailable")
        save(dest / "complete.json", dict(time=time.time()))
    finally:
        (home / "experiment-arm").write_text("native")
        for c in clients.values():
            await c.close()


if __name__ == "__main__":
    os.umask(0o077)
    asyncio.run(main(Path(os.environ["HOME_DIR"])))
