"""Record a targeted challenge and a time series of fresh SDK calls. Compare against actual proof intervals separately."""

import argparse
import json
import os
import time
from pathlib import Path

import httpx
from openai import APIError, OpenAI

url = os.environ.get("CUSTOMER_URL", "http://127.0.0.1:8181/v1")
base = Path(os.environ["CUSTOMER_DIR"])
secret = (base / "local.token").read_text().strip()


def run(path, count, step):
    os.umask(0o077)
    with (
        path.open("x", buffering=1) as out,
        httpx.Client(
            base_url=url,
            timeout=30,
            trust_env=False,
            headers={"Authorization": "Bearer " + secret},
        ) as http,
        OpenAI(base_url=url, api_key=secret, max_retries=0, timeout=600) as sdk,
    ):

        def write(**data):
            line = json.dumps({"at": time.time(), **data})
            print(line, flush=True)
            print(line, file=out, flush=True)
            os.fsync(out.fileno())

        def ask(index, prompt, limit):
            started = time.time()
            first = None
            text = ""
            usage = None
            for event in sdk.chat.completions.create(
                model="ds-r1-8b",
                messages=[{"role": "user", "content": prompt}],
                temperature=0.7,
                max_tokens=limit,
                stream=True,
                stream_options={"include_usage": True},
            ):
                if event.choices:
                    part = event.choices[0].delta.content or ""
                    if part.strip() and first is None:
                        first = time.time()
                    text += part
                if event.usage is not None:
                    usage = event.usage
                    req = event.id.removeprefix("chatcmpl-")
            ended = time.time()
            if usage is None:
                raise RuntimeError("No final usage")
            row = http.get("/receipts/" + req).raise_for_status().json()
            assert (
                row["receipt"] == "SIGNED"
                and row["usage"]["total"] == usage.total_tokens
            )
            assert (
                row["usage"]["hidden_reasoning"]
                == usage.completion_tokens_details.reasoning_tokens
            )
            write(
                kind="receipt",
                index=index,
                start=started,
                first=first,
                end=ended,
                req=req,
                counts=row["usage"],
                finish=row["finish"],
                nonempty=bool(text.strip()),
                duration=round(ended - started, 3),
            )
            return req, text

        initial = http.get("/audits").raise_for_status().json()
        assert initial["profile_sha256"] == (base / "pin").read_text().strip()
        write(kind="profile", profile=initial["profile_sha256"])
        main, text = ask(
            0,
            "How many seconds are in three minutes? Give only the number and unit.",
            512,
        )
        if not text.strip():
            raise RuntimeError("No visible text. No challenge submitted.")
        t = time.time()
        result = http.post("/receipts/" + main + "/audit").raise_for_status().json()
        write(kind="challenge", start=t, req=main, job=result["job"])
        last = None
        next_call = t + 8
        n = 0
        while time.time() - t < 7200:
            row = http.get("/receipts/" + main).raise_for_status().json()
            status = row["requested"]
            if status["outcome"] != "PENDING":
                write(kind="verdict", req=main, **status)
                return 0 if status["outcome"] == "VERIFIED" else 2
            jobs = http.get("/audits").raise_for_status().json()["recent_jobs"]
            job = next(x for x in jobs if x["id"] == result["job"])
            mark = (job["state"], job["audit_id"], len(job["provider"]))
            if last != mark:
                write(kind="provider", job=job)
                last = mark
            if time.time() >= next_call and n < count:
                n += 1
                next_call = time.time() + step
                try:
                    ask(n, f"What is {n + 10} plus 2? Reply with only the number.", 320)
                except (
                    APIError,
                    httpx.HTTPError,
                    ValueError,
                    AssertionError,
                    RuntimeError,
                ) as e:
                    write(kind="failed", index=n, reason=type(e).__name__)
            else:
                time.sleep(3)
        write(kind="timeout")
        return 3


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    p.add_argument("--probes", type=int, default=22)
    p.add_argument("--every", type=int, default=55)
    a = p.parse_args()
    raise SystemExit(run(a.output, a.probes, a.every))
