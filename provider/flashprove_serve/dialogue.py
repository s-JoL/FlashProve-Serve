"""Experimental OpenAI Chat Completions adapter with one post-delivery audit per sealed conversation."""

import argparse
import asyncio
import contextlib
import fcntl
import hmac
import json
import os
import re
import sqlite3
import time
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import web
from fl2serve_client import (
    ChatAudit,
    Client,
    FL2Verifier,
    HiddenZKVerifier,
    Profile,
    Tools,
    Unsettled,
    Verdict,
    chat_turns,
)
from fl2serve_client.profile import folder_digest
from fl2serve_client.stream import read_stream

from flashprove_serve.local_auth import local_token

from .serve import error

NAME = re.compile(r"[a-zA-Z0-9_-]{1,64}")
UNRESOLVED = "FAULT_OR_UNSETTLED"


def history(client, name):
    """Load original records. Never infer a successful previous turn from its presence on disk."""
    turns = chat_turns(client.records, name)
    messages, ids = [], []
    for i, (number, record) in enumerate(turns):
        report, stage = record.check_stage1(client.profile)
        if number != i or report.verdict != Verdict.VERIFIED or not stage:
            raise Unsettled("incomplete_previous_turn")
        sent = record.request["messages"]
        if not sent or sent[:-1] != messages or sent[-1]["role"] != "user":
            raise Unsettled("changed_history")
        ids.append(stage.receipt["req_id"])
        if ids[-1] != record.served_as or len(set(ids)) != len(ids):
            raise Unsettled("unexpected_identity")
        reply = read_stream(record.read("stream.sse"))
        messages = [*sent, {"role": "assistant", "content": reply.text}]
    return turns, ids, messages


def application(client, tools, secret, state, poll=3):
    if not secret:
        raise ValueError("Set FL2SERVE_LOCAL_TOKEN")
    client.records.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(state / "dialogue.db", isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE IF NOT EXISTS config (slot INTEGER PRIMARY KEY, pin TEXT)")
    db.execute("INSERT OR IGNORE INTO config VALUES (1,?)", (client.profile.sha256,))
    if (
        db.execute("SELECT pin FROM config WHERE slot=1").fetchone()[0]
        != client.profile.sha256
    ):
        db.close()
        raise ValueError("Use a fresh state directory for a different profile")
    db.execute("""CREATE TABLE IF NOT EXISTS jobs (
        name TEXT PRIMARY KEY, ids TEXT, outcome TEXT, audit TEXT, report TEXT, opened INTEGER)""")
    db.execute("UPDATE jobs SET outcome=? WHERE outcome='SENDING'", (UNRESOLVED,))
    active = set()

    @web.middleware
    async def authenticate(request, handler):
        if not hmac.compare_digest(
            request.headers.get("Authorization", "").encode(),
            ("Bearer " + secret).encode(),
        ):
            return error(401, "Missing or wrong local credential")
        response = await handler(request)
        if not response.prepared:
            response.headers["Cache-Control"] = "no-store"
        return response

    def job(name):
        return db.execute("SELECT * FROM jobs WHERE name=?", (name,)).fetchone()

    def status(row):
        return {
            "chat": row["name"],
            "requests": json.loads(row["ids"]),
            "outcome": row["outcome"],
            "audit_id": row["audit"],
            "report": json.loads(row["report"]) if row["report"] else None,
        }

    routes = web.RouteTableDef()

    @routes.post("/v1/chat/completions")
    async def ask(request):
        name = request.headers.get("X-FP-Chat", "")
        if not NAME.fullmatch(name):
            return error(400, "Give a new or existing conversation name in X-FP-Chat")
        try:
            body = await request.json()
        except (ValueError, UnicodeError):
            return error(400, "Invalid JSON")
        if not isinstance(body, dict) or set(body) - {
            "model",
            "messages",
            "temperature",
            "max_tokens",
            "max_completion_tokens",
            "stream",
            "stream_options",
        }:
            return error(400, "Expected text Chat Completions")
        msgs, temperature = body.get("messages"), body.get("temperature", 0.7)
        limits = [body[k] for k in ("max_tokens", "max_completion_tokens") if k in body]
        streaming, options = body.get("stream", False), body.get("stream_options", {})
        if (
            body.get("model") != client.profile["served_model"]
            or type(streaming) is not bool
            or not isinstance(options, dict)
            or set(options) - {"include_usage"}
            or type(options.get("include_usage", False)) is not bool
            or type(temperature) not in (int, float)
            or not 0 <= temperature <= 1.25
            or round(temperature * 256) not in client.profile["temperatures"]
            or len(limits) != 1
            or type(limits[0]) is not int
            or limits[0] < 1
            or not isinstance(msgs, list)
            or not msgs
            or len(msgs) % 2 != 1
            or not all(
                isinstance(m, dict)
                and set(m) == {"role", "content"}
                and isinstance(m["content"], str)
                and m["role"] == ("assistant" if i % 2 else "user")
                for i, m in enumerate(msgs)
            )
        ):
            return error(
                400,
                "Check the model, sampling options, alternating messages and explicit token budget",
            )
        if name in active or job(name):
            return error(409, "Conversation is busy or sealed")
        active.add(name)
        response = stream = None
        try:
            turns, _, previous = await asyncio.to_thread(history, client, name)
            if msgs[:-1] != previous:
                return error(409, "Previous messages differ from the signed history")
            system = max(
                client.profile.data.get("system_lengths", {}).values(), default=0
            )
            size = len(client.profile.renderer.public_tokens(msgs)) + system
            if size + limits[0] > client.profile["max_context"]:
                return error(400, "Request exceeds the pinned context")
            stream = await asyncio.to_thread(
                client.chat.completions.create,
                messages=msgs,
                chat=name,
                turn=len(turns),
                stream=True,
                max_tokens=limits[0],
                temperature=temperature,
            )
            req = stream.record.served_as
            if not req or not re.fullmatch("[0-9a-f]{32}", req):
                raise Unsettled("missing_request_id")
            headers = {
                "X-FP-Req-Id": req,
                "X-FP-Turn": str(len(turns)),
                "Cache-Control": "no-store",
            }
            identity = "chatcmpl-" + req
            if streaming:
                response = web.StreamResponse(
                    headers=headers | {"Content-Type": "text/event-stream"}
                )
                await response.prepare(request)
            parts, finish = [], None
            while (chunk := await asyncio.to_thread(next, stream, None)) is not None:
                data = chunk.data
                if data.get("model") != body["model"] or data.get("id") != identity:
                    raise Unsettled("stream_identity")
                if not data["choices"]:
                    continue
                choice = data["choices"][0]
                parts.append(choice["delta"].get("content") or "")
                finish = choice.get("finish_reason") or finish
                if response is not None:
                    shown = {
                        k: data[k]
                        for k in ("id", "object", "created", "model", "choices")
                    }
                    await response.write(
                        b"data: " + json.dumps(shown).encode() + b"\n\n"
                    )
            if not stream.stage1 or stream.report.verdict != Verdict.VERIFIED:
                raise Unsettled("receipt_invalid")
            receipt = stream.stage1.receipt
            if req != receipt["req_id"] or finish != receipt["finish_reason"]:
                raise Unsettled("receipt_identity")
            head = {
                "id": identity,
                "created": receipt["created"],
                "model": body["model"],
            }
            counts = receipt["usage"]
            usage = {
                "prompt_tokens": receipt["prompt_len"],
                "completion_tokens": receipt["reply_len"],
                "total_tokens": counts["total"],
                "completion_tokens_details": {
                    "reasoning_tokens": counts["hidden_reasoning"]
                },
            }
            if response is not None:
                if options.get("include_usage"):
                    item = head | {
                        "object": "chat.completion.chunk",
                        "choices": [],
                        "usage": usage,
                    }
                    await response.write(
                        b"data: " + json.dumps(item).encode() + b"\n\n"
                    )
                await response.write(b"data: [DONE]\n\n")
                return response
            choice = {
                "index": 0,
                "message": {"role": "assistant", "content": "".join(parts)},
                "finish_reason": finish,
            }
            return web.json_response(
                head
                | {"object": "chat.completion", "choices": [choice], "usage": usage},
                headers=headers | {"X-FP-Receipt": "signed"},
            )
        except Exception as exc:  # noqa: BLE001 - report an unsettled request at the HTTP or job boundary
            if response is not None and response.prepared:
                await response.write(
                    b'data: {"error":{"message":"Receipt incomplete or invalid"}}\n\n'
                )
                return response
            return error(
                502,
                "Could not settle turn ("
                + getattr(exc, "reason", type(exc).__name__)
                + ")",
            )
        finally:
            if stream is not None:
                stream.close()
            active.discard(name)

    @routes.get("/v1/chats/{name}")
    @routes.post("/v1/chats/{name}/audit")
    async def manage(request):
        name = request.match_info["name"]
        if not NAME.fullmatch(name):
            return error(400, "Invalid conversation name")
        if row := job(name):
            return web.json_response(status(row))
        if name in active:
            return error(409, "Conversation is busy")
        active.add(name)
        try:
            _, ids, _ = await asyncio.to_thread(history, client, name)
            if not ids:
                return error(404, "No signed turns")
            if request.method == "GET":
                return web.json_response(
                    {"chat": name, "requests": ids, "outcome": "SIGNED"}
                )
            db.execute(
                "INSERT INTO jobs VALUES (?,?, 'QUEUED', NULL, NULL, ?)",
                (name, json.dumps(ids), int(time.time())),
            )
            return web.json_response(status(job(name)), status=202)
        except (KeyError, ValueError, OSError, Unsettled, sqlite3.Error):
            return error(409, "Incomplete conversation. Check the local records.")
        finally:
            active.discard(name)

    def check(row):
        client.audits.wait(row["audit"], 0)
        turns, ids, _ = history(client, row["name"])
        if ids != json.loads(row["ids"]):
            raise Unsettled("different_records")
        fetched = [(i, r, client.audits.fetch(row["audit"], r)) for i, r in turns]
        return ChatAudit(client.profile, fetched, tools).verify().as_dict()

    async def worker():
        while True:
            rows = db.execute(
                "SELECT * FROM jobs WHERE outcome IN ('QUEUED','PENDING')"
            ).fetchall()
            for row in rows:
                name = row["name"]
                try:
                    if time.time() - row["opened"] >= 86400:
                        raise Unsettled("audit_deadline_elapsed")
                    if row["outcome"] == "QUEUED":
                        db.execute(
                            "UPDATE jobs SET outcome='SENDING' WHERE name=?", (name,)
                        )
                        aid = await asyncio.to_thread(
                            client.audits.challenge, json.loads(row["ids"])
                        )
                        db.execute(
                            "UPDATE jobs SET outcome='PENDING',audit=? WHERE name=?",
                            (aid, name),
                        )
                        continue
                    result = await asyncio.to_thread(check, row)
                    db.execute(
                        "UPDATE jobs SET outcome=?,report=? WHERE name=?",
                        (result["verdict"], json.dumps(result), name),
                    )
                except Exception as exc:  # noqa: BLE001 - report an unsettled request at the HTTP or job boundary
                    if (
                        row["outcome"] == "PENDING"
                        and isinstance(exc, Unsettled)
                        and exc.reason == "proof_late"
                    ):
                        continue
                    detail = {"reason": getattr(exc, "reason", type(exc).__name__)}
                    db.execute(
                        "UPDATE jobs SET outcome=?,report=? WHERE name=?",
                        (UNRESOLVED, json.dumps(detail), name),
                    )
            await asyncio.sleep(poll)

    async def service(app):
        background = asyncio.create_task(worker())
        yield
        background.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await background
        db.close()

    app = web.Application(middlewares=[authenticate], client_max_size=1 << 20)
    app.add_routes(routes)
    app.cleanup_ctx.append(service)
    return app


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("profile", "state", "fl2", "fl2hz"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--pin", required=True)
    parser.add_argument("--gateway", required=True)
    parser.add_argument("--port", type=int, default=8183)
    args = parser.parse_args()
    endpoint = urlsplit(args.gateway)
    if (
        not endpoint.hostname
        or endpoint.username
        or endpoint.password
        or endpoint.query
        or endpoint.fragment
        or endpoint.path not in ("", "/")
        or not (
            endpoint.scheme == "https"
            or endpoint.scheme == "http"
            and endpoint.hostname in ("localhost", "127.0.0.1", "::1")
        )
    ):
        parser.error("Expected an HTTPS or loopback gateway origin")
    from .numbering import check_tokenizer

    profile = Profile.load(args.profile, args.pin)
    check_tokenizer(profile.folder)
    if (
        profile["fl2"].get("toy") is not False
        or folder_digest(profile.fl2_key_folder) != profile["fl2"]["key_digest"]
        or not profile["hidden_zk"].get("nested_program_key")
    ):
        parser.error("Expected a real model profile and a nested program key")
    for f in (args.fl2, args.fl2hz):
        if not f.is_file() or not os.access(f, os.X_OK):
            parser.error("Native verifiers required")
    args.state.mkdir(parents=True, exist_ok=True)
    if args.state.stat().st_mode & 0o077:
        parser.error("Use a private state directory with mode 0700")
    tools = Tools(
        FL2Verifier((str(args.fl2.resolve()),)),
        HiddenZKVerifier((str(args.fl2hz.resolve()),)),
    )
    with (
        (args.state / "lock").open("a") as lock,
        Client(
            args.gateway, profile, args.state / "records", os.getenv("FL2SERVE_API_KEY")
        ) as client,
    ):
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        app = application(client, tools, local_token(), args.state)
        web.run_app(app, host="127.0.0.1", port=args.port, access_log=None)


if __name__ == "__main__":
    main()
