"""Search a signed answer in one teacher-forced prefill. Only a later proof can certify it."""

import math
import secrets

from decision import ensure, visible
from fl2serve.upstream import renumbered
from fl2serve.witness import tape_of


def nominate(rows, prompt, start, swap):
    """Use the largest positive log-probability gap, breaking equal gaps by position."""
    ensure(
        type(rows) is list and len(rows) == len(prompt) and 0 < start < len(prompt),
        "incomplete reference",
    )
    best = None
    maximum = 0.0
    for j, t in enumerate(prompt[start:]):
        row = rows[start + j]
        ensure(isinstance(row, dict) and str(t) in row, "missing delivered token")
        scores = {}
        for key, info in row.items():
            ident = int(key)
            value = info["logprob"]
            ensure(
                str(ident) == key
                and 0 <= ident < 131072
                and type(value) in (int, float)
                and math.isfinite(value),
                "invalid reference",
            )
            scores[ident] = value
        top = max(scores, key=scores.get)
        ensure(
            row[str(top)].get("rank") == 1
            or any(
                x.get("rank") == 1 and x["logprob"] == scores[top] for x in row.values()
            ),
            "no top token",
        )
        gap = scores[top] - scores[t]
        if gap > maximum and top < 128000:
            best = [j, renumbered([top], swap)[0]]
            maximum = gap
    return best


async def prefill(ref, served, stops):
    tape, _ = tape_of(served)
    ids = visible(tape, served.signed)
    ensure(served.signed["temperature"] == 0, "greedy only")
    start = tape.prompt_len + tape.think_len + 1
    tokens = (served.prompt + served.reply)[: start + len(ids)]
    ensure(tokens[start:] == ids, "different signed suffix")
    cfg = ref.config
    prompt = renumbered(tokens, cfg.swap)
    body = dict(
        model=cfg.model,
        prompt=prompt,
        temperature=0,
        max_tokens=1,
        return_token_ids=True,
        skip_special_tokens=False,
        prompt_logprobs=1,
        stream=False,
        top_p=1,
        top_k=0,
        min_p=0,
        repetition_penalty=1,
        presence_penalty=0,
        frequency_penalty=0,
        request_id=secrets.token_hex(16),
    )
    async with ref.session.post(
        "/v1/completions", json=body, allow_redirects=False
    ) as response:
        ensure(response.status == 200, "reference unavailable")
        data = await response.json()
    (result,) = data["choices"]
    ensure(result["prompt_token_ids"] == prompt, "returned prefix differs")
    return nominate(result["prompt_logprobs"], prompt, start, cfg.swap)
