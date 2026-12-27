"""Send a Chat Completions call, or look up an earlier request and ask for its proof."""

import argparse
import json
import time

import httpx
from openai import OpenAI

from flashprove_serve.local_auth import local_token

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("question", nargs="?")
p.add_argument("--id", help="Existing request id. No generation is repeated.")
p.add_argument("--port", type=int, default=8181)
p.add_argument("--max-tokens", type=int, default=650)
p.add_argument("--audit", action="store_true", help="Request additional proof work from your provider")
p.add_argument("--wait", type=int, default=0, help="Seconds to wait for a selected or requested proof")
args = p.parse_args()
if bool(args.id) == bool(args.question):
    p.error("provide a question or --id")
token = local_token()
base = f"http://127.0.0.1:{args.port}/v1"
with httpx.Client(base_url=base, headers={"Authorization": "Bearer " + token}, trust_env=False) as http:
    req = args.id
    if not req:
        with OpenAI(base_url=base, api_key=token, max_retries=0, timeout=600) as sdk:
            response = sdk.chat.completions.create(
                model=sdk.models.list().data[0].id,
                messages=[{"role": "user", "content": args.question}],
                max_tokens=args.max_tokens,
                temperature=0.7,
            )
        print(response.choices[0].message.content)
        req = response.id
    path = "/receipts/" + req
    info = http.get(path).raise_for_status().json()
    print(json.dumps(info, ensure_ascii=False, indent=2), flush=True)
    if args.audit and not info["requested"] and info["outcome"] not in ("PENDING", "VERIFIED"):
        print(http.post(path + "/audit").raise_for_status().json(), flush=True)
        info = http.get(path).raise_for_status().json()
    end = time.monotonic() + args.wait
    while True:
        status = (info["requested"] or info)["outcome"]
        if status != "PENDING" or time.monotonic() >= end:
            break
        time.sleep(min(5, end - time.monotonic()))
        info = http.get(path).raise_for_status().json()
    print(json.dumps(info["requested"] or {"outcome": status, "report": info["report"]}, ensure_ascii=False))
    if status in ("REJECTED", "FAULT_OR_UNSETTLED") or (args.wait and status == "PENDING"):
        raise SystemExit(2)
