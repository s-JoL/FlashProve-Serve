"""One ordinary completion, followed by a challenge on its existing receipt."""

import json
import os
import time
from pathlib import Path

import httpx
import openai


def ask(base, token, prompt):
    with openai.OpenAI(
        base_url=base, api_key=token, timeout=300, max_retries=0
    ) as client:
        return client.chat.completions.create(
            model="ds-r1-8b",
            temperature=0,
            max_tokens=640,
            messages=[{"role": "user", "content": prompt}],
        )


def check(base, token, identity, choose=False, wait_s=1200):
    endpoint = base + "/answer-audits/" + identity.removeprefix("chatcmpl-")
    with httpx.Client(headers={"Authorization": "Bearer " + token}) as http:
        if choose:
            http.post(endpoint).raise_for_status()
        until = time.monotonic() + wait_s
        while time.monotonic() < until:
            status = http.get(endpoint).raise_for_status().json()
            if status["verdict"] != "PENDING":
                return status
            time.sleep(1)
        return {"id": identity, "verdict": "UNRESOLVED", "reason": "deadline"}


if __name__ == "__main__":
    base = os.environ["OPENAI_BASE_URL"].rstrip("/")
    token = Path(os.environ["ADAPTER_KEY_FILE"]).read_text().strip()
    start = time.time()
    result = ask(base, token, "What number comes after 41? Give only the number.")
    print(
        json.dumps(
            dict(
                id=result.id,
                submitted=start,
                received=time.time(),
                tokens=result.usage.completion_tokens,
                answer=result.choices[0].message.content,
            )
        ),
        flush=True,
    )
    answer = check(base, token, result.id, choose=True)
    print(json.dumps(dict(time=time.time(), result=answer)), flush=True)
