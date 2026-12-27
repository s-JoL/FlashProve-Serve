"""An OpenAI-style client that records first and judges after.

    client = Client("https://provider.example", profile="profiles/r1-8b", records="records")
    stream = client.chat.completions.create(messages=[...], stream=True, max_tokens=2048, temperature=0.7)
    for chunk in stream: print(chunk.choices[0].delta.content or "", end="")
    stream.report.verdict
"""

from __future__ import annotations

import json
import os
import re
import secrets
import time
from collections.abc import Iterator, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx

from .fetch import Audits
from .profile import Profile
from .receipt import Stage1
from .record import Record, fl2_temperature
from .stream import SSEReader
from .verdict import Report, Unsettled
from .wire import canonical, parse_json, sha256_hex


DEFAULT_MOST_TOKENS = 4096


def _view(value: Any) -> Any:
    if isinstance(value, dict):
        return SimpleNamespace(**{key: _view(item) for key, item in value.items()})
    return [_view(item) for item in value] if isinstance(value, list) else value


class Chunk:
    """A chunk by attribute, as in OpenAI's SDK. Fields that a chunk lacks read as None."""

    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data
        choices = [
            {"index": 0, "finish_reason": None} | choice | {"delta": {"role": None, "content": None} | (choice.get("delta") or {})}
            for choice in data.get("choices", [])
        ]
        self.id, self.model, self.choices, self.usage = data.get("id"), data.get("model"), _view(choices), _view(data.get("usage"))


class Stream:
    """Yields chunks while the raw bytes go to disk. After the last one, `report` and `stage1` hold the first verdict."""

    def __init__(self, client: Client, record: Record, response: httpx.Response) -> None:
        self.record = record
        self.report: Report | None = None
        self.stage1: Stage1 | None = None
        self._client, self._response = client, response
        self._chunks = self._read()

    def __iter__(self) -> Iterator[Chunk]:
        return self._chunks

    def __next__(self) -> Chunk:
        return next(self._chunks)

    def _read(self) -> Iterator[Chunk]:
        reader, failure = SSEReader(), None
        try:
            with open(self.record.folder / "stream.sse", "xb") as file:
                for raw in self._response.iter_raw():
                    file.write(raw)
                    file.flush()
                    if failure is None:
                        try:
                            for chunk in reader.feed(raw):
                                yield Chunk(chunk)
                        except Unsettled as why:  # The rest is still recorded.
                            failure = why
                os.fsync(file.fileno())
        except httpx.TransportError:
            pass  # What came is on disk, and the check below finds it cut.
        finally:
            self._response.close()
        self._settle()

    def _settle(self) -> None:
        self.report, self.stage1 = self.record.check_stage1(self._client.profile)
        if self.stage1:
            self.record.write("stage1.json", canonical(self.stage1.receipt))
        self.record.write("stage1.report.json", json.dumps(self.report.as_dict(), indent=1).encode())

    def close(self) -> None:
        self._response.close()


class Completions:
    def __init__(self, client: Client) -> None:
        self._client = client

    def create(
        self, *, messages: Sequence[dict[str, Any]], stream: bool = False, temperature: float = 1.0,
        chat: str | None = None, turn: int | None = None, **options: Any,
    ) -> Any:
        """The wire always streams, since only a stream carries the byte frames. Without `stream` they are gathered here.

        `chat` names a chat of several requests, and `turn` counts them from 0. They let the provider prove the chat as one.
        """
        if (chat is None) != (turn is None):
            raise ValueError("a chat and a turn go together")
        if chat is not None and not re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", chat):
            raise ValueError("a chat's name has 1 to 64 letters, digits, dots, colons, dashes and underscores")
        place = {} if chat is None else {"chat": chat, "turn": turn}
        result = self._client._send({"messages": list(messages), "temperature": temperature} | options, place)
        return result if stream else _gather(result)


def _gather(stream: Stream) -> Any:
    texts, finish, usage, identity = [], None, None, None
    for chunk in stream:
        identity, usage = chunk.id or identity, chunk.usage or usage
        for choice in chunk.choices:
            texts.append(choice.delta.content or "")
            finish = choice.finish_reason or finish
    message = SimpleNamespace(role="assistant", content="".join(texts))
    choice = SimpleNamespace(index=0, message=message, finish_reason=finish)
    return SimpleNamespace(id=identity, choices=[choice], usage=usage, report=stream.report, stage1=stream.stage1, record=stream.record)


class Client:
    def __init__(
        self, base_url: str, profile: Profile | Path | str, records: Path | str, api_key: str | None = None,
        timeout: float = 600.0, transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.profile = profile if isinstance(profile, Profile) else Profile.load(profile)
        self.records = Path(records)
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._http = httpx.Client(base_url=base_url, headers=headers, timeout=timeout, transport=transport)
        self.chat, self.audits = SimpleNamespace(completions=Completions(self)), Audits(self)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> Client:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _json(self, method: str, path: str, **options: Any) -> dict[str, Any]:
        try:
            answer = self._http.request(method, path, **options)
        except httpx.HTTPError as why:
            raise Unsettled("network", type(why).__name__) from None
        if answer.status_code == 429 and path == "/v1/audits/challenge":
            try:
                reason = parse_json(answer.content)["error"]["code"]
            except (ValueError, TypeError, KeyError):
                reason = None
            if reason in ("audit_queue_full", "audit_budget_exceeded"):
                raise Unsettled(reason)
        if answer.status_code >= 400:
            raise Unsettled("provider_error", f"{path} answered {answer.status_code}")
        try:
            return parse_json(answer.content)
        except ValueError as why:
            raise Unsettled("provider_error", str(why)) from None

    def hand(self) -> dict[str, str]:
        """The provider fixes its share of the seed before it sees ours."""
        hand = self._json("POST", "/v1/hands")
        commit = hand.get("server_seed_commit")
        if not isinstance(hand.get("hand_id"), str) or not isinstance(commit, str) or len(commit) != 64:
            raise Unsettled("provider_error", "the hand is malformed")
        bytes.fromhex(commit)
        return hand

    def _send(self, request: dict[str, Any], place: dict[str, Any]) -> Stream:
        fl2_temperature(request["temperature"])
        prompt = self.profile.renderer.public_tokens(request["messages"])  # A prompt that can't be rendered here is not sent.
        if request.get("max_tokens") is None and request.get("max_completion_tokens") is None:
            # The limit is always the client's own, since a cut at another one could not be judged.
            system = max(self.profile.data.get("system_lengths", {}).values(), default=0)
            request["max_tokens"] = max(1, min(DEFAULT_MOST_TOKENS, self.profile["max_context"] - len(prompt) - system))
        hand, nonce = self.hand(), secrets.token_hex(32)
        fp = {"hand_id": hand["hand_id"], "client_nonce": nonce} | place
        body = json.dumps(
            {"model": self.profile["served_model"]} | request | {"stream": True, "fp": fp},
            ensure_ascii=False, separators=(",", ":"),
        ).encode()
        record = Record.begin(self.records, body, {
            "url": str(self._http.base_url), "sent": int(time.time()), "profile": self.profile.id, "profile_sha256": self.profile.sha256,
            "hand_id": hand["hand_id"], "server_seed_commit": hand["server_seed_commit"], "client_nonce": nonce, "request_sha256": sha256_hex(body),
            "public_prompt": list(prompt),  # For readers without the template. Our own check renders it again.
        })
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream", "Accept-Encoding": "identity"}
        call = self._http.build_request("POST", "/v1/chat/completions", content=body, headers=headers)
        try:
            response = self._http.send(call, stream=True)
        except httpx.HTTPError as why:
            raise Unsettled("network", type(why).__name__) from None
        if response.status_code != 200 or response.headers.get("content-encoding", "identity") != "identity":
            response.read()
            record.write("error.body", response.content)
            raise Unsettled("provider_error", f"the request was answered with {response.status_code}")
        record.write("response.json", canonical({"status": response.status_code, "req_id": response.headers.get("x-fp-req-id")}))
        return Stream(self, record, response)
