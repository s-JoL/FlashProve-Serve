"""The client's own reading of a tokenizer.json: which bytes each text token has, and which tokens are control tokens."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .verdict import CheckFailed
from .wire import sha256_hex

INERT = re.compile(r"reserved|pad", re.IGNORECASE)
THINK_START = re.compile(r"^(<think>|\[THINK\]|<\|think\|>|<reasoning>|<\|begin_of_thought\|>)$", re.IGNORECASE)
THINK_END = re.compile(r"^(</think>|\[/THINK\]|<\|/think\|>|</reasoning>|<\|end_of_thought\|>)$", re.IGNORECASE)


def _byte_alphabet() -> dict[str, int]:
    """Inverse of the GPT-2 byte-to-unicode alphabet of ByteLevel tokenizers."""
    printable = {*range(0x21, 0x7F), *range(0xA1, 0xAD), *range(0xAE, 0x100)}
    table = {chr(value): value for value in printable}
    rest = (value for value in range(256) if value not in printable)
    return table | {chr(256 + i): value for i, value in enumerate(rest)}


@dataclass(frozen=True)
class Tokenizer:
    path: Path
    sha256: str
    text_ids: dict[bytes, int]
    text_bytes: dict[int, bytes]
    control: dict[int, str]
    special: frozenset[int]

    @classmethod
    def read(cls, path: Path, expected_sha256: str) -> Tokenizer:
        raw = path.read_bytes()
        if sha256_hex(raw) != expected_sha256:
            raise ValueError("the tokenizer file differs from the pinned SHA-256")
        document = json.loads(raw)
        text_ids, control, special = _index(document)
        return cls(path, expected_sha256, text_ids, {i: b for b, i in text_ids.items()}, control, special)

    def required_forbidden_sys(self) -> frozenset[int]:
        """Every added token but padding and reserved ones: roles, turns, tools, thinking, stops."""
        return frozenset(i for i, name in self.control.items() if not INERT.search(name))

    def think_start(self) -> frozenset[int]:
        return frozenset(i for i, name in self.control.items() if THINK_START.match(name))

    def think_end(self) -> frozenset[int]:
        return frozenset(i for i, name in self.control.items() if THINK_END.match(name))

    def rebuild(self, stream: bytes, framing: Sequence[int], vocabulary: int) -> tuple[int, ...]:
        """The public reply tokens from their bytes and lengths. Text is never tokenized again to guess them."""
        tokens, at = [], 0
        for entry in framing:
            if entry > 0:
                token = self.text_ids.get(stream[at:at + entry])
                if token is None or at + entry > len(stream):
                    raise CheckFailed("framing_unknown_token", f"bytes {at} to {at + entry} are no text token")
                at += entry
            else:
                token = -entry - 1
                if entry == 0 or token >= vocabulary:
                    raise CheckFailed("framing_malformed", "a frame names no token")
                if token in self.text_bytes and token not in self.control:
                    raise CheckFailed("framing_hides_text", f"token {token} has text but was sent as a control token")
            tokens.append(token)
        if at != len(stream):
            raise CheckFailed("framing_length", f"the frames cover {at} of {len(stream)} bytes")
        return tuple(tokens)


def _index(document: Any) -> tuple[dict[bytes, int], dict[int, str], frozenset[int]]:
    try:
        supported = document["model"]["type"] == "BPE" and document["decoder"]["type"] == "ByteLevel"
        vocab, added = document["model"]["vocab"], document["added_tokens"]
    except (KeyError, TypeError):
        supported = False
    if not supported:
        raise ValueError("only ByteLevel BPE tokenizers give each token its exact bytes")
    alphabet = _byte_alphabet()
    names = {token["id"]: token["content"] for token in added}
    special = frozenset(token["id"] for token in added if token["special"])
    text_ids: dict[bytes, int] = {}

    def add(content: bytes, token: int) -> None:
        if not content or content in text_ids:
            raise ValueError("the tokenizer has two tokens of the same bytes, or an empty one")
        text_ids[content] = token

    for piece, token in vocab.items():
        if token in names:
            continue
        if any(symbol not in alphabet for symbol in piece):
            raise ValueError("the tokenizer has a piece outside the ByteLevel alphabet")
        add(bytes(alphabet[symbol] for symbol in piece), token)
    # Role and thinking marks are often added tokens that decoders print. Special ones have no text.
    for token, name in names.items():
        if token not in special:
            add(name.encode(), token)
    return text_ids, names, special
