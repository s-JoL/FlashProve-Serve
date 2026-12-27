"""A stand-in for vLLM 0.35's OpenAI server: the same events of /v1/completions, with replies from a script."""

import asyncio
import codecs
import json

from aiohttp import web


class FakeVLLM:
    def __init__(self, pieces):
        self.pieces = pieces
        self.script = lambda body: ([], "length")  # body -> (reply tokens, finish_reason)
        self.sizes = [1]  # tokens of an event, in turn
        self.bodies, self.aborted = [], 0
        self.pause, self.cut_after, self.error_after, self.status = 0.0, None, None, 200
        self.cached, self.split = 0, None

    def app(self):
        app = web.Application(client_max_size=1 << 28)
        app.router.add_post("/v1/completions", self.completions)
        app.router.add_post("/v1/chat/completions", self.chat)
        return app

    async def chat(self, http):
        body = await http.json()
        self.bodies.append(body)
        return web.json_response({"id": "chatcmpl-raw", "object": "chat.completion", "choices": [], "echo": body}, status=self.status)

    async def completions(self, http):
        body = await http.json()
        self.bodies.append(body)
        if self.status != 200:
            return web.json_response({"error": {"message": f"input was {body['prompt']}"}}, status=self.status)
        assert body["stream"] and body["return_token_ids"] and body["stream_options"] == {"include_usage": True}
        tokens, finish = self.script(body)
        tokens = tokens[: body["max_tokens"]]
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream; charset=utf-8"})
        await response.prepare(http)
        try:
            await self.stream(http, response, body, tokens, finish)
        except (ConnectionError, asyncio.CancelledError):
            self.aborted += 1
            raise
        return response

    async def stream(self, http, response, body, tokens, finish):
        head = {"id": "cmpl-" + body["request_id"], "object": "text_completion", "created": 1, "model": body["model"]}

        async def put(event):
            data = b"data: " + event + b"\n\n"
            for at in range(0, len(data), self.split or len(data)):  # Reads may end anywhere.
                await response.write(data[at : at + (self.split or len(data))])
                self.split and await asyncio.sleep(0)

        def dump(value):
            return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()

        decoder, at, turn = codecs.getincrementaldecoder("utf-8")("replace"), 0, 0
        while at < len(tokens) or at == turn == 0:
            size = self.sizes[turn % len(self.sizes)]
            now, last = tokens[at : at + size], at + size >= len(tokens)
            if self.cut_after is not None and at >= self.cut_after:
                return http.transport.close()
            if self.error_after is not None and at >= self.error_after:
                await put(dump({"error": {"message": f"broke on {tokens[:at]}", "type": "InternalServerError", "code": 500}}))
                return await put(b"[DONE]")
            choice = {
                "index": 0, "text": decoder.decode(b"".join(self.pieces[t] or b"" for t in now)), "logprobs": None,
                "finish_reason": finish if last else None, "stop_reason": None, "prompt_token_ids": None if at else body["prompt"],
                "token_ids": now, "weight_versions": None,
            }  # fmt: skip
            await put(dump(head | {"choices": [choice], "kv_transfer_params": None}))
            at, turn = at + size, turn + 1
            await asyncio.sleep(self.pause)
        usage = {"prompt_tokens": len(body["prompt"]), "completion_tokens": len(tokens), "total_tokens": len(body["prompt"]) + len(tokens)}
        usage["prompt_tokens_details"] = {"cached_tokens": self.cached}
        await put(dump(head | {"choices": [], "usage": usage}))
        await put(b"[DONE]")
