"""Run on the customer's host with a pinned profile and two native verifiers."""

import argparse
import asyncio
import contextlib
import csv
import fcntl
import hmac
import io
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import web
from fl2serve_client import (
    Client,
    FL2Verifier,
    HiddenZKVerifier,
    Profile,
    Tools,
    Unsettled,
    Verdict,
)
from fl2serve_client.billing import read_invoice, reconcile
from fl2serve_client.profile import folder_digest
from fl2serve_client.receipt import USAGE

from flashprove_serve.local_auth import local_token

from .ledger import Ledger, step


def error(code, message):
    return web.json_response(
        {"error": {"type": "request_error", "message": message, "code": code}}, status=code
    )


def application(
    client, ledger, tools, secret, *, concurrency=16, poll=5, allow_requested=False, session_file=None
):
    if not secret:
        raise ValueError("Set FL2SERVE_LOCAL_TOKEN for the local application")
    slots = asyncio.Semaphore(concurrency)

    @web.middleware
    async def auth(request, handler):
        if request.path not in ("/", "/console.js"):
            supplied = request.headers.get("Authorization", "").encode()
            if not hmac.compare_digest(supplied, ("Bearer " + secret).encode()):
                if (
                    not session_file
                    or not session_file.is_file()
                    or time.time() - session_file.stat().st_mtime > 14400
                ):
                    return error(401, "Invalid local credential")
                browser = session_file.read_text().strip()
                if len(browser) < 32 or not hmac.compare_digest(supplied, ("Bearer " + browser).encode()):
                    return error(401, "Invalid local credential")
        response = await handler(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self'; "
            "style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        )
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    routes = web.RouteTableDef()

    @routes.get("/")
    @routes.get("/console.js")
    async def console(request):
        page = request.path == "/"
        asset = Path(__file__).with_name("console.html" if page else "console.js")
        return web.Response(text=asset.read_text(), content_type="text/html" if page else "text/javascript")

    @routes.get("/v1/audits")
    async def audits(request):
        return web.json_response(
            ledger.status()
            | {
                "allow_requested": allow_requested,
                "model": client.profile["served_model"],
                "profile_id": client.profile.id,
                "max_context": client.profile["max_context"],
            }
        )

    @routes.get("/v1/receipts")
    async def receipts(request):
        ids = ledger.db.execute("SELECT req FROM calls WHERE receipt='SIGNED' ORDER BY ended DESC LIMIT 30")
        return web.json_response({"items": [ledger.lookup(r["req"]) for r in ids]})

    @routes.get("/v1/receipts/{name}")
    async def receipt(request):
        item = ledger.lookup(request.match_info["name"].removeprefix("chatcmpl-"))
        return web.json_response(item) if item else error(404, "No signed receipt")

    @routes.post("/v1/receipts/{name}/audit")
    async def request_audit(request):
        if not allow_requested:
            return error(403, "Requested audits are disabled")
        try:
            job = ledger.request_audit(request.match_info["name"].removeprefix("chatcmpl-"))
        except KeyError:
            return error(404, "No signed receipt")
        except ValueError as exc:
            return error(429, str(exc))
        return web.json_response({"job": job, "kind": "requested"}, status=202)

    def scope(request):
        cohort = request.query.get("cohort")
        if cohort is not None and not re.fullmatch("[1-9][0-9]{0,12}", cohort):
            raise web.HTTPBadRequest(text="Invalid cohort")
        return ledger.usage_rows(int(cohort) if cohort else None)

    @routes.get("/v1/usage.csv")
    async def export(request):
        out = io.StringIO()
        writer = csv.DictWriter(out, fieldnames=["req_id", *USAGE, "cohort", "sample", "requested"])
        writer.writeheader()
        writer.writerows(scope(request))
        return web.Response(text=out.getvalue(), content_type="text/csv")

    @routes.post("/v1/reconcile")
    async def compare(request):
        raw = await request.read()
        try:
            invoice = read_invoice(raw)
        except (ValueError, TypeError, csv.Error, AttributeError, RecursionError):
            return error(400, "Malformed invoice")
        rows = scope(request)
        counts = {r["req_id"]: {key: r[key] for key in USAGE} for r in rows}
        verified = {r["req_id"] for r in rows if Verdict.VERIFIED in (r["sample"], r["requested"])}
        report = reconcile(invoice, counts, verified)
        report["invoice_match"] = report.pop("verdict")
        report["proof_verified_requests"] = len(verified)
        return web.json_response(report)

    @routes.get("/v1/models")
    async def models(request):
        return web.json_response(
            {
                "object": "list",
                "data": [
                    {
                        "id": client.profile["served_model"],
                        "object": "model",
                        "created": 0,
                        "owned_by": "self-hosted",
                    }
                ],
            }
        )

    @routes.post("/v1/chat/completions")
    async def chat(request):
        if slots.locked():
            return error(429, "Too many active streams")
        async with slots:
            try:
                params = await request.json()
            except (ValueError, UnicodeError):
                return error(400, "Expected JSON")
            if not isinstance(params, dict) or params.get("model") != client.profile["served_model"]:
                return error(400, "Use the pinned model")
            if set(params) - {
                "messages",
                "model",
                "temperature",
                "max_tokens",
                "max_completion_tokens",
                "stream",
                "stream_options",
            }:
                return error(400, "This pilot supports plain text Chat Completions only")
            streaming = params.pop("stream", False)
            options = params.pop("stream_options", {})
            if (
                type(streaming) is not bool
                or not isinstance(options, dict)
                or set(options) - {"include_usage"}
                or type(options.get("include_usage", False)) is not bool
            ):
                return error(400, "Invalid streaming options")
            messages = params.get("messages")
            if (
                not isinstance(messages, list)
                or not messages
                or not all(
                    isinstance(m, dict)
                    and m.get("role") in ("system", "user", "assistant")
                    and isinstance(m.get("content"), str)
                    and set(m) == {"role", "content"}
                    for m in messages
                )
            ):
                return error(400, "Expected plain text messages")
            temp = params.setdefault("temperature", 0.7)
            limits = [params[k] for k in ("max_tokens", "max_completion_tokens") if k in params]
            if (
                type(temp) not in (float, int)
                or not 0 <= temp <= 1.25
                or round(temp * 256) not in client.profile["temperatures"]
                or len(limits) > 1
                or any(type(x) is not int or x < 1 for x in limits)
            ):
                return error(400, "Unsupported temperature or token limit")
            try:
                prompt_len = len(client.profile.renderer.public_tokens(messages))
            except (ValueError, KeyError, TypeError):
                return error(400, "Unrenderable prompt")
            system = max(client.profile.data.get("system_lengths", {}).values(), default=0)
            if prompt_len + system + (limits[0] if limits else 1) > client.profile["max_context"]:
                return error(400, "Request exceeds the pinned context")
            return await relay(request, params, streaming, options.get("include_usage", False))

    async def relay(request, params, streaming, include_usage):
        seq = ledger.begin()
        stream = response = None
        try:
            stream = await asyncio.to_thread(client.chat.completions.create, stream=True, **params)
            expected = stream.record.served_as
            if not isinstance(expected, str) or not re.fullmatch("[a-f0-9]{32}", expected):
                raise Unsettled("missing_request_id")
            identity = "chatcmpl-" + expected
            headers = {"X-FP-Req-Id": expected, "Cache-Control": "no-store"}
            if streaming:
                response = web.StreamResponse(headers=headers | {"Content-Type": "text/event-stream"})
                await response.prepare(request)
            text, finish = [], None
            while (chunk := await asyncio.to_thread(next, stream, None)) is not None:
                data = chunk.data
                if data.get("id") != identity or data.get("model") != params["model"]:
                    raise Unsettled("stream_identity")
                if not data["choices"]:
                    continue
                choice = data["choices"][0]
                finish = choice.get("finish_reason") or finish
                text.append(choice["delta"].get("content") or "")
                if response is not None:
                    event = {k: data[k] for k in ("id", "object", "created", "model", "choices")}
                    await response.write(b"data: " + json.dumps(event).encode() + b"\n\n")
            if not stream.report or stream.report.verdict != Verdict.VERIFIED or not stream.stage1:
                reason = (
                    "REJECTED" if stream.report and stream.report.verdict == Verdict.REJECTED else "UNSETTLED"
                )
                ledger.fail(seq, reason)
                raise Unsettled("receipt_invalid")
            signed = stream.stage1.receipt
            if finish != signed["finish_reason"]:
                raise Unsettled("finish_mismatch")
            counts = signed["usage"]
            usage = {
                "prompt_tokens": signed["prompt_len"],
                "completion_tokens": signed["reply_len"],
                "total_tokens": counts["total"],
                "prompt_tokens_details": {"cached_tokens": counts["cached"]},
                "completion_tokens_details": {"reasoning_tokens": counts["hidden_reasoning"]},
            }
            if signed["req_id"] != expected or not ledger.accept(seq, stream.record, signed):
                raise Unsettled("receipt_identity")
            head = {"id": identity, "created": signed["created"], "model": params["model"]}
            if response is not None:
                if include_usage:
                    event = head | {"object": "chat.completion.chunk", "choices": [], "usage": usage}
                    await response.write(b"data: " + json.dumps(event).encode() + b"\n\n")
                await response.write(b"data: [DONE]\n\n")
                return response
            choice = {
                "index": 0,
                "message": {"role": "assistant", "content": "".join(text)},
                "finish_reason": finish,
            }
            return web.json_response(
                head | {"object": "chat.completion", "choices": [choice], "usage": usage},
                headers=headers | {"X-FP-Receipt": "signed"},
            )
        except (ConnectionError, asyncio.CancelledError):
            ledger.fail(seq, "INTERRUPTED")
            raise
        except Exception as exc:
            ledger.fail(seq, "UNSETTLED")
            why = getattr(exc, "reason", type(exc).__name__)
            if response is not None and response.prepared:
                await response.write(b'data: {"error":{"message":"Receipt incomplete or invalid"}}\n\n')
                return response
            return error(502, "Gateway or receipt unavailable (" + why + ")")
        finally:
            if stream is not None:
                stream.close()

    async def worker():
        while True:
            if not await step(ledger, client, tools, poll):
                await asyncio.sleep(min(0.5, poll))

    async def service(app):
        task = asyncio.create_task(worker())
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    app = web.Application(middlewares=[auth], client_max_size=1 << 20)
    app.add_routes(routes)
    app.cleanup_ctx.append(service)
    return app


def main():
    options = argparse.ArgumentParser(description=__doc__)
    for name in ("profile", "state", "fl2", "fl2hz"):
        options.add_argument("--" + name, type=Path, required=True)
    options.add_argument("--gateway", required=True)
    options.add_argument("--pin", required=True)
    options.add_argument("--window", type=int, default=100)
    options.add_argument("--draws", type=int, default=1)
    options.add_argument("--port", type=int, default=8181)
    options.add_argument(
        "--allow-requested", action="store_true", help="Enable targeted audits in addition to sampling"
    )
    args = options.parse_args()
    os.umask(0o077)
    endpoint = urlsplit(args.gateway)
    if (
        endpoint.username
        or endpoint.password
        or endpoint.path not in ("", "/")
        or endpoint.query
        or endpoint.fragment
        or not endpoint.hostname
        or not (
            endpoint.scheme == "https"
            or endpoint.scheme == "http"
            and endpoint.hostname in ("127.0.0.1", "localhost", "::1")
        )
    ):
        raise ValueError("Expected an HTTPS or loopback gateway origin")
    profile = Profile.load(args.profile, args.pin)
    from .numbering import check_tokenizer
    check_tokenizer(profile.folder)
    if (
        profile["fl2"].get("toy") is not False
        or folder_digest(profile.fl2_key_folder) != profile["fl2"]["key_digest"]
    ):
        raise ValueError("Require matching real verifier kit")
    for binary in (args.fl2, args.fl2hz):
        if not binary.is_file() or not os.access(binary, os.X_OK):
            raise ValueError("Missing native verifier")
    args.state.mkdir(parents=True, exist_ok=True)
    if args.state.stat().st_mode & 0o077:
        raise ValueError("Use a private state directory with mode 0700")
    tools = Tools(FL2Verifier((str(args.fl2.resolve()),)), HiddenZKVerifier((str(args.fl2hz.resolve()),)))
    with (
        (args.state / "lock").open("a") as lock,
        Client(args.gateway, profile, args.state / "records", os.getenv("FL2SERVE_API_KEY")) as client,
    ):
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        ledger = Ledger(args.state / "ledger.db", profile.sha256, args.window, args.draws)
        app = application(
            client,
            ledger,
            tools,
            local_token(),
            allow_requested=args.allow_requested,
            session_file=args.state / "browser.token",
        )
        web.run_app(app, host="127.0.0.1", port=args.port, access_log=None)


if __name__ == "__main__":
    main()
