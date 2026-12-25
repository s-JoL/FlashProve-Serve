"""Make a signed conversation or explicitly request and follow its group audit."""

import argparse
import json
import secrets
import time

import httpx
from openai import OpenAI

from flashprove_serve.local_auth import local_token

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("questions", nargs="*", help="One complete user message per argument")
p.add_argument(
    "--chat", help="Chat identifier for reading status or requesting a proof"
)
p.add_argument(
    "--audit",
    action="store_true",
    help="Seal this chat and spend provider proof budget",
)
p.add_argument("--wait", type=int, default=0, help="Seconds to poll for the proof")
p.add_argument("--budget", type=int, default=600)
p.add_argument("--model", default="ds-r1-8b")
args = p.parse_args()
if bool(args.questions) == bool(args.chat):
    p.error("Give questions for a new chat or --chat NAME for a recorded chat")
base = "http://127.0.0.1:8183/v1"
name = args.chat or secrets.token_hex(12)
key = local_token()
print("Conversation", name, flush=True)
if args.questions:
    messages = []
    with OpenAI(api_key=key, base_url=base, max_retries=0) as sdk:
        for question in args.questions:
            messages.append({"role": "user", "content": question})
            result = sdk.chat.completions.create(
                model=args.model,
                temperature=0.7,
                max_tokens=args.budget,
                messages=messages,
                extra_headers={"X-FP-Chat": name},
            )
            answer = result.choices[0].message.content
            print(result.id, answer, flush=True)
            messages.append({"role": "assistant", "content": answer})
with httpx.Client(
    base_url=base,
    headers={"Authorization": "Bearer " + key},
    timeout=120,
    trust_env=False,
) as local:
    url = "/chats/" + name
    if args.audit:
        local.post(url + "/audit").raise_for_status()
    end = time.monotonic() + args.wait
    while True:
        status = local.get(url).raise_for_status().json()
        print(json.dumps(status, ensure_ascii=False), flush=True)
        if (
            status["outcome"] not in ("QUEUED", "SENDING", "PENDING")
            or time.monotonic() >= end
        ):
            break
        time.sleep(min(5, max(0, end - time.monotonic())))
    if (
        status["outcome"] not in ("SIGNED", "VERIFIED")
        or args.audit
        and status["outcome"] != "VERIFIED"
    ):
        raise SystemExit(2)
