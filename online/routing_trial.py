"""Controlled lab only. Request-level routing, all accepted receipts selected.
The reference search, statement builder and verifier never read the route log.
"""

import argparse
import asyncio
import hashlib
import os
import random
import time
from pathlib import Path
from types import SimpleNamespace

from decision import ensure, read, save
from fl2serve.config import Upstream as Settings
from fl2serve.upstream import Upstream, renumbered
from fl2serve_client.stream import read_stream
from interventions import Answer, drain
from live import serve
from load_trial import sdk
from tokenizers import Tokenizer

BUDGET = 640
PROMPTS = [
    "What is 9 plus 8? Give just the result.",
    "A dozen eggs cost 6 dollars. How much does one egg cost?",
    "A meeting starts at 10:15 and lasts 40 minutes. What time does it end?",
    "How many minutes are in a quarter of an hour?",
    "Write 0.75 as a fraction in lowest terms.",
    "Which is greater, 3.7 or 3.17? Answer with the larger number.",
    "A 12-page booklet has 3 pages left to read. How many have been read?",
    "How many meters are in two and a half kilometers?",
    "Give the next term in the sequence 3, 6, 12, 24.",
    "What is 15 percent of 200? Give the result.",
    "Name the capital city of Portugal.",
    "Which planet is closest to the Sun?",
    "What gas do plants take in for photosynthesis?",
    "Which instrument measures air pressure?",
    "Name the author of Pride and Prejudice.",
    "What is water's freezing point in Celsius at standard pressure?",
    "What is the largest mammal on Earth?",
    "What is the opposite of clockwise?",
    "What do we call a shape with eight sides?",
    "In which country is the city of Kyoto?",
    "Rewrite in the past tense. I buy a ticket.",
    "Translate 'See you tomorrow' into French.",
    "Sort these words alphabetically and separate them with commas. pear, lemon, apple",
    "Suggest a subject line for an email moving a meeting to Friday.",
    "Summarize in one sentence. A train was delayed by snow. It arrived twenty minutes late.",
    "Give a short Python expression for the last item in a list named values.",
    "Write a one-sentence apology for a delayed shipment.",
    "Return the initials of the name Ada Lovelace.",
    "Explain to a child why a shadow moves. One sentence.",
    "Suggest a short name for a small bakery by the ocean.",
    "一周有多少个小时？只写数字。",
    "把“早上好”翻译成英语。",
    "列出两种常见的绿色蔬菜。",
    "地球的天然卫星叫什么？",
    "一句话解释为什么会有白天和黑夜。",
    "用一句话提醒同事明天带伞。",
    "一个正方形边长五厘米，周长是多少？",
    "把下面的词按时间先后排列。晚上、早上、中午。",
    "给一篇介绍自行车旅行的文章取一个简短标题。",
    "水在标准大气压下多少摄氏度沸腾？",
]


def schedule():
    # Each prompt appears once on each route. Mix four of each per wave.
    rng = random.Random(261133741)
    ids = list(range(len(PROMPTS)))
    rng.shuffle(ids)
    plan = []
    for pos in range(0, len(ids), 8):
        first = [(i, "8B" if j < 4 else "3B") for j, i in enumerate(ids[pos : pos + 8])]
        second = [(i, "8B" if role == "3B" else "3B") for i, role in first]
        for row in (first, second):
            rng.shuffle(row)
            plan.append(row)
    return plan


def render_3b(user):
    return (
        "<|begin_of_text|><|start_header_id|>system<|end_header_id|>\n\nAnswer briefly.<|eot_id|>"
        "<|start_header_id|>user<|end_header_id|>\n\n"
        + user
        + "<|eot_id|><|start_header_id|>assistant<|end_header_id|>\n\n<think>\n"
    )


def normalize(ids, finish, tok):
    """Map only the separator and end marker to the advertised wire format.
    Re-encode each side at the boundary, checking the rendered bytes. Preserve the response.
    """
    ensure(finish in ("stop", "length") and ids, "invalid 3B output")
    stop = finish == "stop"
    if stop:
        ensure(ids[-1] in (128001, 128008, 128009), "unexpected 3B stop")
    raw = ids[:-1] if stop else ids
    ensure(all(0 <= i < 128000 for i in raw), "unexpected 3B control")
    text = tok.decode(raw, skip_special_tokens=False)
    front, marker, back = text.partition("</think>")
    if marker:

        def enc(s):
            t = tok.encode(s, add_special_tokens=False).ids
            ensure(
                tok.decode(t, skip_special_tokens=False) == s
                and all(i < 128000 for i in t),
                "changed 3B content",
            )
            return t

        mapped = enc(front) + [128014] + enc(back)
    else:
        mapped = raw
    mapped = renumbered(mapped, (2822, 3775))
    if stop:
        mapped.append(128001)
    ensure(len(mapped) <= BUDGET, "normalization exceeds budget")
    return mapped, bool(marker)


async def install(gateway, home):
    upstream = gateway.upstream.generate
    small = Upstream(
        Settings(os.environ["SMALL_URL"], "small", gateway.config.upstream.api_key)
    )
    tok = Tokenizer.from_file(os.environ["SMALL_TOKENIZER"])
    plan = schedule()

    async def route(req, stops):
        i = PROMPTS.index(req.messages[-1]["content"])
        wave = int((home / "wave").read_text())
        role = dict(plan[wave])[i]
        ensure(req.temperature == 0 and req.max_tokens == BUDGET, "wrong policy")
        log = dict(id=req.req_id, role=role, i=i, wave=wave)
        if role == "8B":
            result = await upstream(req, stops)
        else:
            # No 8B generation, reasoning, or continuation is read to construct this request.
            q = SimpleNamespace(
                prompt=tok.encode(render_3b(PROMPTS[i]), add_special_tokens=False).ids,
                temperature=0,
                req_id=req.req_id,
                max_tokens=BUDGET,
            )
            raw, finish = await drain(await small.generate(q, [128001, 128008, 128009]))
            mapped, marker = normalize(raw, finish, tok)
            log.update(
                raw_tokens=len(raw), normalized_tokens=len(mapped), has_separator=marker
            )
            result = Answer(mapped, finish, 0)
        save(home / "route" / (req.req_id + ".json"), log)
        return result

    gateway.upstream.generate = route
    return small


async def run(home):
    dest = home / "load"
    dest.mkdir(mode=0o700)
    save(
        dest / "plan.json",
        dict(
            prompts=PROMPTS,
            schedule=schedule(),
            budget=BUDGET,
            temperature=0,
            sample_rate=1,
        ),
    )
    client = sdk(
        "http://127.0.0.1:" + os.environ["ADAPTER_PORT"],
        (home / "adapter.key").read_text().strip(),
    )

    async def call(i, w):
        row = dict(i=i, wave=w, state="failed", started=time.time())
        try:
            pieces = []
            req = None
            stream = await client.chat.completions.create(
                model="ds-r1-8b",
                temperature=0,
                max_tokens=BUDGET,
                stream=True,
                stream_options={"include_usage": True},
                messages=[dict(role="user", content=PROMPTS[i])],
            )
            usage = None
            async for event in stream:
                identity = event.id.removeprefix("chatcmpl-")
                if req is None:
                    req = identity
                ensure(identity == req, "stream changed")
                if event.usage:
                    usage = event.usage
                if event.choices:
                    pieces.append(event.choices[0].delta.content or "")
            a = read(home / "accepted" / (req + ".json"))
            ensure(
                usage is not None and a["id"] == req and a["selected"],
                "incomplete sample",
            )
            text = "".join(pieces)
            ensure(
                read_stream(
                    (home / "records" / a["folder"] / "stream.sse").read_bytes()
                ).text
                == text,
                "different customer view",
            )
            row.update(
                req=req,
                state="ok",
                tokens=usage.completion_tokens,
                prompt=usage.prompt_tokens,
                signed_at=a["received"],
                output_sha256=hashlib.sha256(text.encode()).hexdigest(),
                nonblank=bool(text.strip()),
            )
        except Exception as exc:
            row["error"] = type(exc).__name__
        return row

    try:
        for w, pairs in enumerate(schedule()):
            (home / "wave").write_text(str(w))
            data = await asyncio.gather(*(call(i, w) for i, _ in pairs))
            save(dest / f"wave-{w:02}.json", data)
            ok = [x for x in data if x["state"] == "ok"]
            print(
                "WAVE",
                w,
                "signed",
                len(ok),
                "nonblank",
                sum(x["nonblank"] for x in ok),
                flush=True,
            )
            for _ in range(2400):
                if all(
                    any(
                        (home / d / (x["req"] + ".json")).exists()
                        for d in ("pending", "declined")
                    )
                    for x in ok
                ):
                    break
                await asyncio.sleep(0.05)
            else:
                raise TimeoutError("candidate search did not drain")
            ensure(ok, "all requests failed")
        save(dest / "complete.json", dict(time=time.time()))
    finally:
        await client.close()


if __name__ == "__main__":
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=["serve", "run"])
    args = p.parse_args()
    home = Path(os.environ["HOME_DIR"])
    ensure(
        len(set(PROMPTS)) == 40 and os.getenv("REFERENCE_MODE", "prefill") == "prefill",
        "wrong plan",
    )
    asyncio.run(serve(home, 1, install) if args.mode == "serve" else run(home))
