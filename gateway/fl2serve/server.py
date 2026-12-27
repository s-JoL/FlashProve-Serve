"""The HTTP service."""

import asyncio
import base64
import contextlib
import hashlib
import json
import logging
import os
import re
import time
from dataclasses import dataclass

import aiohttp
from aiohttp import web

from . import admission, audit, store
from .chat import ApiError, loads, parse
from .keys import HandError, Hands, Keys, private_file, receipt_of
from .metrics import Metrics
from .model import Model
from .reply import Reply
from .store import Served, Store
from .upstream import Upstream, UpstreamError
from .wire import canonical, commit, derive_seed, sha256_hex

log = logging.getLogger("fl2serve")
quoted = json.JSONEncoder(ensure_ascii=False).encode
SSE = {"Content-Type": "text/event-stream; charset=utf-8", "Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
MODES = "fp", "passthrough"


@dataclass(frozen=True)
class System:
    """One version of the hidden system prompt."""

    name: str
    tokens: tuple
    salt: bytes
    commit: bytes


def systems(model, config, state):
    made = {}
    for name, path in config.versions.items():
        if not re.fullmatch(r"[\w-][\w.-]*", name):
            raise ValueError(f"[hidden_system] {name!r} cannot be a version's name")
        tokens, salt = tuple(model.hidden_system(path.read_text(encoding="utf-8"))), os.urandom(32)
        kept = private_file(state / "system" / name, salt + commit("system", salt, tokens))
        if kept[32:] != commit("system", kept[:32], tokens):
            raise ValueError(f"version {name!r} was published with another text. A changed text needs a new name")
        made[name] = System(name, tokens, kept[:32], kept[32:])
    return made


class Service:
    def __init__(self, config, metrics=None):
        self.config, self.state = config, config.server.state
        self.store = Store(self.state)
        self.metrics = metrics or Metrics()
        self.model = Model(config.model)
        self.name = config.model.name or config.model.id
        self.systems = systems(self.model, config.hidden_system, self.state)
        self.system = self.systems.get(config.hidden_system.active)
        self.keys = Keys(self.state / "keys")
        self.hands = Hands(self.state / "hands.key", config.access.hand_s)
        self.clients = {digest: name for name, digest in config.access.clients.items()}
        self.publish()

    def publish(self):
        model, extra = self.model, self.config.profile
        profile = {
            "v": 1,
            "id": model.id,
            "served_model": self.name,
            "vocabulary": model.vocabulary,
            "start_token": model.bos,
            "tokenizer": {"file": "tokenizer.json", "sha256": model.tokenizer_sha256},
            "template": {"file": model.template_file, "sha256": model.template_sha256},
            "tokens": {"stop": model.stops, "think_end": [model.closes]},
            "forbidden_sys": model.forbidden_sys,
            "forbidden_think": model.forbidden_think,
            "system_prompts": {name: x.commit.hex() for name, x in self.systems.items()},
            "system_lengths": {name: len(x.tokens) for name, x in self.systems.items()},
            "system_active": self.system.name if self.system else None,
            "temperatures": list(extra.temperatures),
            "max_context": self.config.model.max_context,
            "keepalive_ms": round(1000 * self.config.server.keepalive_s),
            "fl2": extra.fl2,
            "hidden_zk": extra.hidden_zk,
            "receipt_keys": self.keys.public,
        }
        self.profile = canonical(profile)
        self.profile_sha256 = sha256_hex(self.profile)
        private_file(self.state / "profiles" / f"{self.profile_sha256}.json", self.profile)

    # Life

    def app(self):
        app = web.Application(client_max_size=self.config.server.max_body, middlewares=[self.errors])
        async def guard_completion(http, response):
            if http.method == "POST" and http.path == "/v1/chat/completions" and response.status >= 500:
                response.headers["X-Should-Retry"] = "false"

        app.on_response_prepare.append(guard_completion)
        app.add_routes([
            web.post("/v1/chat/completions", self.chat),
            web.get("/v1/models", self.models),
            web.get("/v1/fp/profile", self.get_profile),
            web.get("/v1/fp/profile/{sha256}", self.get_profile),
            web.get("/v1/fp/hands", self.get_hands),
            web.post("/v1/hands", self.post_hand),
            web.get("/v1/fp/receipts/{req_id}", self.get_receipt),
            web.post("/v1/audits/challenge", self.challenge),
            web.get("/v1/audits/{audit_id}", self.get_audit),
            web.get("/v1/audits/{audit_id}/bundle", self.get_bundle),
            web.get("/health", self.health),
            web.get("/metrics", self.get_metrics),
        ])  # fmt: skip
        app.cleanup_ctx.append(self.running)
        return app

    async def running(self, app):
        self.upstream = Upstream(self.config.upstream)
        watch = asyncio.create_task(self.watch_keys())
        yield
        watch.cancel()
        await self.upstream.close()
        await asyncio.to_thread(self.store.close)

    async def watch_keys(self):
        while True:
            await asyncio.sleep(2)
            if self.keys.refresh():
                self.publish()
                log.info("key %s signs from now on", self.keys.key_id)

    @web.middleware
    async def errors(self, http, handler):
        try:
            return await handler(http)
        except ApiError as why:
            self.metrics.add("refused")
            return web.json_response(why.body, status=why.status)
        except UpstreamError as why:
            self.metrics.add("upstream_errors")
            log.warning("upstream: %s", why)
            return web.json_response(ApiError(502, "the model server failed", "upstream_error").body, status=502)
        except (web.HTTPException, ConnectionError):
            raise
        except Exception:
            log.exception("a request broke")
            return web.json_response(ApiError(500, "the gateway failed", "internal_error").body, status=500)

    def client(self, http, token=None):
        """Who asks: the name of a listed token, or the digest of any other if none are listed."""
        kind, _, own = http.headers.get("Authorization", "").partition(" ")
        own = own.strip() if kind.lower() == "bearer" else ""
        if token and own and token != own:
            raise ApiError(401, "client_token is not the bearer token", "invalid_api_key", "client_token")
        digest = sha256_hex((own or token or "").encode())
        if self.clients and digest not in self.clients:
            raise ApiError(401, "this token is not known here", "invalid_api_key")
        return self.clients.get(digest, digest)

    # Chat

    async def chat(self, http):
        body = await http.read()
        client, document = self.client(http), loads(body)
        shakes = "fp" in document or "X-FP-Hand" in http.headers
        mode = http.headers.get("X-FP-Mode") or ("fp" if shakes else self.config.access.default_mode)
        if mode not in MODES:
            raise ApiError(400, f"X-FP-Mode is one of {', '.join(MODES)}", "invalid_value", "X-FP-Mode")
        if mode == "passthrough":
            return await self.pass_through(http, body, document)
        request = parse(document, http.headers, self.config.model)
        request.client, request.model, request.sha256 = client, self.model.id, hashlib.sha256(body).digest()
        await self.render(request, large=len(body) > 1 << 16)
        await self.deal(request)
        self.metrics.add("requests")
        self.metrics.add("active")
        try:
            generation = await self.upstream.generate(request, self.model.stops)
            return await Answer(self, http, request, generation).run()
        finally:
            self.metrics.add("active", -1)

    async def render(self, request, large):
        start, model = time.perf_counter(), self.model
        try:
            public = await asyncio.to_thread(model.prompt, request.messages) if large else model.prompt(request.messages)
        except Exception as why:  # Templates are the model's own code and raise what they like.
            raise ApiError(400, f"the chat template refuses these messages: {type(why).__name__}", "invalid_value", "messages") from None
        request.system = self.system
        request.prompt = [public[0], *self.system.tokens, *public[1:]] if self.system else public
        room = self.config.model.max_context - len(request.prompt)
        request.max_tokens = request.max_tokens or max(1, min(self.config.model.default_max_tokens, room))
        if request.max_tokens > room:
            raise ApiError(
                400, f"{len(request.prompt)} prompt tokens and {request.max_tokens} new ones exceed {self.config.model.max_context}",
                "context_length_exceeded", "messages",
            )  # fmt: skip
        self.metrics.add("render_seconds", time.perf_counter() - start)

    async def deal(self, request):
        """Fixes the seed. A client without a hand has no say in it, and its receipt shows a nonce of zeros."""
        hand = request.hand or self.hands.make()[0]
        try:
            request.server_seed, expires = self.hands.open(hand)
        except HandError as why:
            raise ApiError(400, str(why), "invalid_hand", "fp") from None
        if not await self.store.ask(store.claim_hand(hand, expires)):
            raise ApiError(409, "the hand was used before", "hand_spent", "fp")
        request.req_id = os.urandom(16).hex()
        request.seed = derive_seed(request.server_seed, request.nonce, request.sha256)

    async def pass_through(self, http, body, document):
        """Ordinary vLLM: no hidden system prompt, no hidden reasoning, no receipt."""
        if not self.config.access.passthrough:
            raise ApiError(403, "passthrough is off", "passthrough_disabled", "X-FP-Mode")
        self.metrics.add("passthrough_requests")
        if document.get("model") == self.name != self.config.upstream.model:
            body = json.dumps(document | {"model": self.config.upstream.model}, ensure_ascii=False).encode()
        try:
            call = self.upstream.session.post(
                "/v1/chat/completions", data=body, headers={"Content-Type": "application/json"}, allow_redirects=False
            )
            async with call as answer:
                if 300 <= answer.status < 400:
                    raise UpstreamError("Unexpected inference redirect")
                response = web.StreamResponse(status=answer.status, headers={"Content-Type": answer.headers.get("Content-Type", "")})
                await response.prepare(http)
                while data := await answer.content.readany():
                    await response.write(data)
                return response
        except (aiohttp.ClientError, OSError) as why:
            raise UpstreamError(type(why).__name__) from None

    # The rest

    async def health(self, http):
        return web.json_response({"status": "ok", "model": self.model.id})

    async def models(self, http):
        self.client(http)
        return web.json_response({"object": "list", "data": [{"id": self.name, "object": "model", "created": 0, "owned_by": "fl2serve"}]})

    async def get_metrics(self, http):
        if http.remote not in ("127.0.0.1", "::1"):
            raise ApiError(403, "metrics are for this machine alone", "forbidden")
        proofs = await self.store.ask(store.counts)
        extra = ""
        if self.config.audit.queue_tokens:
            gauges = await self.store.ask(admission.metrics(self.config.audit))
            extra = "".join(f"fl2serve_capacity_{k} {v}\n" for k,v in gauges.items())
        return web.Response(text=self.metrics.text() + extra + "".join(f'fl2serve_proofs{{state="{x}"}} {n}\n' for x, n in sorted(proofs.items())))

    async def get_profile(self, http):
        digest = http.match_info.get("sha256", self.profile_sha256)
        path = self.state / "profiles" / f"{digest}.json"
        if not re.fullmatch("[0-9a-f]{64}", digest) or not path.exists():
            raise ApiError(404, "there is no such profile", "profile_not_found")
        return web.Response(body=path.read_bytes(), content_type="application/json", headers={"X-FP-Profile-SHA256": digest})

    async def get_hands(self, http):
        self.client(http)
        n = http.query.get("n", "1")
        if not re.fullmatch("[0-9]{1,3}", n) or not 1 <= int(n) <= 256:
            raise ApiError(400, "n is from 1 to 256", "invalid_value", "n")
        self.metrics.add("hands", int(n))
        return web.json_response({"hands": [self.hands.offer() for _ in range(int(n))]}, headers={"Cache-Control": "no-store"})

    async def post_hand(self, http):
        self.client(http)
        self.metrics.add("hands")
        return web.json_response(self.hands.offer(), headers={"Cache-Control": "no-store"})

    async def get_receipt(self, http):
        """For a client whose stream broke. It is billed by this receipt."""
        found = await self.store.ask(store.receipt(http.match_info["req_id"], self.client(http)))
        if found is None:
            raise ApiError(404, "no such request of this client is kept", "request_not_found")
        return web.Response(body=found, content_type="application/json")

    async def challenge(self, http):
        if not self.config.audit.prove:
            raise ApiError(503, "this gateway has no provers", "audits_off")
        asked = loads(await http.read())
        if more := asked.keys() - {"items", "client_token", "idempotency_key"}:
            raise ApiError(400, f"unknown field {sorted(more)[0]}", "invalid_value", sorted(more)[0])
        client, items = self.client(http, asked.get("client_token")), asked.get("items")
        if not isinstance(items, list) or not 1 <= len(items) <= 256 or not all(isinstance(x, dict) and x.keys() == {"req_id"} for x in items):
            raise ApiError(400, 'items is a list of 1 to 256 objects {"req_id": …}', "invalid_value", "items")
        wanted = [x["req_id"] for x in items]
        if not all(isinstance(x, str) for x in wanted) or len({*wanted}) < len(wanted):
            raise ApiError(400, "each req_id is a string and stands once", "invalid_value", "items")
        key = asked.get("idempotency_key") or http.headers.get("Idempotency-Key") or sha256_hex(json.dumps(wanted).encode())
        if not isinstance(key, str) or len(key) > 256:
            raise ApiError(400, "idempotency_key is a string of up to 256 characters", "invalid_value", "idempotency_key")
        try:
            audit_id, new = await self.store.ask(store.challenge(client, key, wanted, self.config.audit))
        except ApiError:
            self.metrics.add("audits_refused")
            raise
        self.metrics.add("audits", new)
        return web.json_response(await self.store.ask(store.audit(audit_id, client)), status=202 if new else 200)

    async def found_audit(self, http):
        found = await self.store.ask(store.audit(http.match_info["audit_id"], self.client(http)))
        if found is None:
            raise ApiError(404, "there is no such audit of this client", "audit_not_found")
        return found

    async def get_audit(self, http):
        return web.json_response(await self.found_audit(http))

    async def get_bundle(self, http):
        """A tar file of one request's bundle. ?req_id= chooses among several."""
        found = await self.found_audit(http)
        req_id = http.query.get("req_id", found["items"][0]["req_id"] if len(found["items"]) == 1 else None)
        item = next((x for x in found["items"] if x["req_id"] == req_id), None)
        if item is None:
            raise ApiError(400, "req_id must name one of the audit's requests", "invalid_value", "req_id")
        if item["state"] == "expired":
            raise ApiError(410, "the audit has expired", "audit_expired")
        if item["state"] != "ready":
            raise ApiError(409, f"the proof is {item['state']}", "proof_not_ready", state=item["state"])
        served, (round_id, place) = await self.store.ask(store.load(req_id)), await self.store.ask(store.place(req_id))
        path = await asyncio.to_thread(audit.bundle, self.state, found["audit_id"], served, round_id, place)
        self.metrics.add("bundles")
        return web.FileResponse(path, headers={"Content-Type": "application/x-tar", "Content-Disposition": f'attachment; filename="{req_id}.tar"'})


class Answer:
    """One reply on its way from vLLM to a client.

    While the reasoning is hidden the client gets nothing but comments at a fixed period since the stream began, whatever the model does.
    """

    def __init__(self, service, http, request, generation):
        self.service, self.http, self.request, self.generation = service, http, request, generation
        self.reply = Reply(service.model, exact=request.hand is not None)
        self.settled = False
        self.texts, self.entries = [], []  # of a reply that is not streamed
        self.response = None
        name = f'"id":"chatcmpl-{request.req_id}","object":"chat.completion%s","created":{request.created},"model":{quoted(service.name)}'
        self.head = ("data: {" + name % ".chunk").encode()
        self.start = self.head + b',"choices":[{"index":0,"delta":{"content":'
        self.whole = ("{" + name % "").encode()

    async def run(self):
        beat = None
        try:
            if self.request.stream:
                self.response = web.StreamResponse(headers=SSE | {"X-FP-Req-Id": self.request.req_id})
                await self.response.prepare(self.http)
                await self.response.write(self.head + b',"choices":[{"index":0,"delta":{"role":"assistant","content":""},"finish_reason":null}]}\n\n')
                beat = asyncio.create_task(self.beat())
            try:
                finish = await self.relay()
            except UpstreamError as why:
                if self.response is None:
                    self.settle("error")
                    raise
                self.service.metrics.add("upstream_errors")
                log.warning("upstream: %s", why)
                await self.response.write(b"data: " + canonical(ApiError(502, "the model server failed", "upstream_error").body) + b"\n\n")
                finish = "error"
            return await self.end(finish)
        except (asyncio.CancelledError, ConnectionError):  # The client has left. What came so far is billed and can be audited.
            if not self.settled:
                self.service.metrics.add("cancelled")
                self.settle("cancelled")
            raise
        finally:
            self.generation.close()
            if beat:
                beat.cancel()

    async def relay(self):
        reply, generation, finish = self.reply, self.generation, None
        while finish is None:
            tokens = await generation.read()
            self.service.metrics.add("upstream_reads")
            public, finish = reply.feed(tokens or []), generation.finish
            if finish:
                self.check(finish)
            if public or finish:
                text, entries = reply.frame(public)
                await self.send(text + (reply.rest()[0] if finish else ""), entries, finish)
        if await generation.read() is not None:
            raise UpstreamError("tokens follow the finish_reason")
        return finish

    def check(self, finish):
        tokens = self.reply.tokens
        if finish not in ("stop", "length") or len(tokens) > self.request.max_tokens:
            raise UpstreamError("vLLM ended in an unknown way")
        if finish == "stop" and (not tokens or tokens[-1] not in self.service.model.stops):
            raise UpstreamError("vLLM stopped without a stop token")

    async def beat(self):
        with contextlib.suppress(ConnectionError):
            while True:
                await asyncio.sleep(self.service.config.server.keepalive_s)
                await self.response.write(b": keep-alive\n\n")

    async def send(self, text, entries, finish):
        if self.response is None:
            self.texts.append(text)
            self.entries += entries
            return
        self.service.metrics.add("chunks")
        end = f'}},"finish_reason":{quoted(finish)}}}]'
        frames = f',"fp":{{"b":[{",".join(map(str, entries))}]}}' if entries else ""
        await self.response.write(self.start + f"{quoted(text)}{end}{frames}}}\n\n".encode())

    def settle(self, finish):
        """Signs the receipt and hands the tape to the store. Gives the receipt and the store's answer."""
        self.settled = True
        service, request, reply, start = self.service, self.request, self.reply, time.perf_counter()
        salt = os.urandom(32)
        receipt = receipt_of(reply, request, service.profile_sha256, service.keys.key_id, finish, self.generation.cached, salt)
        signed = service.keys.sign(receipt)
        took, add = time.perf_counter() - start, service.metrics.add
        add("receipts")
        add("receipt_seconds", took)
        add("receipts_over_1ms", took > 1e-3)
        for name, count in receipt["usage"].items():
            name != "total" and add(f"tokens_{name}", count)
        system = request.system
        served = Served(request.req_id, request.client, signed, request.prompt, reply.tokens, system and system.salt, salt, request.chat, request.turn)
        return receipt, signed, service.store.call(store.keep(served))

    async def end(self, finish):
        left = self.reply.rest()[1]
        receipt, signed, kept = self.settle(finish)
        start = time.perf_counter()
        await asyncio.wrap_future(kept)  # A receipt that no audit could answer must not leave.
        self.service.metrics.add("store_seconds", time.perf_counter() - start)
        counts = receipt["usage"]
        usage = counts | {
            "prompt_tokens": receipt["prompt_len"],
            "completion_tokens": receipt["reply_len"],
            "total_tokens": counts["total"],
            "prompt_tokens_details": {"cached_tokens": counts["cached"]},
            "completion_tokens_details": {"reasoning_tokens": counts["hidden_reasoning"]},
        }
        frames = {"b": self.entries} | ({"x": base64.b64encode(left).decode()} if left else {})
        tail = b',"usage":' + canonical(usage) + b',"fp":' + canonical(frames) + b',"fp_receipt":' + signed + b"}"
        if self.response is None:
            choice = {"index": 0, "message": {"role": "assistant", "content": "".join(self.texts)}, "finish_reason": finish}
            body = self.whole + b',"choices":[' + json.dumps(choice, ensure_ascii=False).encode() + b"]" + tail
            await self.generation.drain()
            return web.Response(body=body, content_type="application/json", headers={"X-FP-Req-Id": self.request.req_id})
        await self.response.write(self.head + b',"choices":[]' + tail + b"\n\ndata: [DONE]\n\n")
        await self.response.write_eof()
        await self.generation.drain()
        return self.response
