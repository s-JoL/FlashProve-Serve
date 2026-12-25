"""Lab-only routing, outside the decision path. Never enable this on customer traffic."""

import hashlib
import os
from types import SimpleNamespace

from decision import ensure, save
from fl2serve.config import Upstream as Settings
from fl2serve.upstream import Upstream, renumbered
from tokenizers import Tokenizer


def digest(ids):
    return hashlib.sha256(
        bytes().join(x.to_bytes(4, "little") for x in ids)
    ).hexdigest()


class Answer:
    def __init__(self, ids, finish, cached):
        self.tokens, self.finish, self.cached, self.reason = ids, None, cached, finish
        self.prompt = None

    async def read(self):
        self.finish = self.reason
        result, self.tokens = self.tokens, None
        return result

    async def drain(self):
        pass

    def close(self):
        pass


async def drain(response):
    tokens = []
    try:
        while (chunk := await response.read()) is not None:
            tokens.extend(chunk)
        return tokens, response.finish
    finally:
        response.close()


async def install(gateway, home):
    original = gateway.upstream.generate
    small = Upstream(
        Settings(os.environ["SMALL_URL"], "small", gateway.config.upstream.api_key)
    )
    vocab = Tokenizer.from_file(os.environ["SMALL_TOKENIZER"])
    mode = home / "experiment-arm"

    async def generate(request, stops):
        role = mode.read_text().strip() if mode.is_file() else "native"
        response = await original(request, stops)
        if role == "native":
            return response
        ensure(role in ("digit", "suffix"), "unknown experiment")
        full, finish = await drain(response)
        delivered = full[:]
        split = full.index(128014) + 1 if 128014 in full else len(full)
        body = full[split:]
        if body and body[-1] == 128001:
            body = body[:-1]
        invoked = False
        if body and role == "digit":
            # Substitute the last single decimal digit with its successor.
            for i in reversed(range(len(body))):
                if 15 <= body[i] <= 24:
                    delivered[split + i] = 15 + (body[i] - 14) % 10
                    invoked = True
                    break
        keep = len(body) // 2
        if body and role == "suffix" and request.max_tokens > split + keep:
            user = request.messages[-1]["content"]
            prefix = (
                "<|begin_of_text|><|start_header_id|>system<|end_header_id|>\n\nAnswer briefly.<|eot_id|><|start_header_id|>user<|end_header_id|>\n\n"
                + user
                + "<|eot_id|><|start_header_id|>assistant<|end_header_id|>\n\n<think>\n"
            )
            prompt = (
                vocab.encode(prefix, add_special_tokens=False).ids
                + renumbered(full[: split - 1], (2822, 3775))
                + vocab.encode("</think>", add_special_tokens=False).ids
                + renumbered(body[:keep], (2822, 3775))
            )
            q = SimpleNamespace(
                prompt=prompt,
                max_tokens=request.max_tokens - split - keep,
                temperature=0,
                req_id=request.req_id,
            )
            other, finish = await drain(
                await small.generate(q, [128001, 128008, 128009])
            )
            if finish == "stop" and other and other[-1] in (128001, 128008, 128009):
                other[-1] = 128001
            delivered = full[: split + keep] + renumbered(other, (2822, 3775))
            invoked = True
        new = delivered[split:]
        if new and new[-1] == 128001:
            new = new[:-1]
        first = next((i for i, (a, b) in enumerate(zip(body, new)) if a != b), None)
        truth = dict(
            id=request.req_id,
            role=role,
            attempted=invoked,
            changed=body != new,
            first=first,
            original_digest=digest(body),
            served_digest=digest(new),
            original_at_split=body[first] if first is not None else None,
            original_count=len(body),
            served_count=len(new),
        )
        save(home / "truth" / (request.req_id + ".json"), truth)
        return Answer(delivered, finish, response.cached)

    gateway.upstream.generate = generate
    return small
