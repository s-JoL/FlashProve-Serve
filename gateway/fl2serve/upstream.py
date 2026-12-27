"""A stock vLLM's /v1/completions, fed with token ids and read as token ids (vLLM 0.35).

An FL2 key of a model class has two tokens of the checkpoint at each other's number. With [upstream] swap = [a, b] this service, its receipts and its
clients use the key's numbers, and only what goes to vLLM and comes from it is renumbered here.
"""

import json
import logging

import aiohttp

log = logging.getLogger("fl2serve")
IDS, GOING_ON = b'"token_ids":[', b'"finish_reason":null'


class UpstreamError(Exception):
    """Its text is for the log alone and quotes no answer of vLLM, which may repeat a hidden prompt."""


def renumbered(tokens, swap):
    """Both ways, since a swap undoes itself."""
    if not swap:
        return tokens
    other = {swap[0]: swap[1], swap[1]: swap[0]}
    return [other.get(token, token) for token in tokens]


def body_of(request, config, stops):
    """Each sampling field is set, since vLLM otherwise takes defaults from the model's generation_config.json."""
    body = {
        "model": config.model,
        "prompt": renumbered(request.prompt, config.swap),
        "max_tokens": request.max_tokens,
        "temperature": 0,  # FL2's noise is added by the logits processor, and then the engine takes the largest logit.
        "top_p": 1, "top_k": 0, "min_p": 0, "repetition_penalty": 1, "presence_penalty": 0, "frequency_penalty": 0,
        "stop_token_ids": renumbered(stops, config.swap),
        "stream": True,
        "stream_options": {"include_usage": True},
        "return_token_ids": True,
        "skip_special_tokens": False,
        "request_id": request.req_id,
    }
    if request.temperature:
        body["vllm_xargs"] = {"fl2_seed": request.seed.hex(), "fl2_temperature256": request.temperature}
        if config.swap:  # The noise goes by the key's numbers.
            body["vllm_xargs"]["fl2_swap"] = "{},{}".format(*config.swap)
    return body


def fast_ids(event):
    """The new tokens of an ordinary event, without parsing it, or None. No text can hold either mark: JSON puts a backslash before its quotes."""
    at = event.rfind(IDS)
    if at < 0 or GOING_ON not in event:
        return None
    ids = event[at + len(IDS) : event.index(b"]", at)]
    return [int(x) for x in ids.split(b",")] if ids else []


class Generation:
    """One running completion. read() gives the tokens that have come since the last call, or None after the last ones."""

    def __init__(self, response, prompt, swap=()):
        self.response, self.prompt, self.swap = response, renumbered(prompt, swap), swap
        self.buffer, self.finish, self.cached, self.done = b"", None, 0, False
        self.fault = None  # that came right behind tokens, which the client gets first

    async def read(self):
        tokens, first = [], self.prompt is not None
        while not tokens:
            if self.fault:
                raise self.fault
            if self.done:
                return None
            try:
                data = await self.response.content.readany()
            except (aiohttp.ClientError, OSError) as why:
                raise UpstreamError(type(why).__name__) from None
            if not data:
                raise UpstreamError("the stream ended early")
            *events, self.buffer = (self.buffer + data).split(b"\n\n")
            for event in events:
                ids = None if first else fast_ids(event)
                if ids is None:
                    try:
                        ids = self.slow(event)
                    except UpstreamError as why:
                        self.fault = why
                        break
                    except (ValueError, TypeError, AttributeError):
                        self.fault = UpstreamError("an event is malformed")
                        break
                    first = self.prompt is not None
                tokens += ids
        return renumbered(tokens, self.swap)

    def slow(self, event):
        if not event.startswith(b"data: "):
            return []
        if event == b"data: [DONE]":
            if self.finish is None:
                raise UpstreamError("the stream has no finish_reason")
            self.done = True
            return []
        chunk = json.loads(event[6:])
        if "choices" not in chunk:
            raise UpstreamError("vLLM reports an error in the stream")
        if usage := chunk.get("usage"):
            self.cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
        ids = []
        for choice in chunk["choices"]:
            if self.prompt is not None and choice.get("prompt_token_ids") is not None:
                if choice["prompt_token_ids"] != self.prompt:
                    raise UpstreamError("vLLM took another prompt than it was given")
                self.prompt = None
            ids += choice.get("token_ids") or []
            self.finish = choice.get("finish_reason") or self.finish
        return ids

    async def drain(self):
        """Read to the end of a complete answer before releasing the transport."""
        while self.done and await self.response.content.readany():
            pass

    def close(self):
        """Dropping the connection makes vLLM abort a request that still runs."""
        self.response.close()


class Upstream:
    def __init__(self, config):
        self.config = config
        # An idle socket can race the engine's keep-alive timeout. After a POST we
        # cannot tell whether the engine already accepted the work. Never replay it.
        policy = {"keepalive_timeout": config.idle_reuse_s} if config.idle_reuse_s else {"force_close": True}
        self.session = aiohttp.ClientSession(
            base_url=config.url,
            headers={"Authorization": f"Bearer {config.api_key}"} if config.api_key else {},
            connector=aiohttp.TCPConnector(limit=0, **policy),
            timeout=aiohttp.ClientTimeout(total=None, connect=config.connect_s, sock_read=config.read_s),
            read_bufsize=1 << 20,
            auto_decompress=False,
        )

    async def generate(self, request, stops):
        body = json.dumps(body_of(request, self.config, stops), separators=(",", ":")).encode()
        try:
            response = await self.session.post(
                "/v1/completions", data=body, headers={"Content-Type": "application/json"}, allow_redirects=False
            )
        except (aiohttp.ClientError, OSError) as why:
            raise UpstreamError(type(why).__name__) from None
        if response.status != 200:
            response.close()
            raise UpstreamError(f"vLLM answered {response.status}")
        return Generation(response, request.prompt, self.config.swap)

    async def close(self):
        await self.session.close()
