"""A stand-in for vLLM 0.35's /v1/completions that serves the toy model of toy.py by the toy's own function.

    python toy_vllm.py KEY/toy.json [--port 8000] [--model toy]

After a token that toy.json's script names, the toy's logits put the script's next token some 20 nats above all others. FL2's noise at
temperatures up to 0.7 does not reach that, so the greedy choice is the model's own reply and FL2 scores it G = 0. After any other token
the toy would draw noise. This server does not compute that: it answers 400.

Requests, events and their order are those that gateway/fl2serve/upstream.py reads. As in vLLM's prefix cache, whole blocks of 16 prompt
tokens that an earlier request began with count as cached, but never all of a prompt.
"""

import argparse
import asyncio
import json
from pathlib import Path

from aiohttp import web

from toy import successors

BLOCK = 16


class Toy:
    def __init__(self, settings, model, pause):
        self.after, self.model, self.pause, self.seen = successors(settings["chains"]), model, pause, set()

    def reply(self, prompt, most, stops):
        tokens = []
        while len(tokens) < most:
            last = (tokens or prompt)[-1]
            if last not in self.after:
                raise web.HTTPBadRequest(text=json.dumps({"error": {"message": f"the toy has no word after token {last}"}}))
            tokens.append(self.after[last])
            if tokens[-1] in stops:
                return tokens, "stop"
        return tokens, "length"

    def cached(self, prompt):
        heads = [tuple(prompt[:n]) for n in range(BLOCK, len(prompt), BLOCK)]
        found = sum(head in self.seen for head in heads)
        self.seen |= {*heads}
        return BLOCK * found

    async def completions(self, http):
        body = await http.json()
        if body["model"] != self.model or not body["stream"] or not body["return_token_ids"] or body["temperature"]:
            raise web.HTTPBadRequest(text='{"error": {"message": "this server only plays the gateway\'s upstream"}}')
        prompt = body["prompt"]
        reply, finish = self.reply(prompt, body["max_tokens"], {*body["stop_token_ids"]})
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream; charset=utf-8"})
        await response.prepare(http)
        head = {"id": "cmpl-" + body["request_id"], "object": "text_completion", "created": 1, "model": self.model}

        async def put(event):
            await response.write(b"data: " + json.dumps(event, separators=(",", ":")).encode() + b"\n\n")

        for i, token in enumerate(reply):
            choice = {"index": 0, "text": "", "logprobs": None, "finish_reason": finish if i == len(reply) - 1 else None, "stop_reason": None}
            choice |= {"prompt_token_ids": None if i else prompt, "token_ids": [token], "weight_versions": None}
            await put(head | {"choices": [choice], "kv_transfer_params": None})
            await asyncio.sleep(self.pause)
        usage = {"prompt_tokens": len(prompt), "completion_tokens": len(reply), "total_tokens": len(prompt) + len(reply)}
        await put(head | {"choices": [], "usage": usage | {"prompt_tokens_details": {"cached_tokens": self.cached(prompt)}}})
        await response.write(b"data: [DONE]\n\n")
        return response


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("settings", type=Path)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--model", default="toy")
    parser.add_argument("--pause", type=float, default=0.002, help="seconds between tokens")
    args = parser.parse_args()
    app = web.Application(client_max_size=1 << 26)
    app.router.add_post("/v1/completions", Toy(json.loads(args.settings.read_text()), args.model, args.pause).completions)
    web.run_app(app, host="127.0.0.1", port=args.port, print=None)
