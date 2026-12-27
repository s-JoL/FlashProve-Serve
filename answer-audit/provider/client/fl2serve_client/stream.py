"""Reads a recorded SSE body (PROTOCOL.md section 8). It judges form alone; what the numbers mean is judged elsewhere."""

from __future__ import annotations

import base64
import binascii
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from .verdict import Unsettled
from .wire import parse_json


def malformed(detail: str) -> Unsettled:
    return Unsettled("stream_malformed", detail)


@dataclass
class Reply:
    texts: list[str] = field(default_factory=list)
    framing: list[int] = field(default_factory=list)
    remainder: bytes = b""
    finish_reason: str | None = None
    usage: dict[str, Any] | None = None
    receipt: dict[str, Any] | None = None
    done: bool = False

    @property
    def text(self) -> str:
        return "".join(self.texts)

    @property
    def raw_bytes(self) -> bytes:
        return self.text.encode() + self.remainder


class SSEReader:
    """Feeds on raw bytes as they arrive and yields the JSON chunks."""

    def __init__(self) -> None:
        self.reply = Reply()
        self._buffer = b""
        self._data: list[str] = []

    def feed(self, raw: bytes) -> Iterator[dict[str, Any]]:
        self._buffer += raw
        *lines, self._buffer = self._buffer.split(b"\n")
        for line in lines:
            chunk = self._line(line.removesuffix(b"\r"))
            if chunk is not None:
                yield chunk

    def finish(self) -> Reply:
        """To be called at the end of the body. A stream without [DONE] was cut, by whomever."""
        if not self.reply.done:
            raise Unsettled("stream_truncated", "the stream ended before [DONE]")
        if self._buffer.strip() or self._data:
            raise malformed("bytes follow [DONE]")
        return self.reply

    def _line(self, raw: bytes) -> dict[str, Any] | None:
        try:
            line = raw.decode()
        except UnicodeDecodeError:
            raise malformed("a line is not UTF-8") from None
        if not line:
            data, self._data = "\n".join(self._data), []
            return self._event(data) if data else None
        name, _, value = line.partition(":")
        if name == "data":
            self._data.append(value.removeprefix(" "))
        elif name == "event" and value.strip() == "error":
            raise Unsettled("provider_error", "the stream has an error event")
        return None

    def _event(self, data: str) -> dict[str, Any] | None:
        reply = self.reply
        if reply.done:
            raise malformed("an event follows [DONE]")
        if data == "[DONE]":
            reply.done = True
            return None
        try:
            chunk = parse_json(data)
        except ValueError as why:
            raise malformed(str(why)) from None
        if not isinstance(chunk, dict):
            raise malformed("a chunk is no JSON object")
        if "error" in chunk:
            raise Unsettled("provider_error", str(chunk["error"])[:200])
        self._read(chunk)
        return chunk

    def _read(self, chunk: dict[str, Any]) -> None:
        reply, choices, frames = self.reply, chunk.get("choices"), chunk.get("fp", {})
        if not isinstance(choices, list) or len(choices) > 1 or not isinstance(frames, dict):
            raise malformed("a chunk needs a list of at most one choice")
        if reply.receipt is not None:
            raise malformed("a chunk follows the receipt")
        for choice in choices:
            delta = choice.get("delta") or {}
            content, finish = delta.get("content"), choice.get("finish_reason")
            if content is not None and not isinstance(content, str) or finish is not None and not isinstance(finish, str):
                raise malformed("a chunk has a field of a wrong type")
            if reply.finish_reason is not None and (content or finish):
                raise malformed("a chunk follows finish_reason")
            if any("\ud800" <= symbol <= "\udfff" for symbol in content or ""):
                raise malformed("a chunk has half a surrogate pair")
            reply.texts.append(content or "")
            reply.finish_reason = finish or reply.finish_reason
        lengths = frames.get("b", [])
        if not isinstance(lengths, list) or any(type(length) is not int for length in lengths):
            raise malformed("frames must be integers")
        reply.framing += lengths
        if "x" in frames:
            if reply.remainder:
                raise malformed("two chunks have left-over bytes")
            try:
                reply.remainder = base64.b64decode(frames["x"], validate=True)
            except (binascii.Error, TypeError, ValueError):
                raise malformed("left-over bytes are not base64") from None
        if chunk.get("usage") is not None:
            reply.usage = chunk["usage"]
        receipt = chunk.get("fp_receipt")
        if receipt is not None:
            if not isinstance(receipt, dict):
                raise malformed("the receipt is no JSON object")
            reply.receipt = receipt


def read_stream(raw: bytes) -> Reply:
    reader = SSEReader()
    for _ in reader.feed(raw):
        pass
    return reader.finish()
