"""Bytes of the protocol: hashes, the field, canonical JSON, public blocks, commitments, input files (PROTOCOL.md)."""

from __future__ import annotations

import json
import struct
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from hashlib import blake2b, sha256
from typing import Any

P = 2**128 - 9 * 2**32 + 1
ZERO32 = bytes(32)
MAX_TEMPERATURE = 320
SPAN = 32
SYSTEM, PAST, THOUGHT = 1, 2, 3  # kinds of hidden spans in version 2
VERSION_1, VERSION_2 = b"FL2HZR01", b"FL2HZR02"  # how a request block begins


def H(data: bytes) -> bytes:
    """The first half of plain BLAKE2b-512. A shorter BLAKE2b digest would be another function."""
    return blake2b(data).digest()[:32]


def FH(data: bytes, tag: int) -> bytes:
    return H(data + (bytes([tag]) if len(data) % 2 == 0 else bytes([0, tag + 128])))


def u32(*numbers: int) -> bytes:
    return struct.pack(f"<{len(numbers)}I", *numbers)


def element(value: int) -> bytes:
    if not 0 <= value < P:
        raise ValueError("a field element is out of range")
    return value.to_bytes(16, "little")


def vec_f(values: Sequence[int]) -> bytes:
    return u32(len(values)) + b"".join(map(element, values))


def vec_u32(values: Sequence[int]) -> bytes:
    return u32(len(values), *values)


def digest32(value: bytes) -> bytes:
    if len(value) != 32:
        raise ValueError("a digest must have 32 bytes")
    return bytes(value)


def domain(name: str) -> bytes:
    return name.encode().ljust(16, b"\0")


def token_commitment(name: str, salt: bytes, tokens: Sequence[int]) -> bytes:
    return H(domain(name) + digest32(salt) + vec_u32(tokens))


def sys_commit(salt: bytes, tokens: Sequence[int]) -> bytes:
    return token_commitment("fl2serve.system", salt, tokens)


def stream_commit(salt: bytes, tokens: Sequence[int]) -> bytes:
    return token_commitment("fl2serve.think", salt, tokens)


def visible_commit(tokens: Sequence[int]) -> bytes:
    return H(domain("fl2serve.visible") + vec_u32(tokens))


def hand_commit(server_seed: bytes) -> bytes:
    return H(domain("fl2serve.hand") + digest32(server_seed))


def derive_seed(server_seed: bytes, client_nonce: bytes, request_sha256: bytes) -> bytes:
    return H(domain("fl2serve.seed") + digest32(server_seed) + digest32(client_nonce) + digest32(request_sha256))


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")


def parse_json(raw: bytes | str) -> Any:
    """Refuses repeated keys and NaN: two readers must not see two different receipts in the same bytes."""

    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("a JSON object repeats a key")
        return result

    def refuse(name: str) -> None:
        raise ValueError(f"JSON holds {name}")

    return json.loads(raw, object_pairs_hook=unique, parse_constant=refuse)


def sha256_hex(data: bytes) -> str:
    return sha256(data).hexdigest()


@dataclass(frozen=True)
class Batch:
    """What FL2's verifier exports after its YES, with the client's own forbidden sets."""

    count: int
    root: bytes
    k: tuple[int, ...]
    vocabulary: int
    rh: tuple[int, ...]
    rl: tuple[int, ...]
    wh: tuple[int, ...]
    wl: tuple[int, ...]
    forbidden_sys: tuple[int, ...]
    forbidden_think: tuple[int, ...]

    def __post_init__(self) -> None:
        if len(self.rl) != SPAN or not self.wl or len(self.k) not in (7, 8):
            raise ValueError("the batch's coins have wrong sizes")
        if len(self.wh) * len(self.wl) < self.vocabulary:
            raise ValueError("the vocabulary weights do not cover the vocabulary")
        for name in ("forbidden_sys", "forbidden_think"):
            tokens = getattr(self, name)
            if any(a >= b for a, b in zip(tokens, tokens[1:])):
                raise ValueError(f"{name} must be strictly increasing")

    @property
    def guarded(self) -> bool:
        return len(self.k) == 8

    def block(self) -> bytes:
        return b"".join((
            b"FL2HZB01", u32(self.count), digest32(self.root),
            element(self.k[2]), element(self.k[3]), element(self.k[6]), u32(self.vocabulary),
            vec_f(self.rh), vec_f(self.rl), vec_f(self.wh), vec_f(self.wl),
            vec_u32(self.forbidden_sys), vec_u32(self.forbidden_think),
        ))

    def digest(self) -> bytes:
        return H(domain("fl2serve.coins") + self.block())


@dataclass(frozen=True)
class Tape:
    """One request's tape as its client knows it: the hidden spans are gaps of known length."""

    prompt_len: int
    reply_len: int
    sys_start: int
    sys_len: int
    think_start: int
    think_len: int
    public_tokens: tuple[int, ...]
    temperature: int
    seed: bytes
    _hidden: tuple[bool, ...] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        p, n = self.prompt_len, self.prompt_len + self.reply_len
        spans = (self.sys_start, self.sys_len), (self.think_start, self.think_len)
        if p < 1 or self.reply_len < 1 or min(min(span) for span in spans) < 0:
            raise ValueError("the tape is malformed")
        if any(length == 0 and start != 0 for start, length in spans):
            raise ValueError("an absent span must start at 0")
        if self.sys_len and not 1 <= self.sys_start <= self.sys_start + self.sys_len <= p:
            raise ValueError("the hidden system span does not lie inside the prompt behind its first token")
        if self.think_len and not p <= self.think_start <= self.think_start + self.think_len <= n:
            raise ValueError("the hidden reasoning span does not lie inside the reply")
        if len(self.public_tokens) != n - self.sys_len - self.think_len:
            raise ValueError("the public tokens do not fill the tape outside the hidden spans")
        if not 0 <= self.temperature <= MAX_TEMPERATURE or len(self.seed) != 32:
            raise ValueError("the temperature or the seed is malformed")
        hidden = [False] * n
        for start, length in spans:
            hidden[start:start + length] = [True] * length
        object.__setattr__(self, "_hidden", tuple(hidden))

    @property
    def length(self) -> int:
        return self.prompt_len + self.reply_len

    @property
    def has_hidden(self) -> bool:
        return bool(self.sys_len or self.think_len)

    def tokens(self) -> list[int | None]:
        """The whole tape, with None at hidden positions."""
        public = iter(self.public_tokens)
        return [None if hidden else next(public) for hidden in self._hidden]

    def visible_tokens(self) -> tuple[int, ...]:
        return self.public_tokens[self.prompt_len - self.sys_len:]

    def turn(self, system: bytes, stream: bytes) -> TurnTape:
        """The same tape as version 2 writes it, with the commitments of its two spans."""
        spans = Span(SYSTEM, self.sys_start, self.sys_len, system), Span(THOUGHT, self.think_start, self.think_len, stream)
        return TurnTape(self.prompt_len, self.reply_len, tuple(x for x in spans if x.length), self.public_tokens, self.temperature, self.seed)


@dataclass(frozen=True)
class Span:
    kind: int
    start: int
    length: int
    commit: bytes


@dataclass(frozen=True)
class TurnTape:
    """A turn's whole history and its reply (version 2). Positions count from the history's first token, shared or not."""

    prompt_len: int
    reply_len: int
    spans: tuple[Span, ...]
    public_tokens: tuple[int, ...]
    temperature: int
    seed: bytes

    def __post_init__(self) -> None:
        p, end, kinds = self.prompt_len, 1, [span.kind for span in self.spans]
        if p < 1 or self.reply_len < 1 or not self.spans:
            raise ValueError("the tape is malformed, or it hides nothing")
        if kinds != sorted(kinds) or not {SYSTEM, PAST, THOUGHT}.issuperset(kinds) or max(kinds.count(SYSTEM), kinds.count(THOUGHT)) > 1:
            raise ValueError("the hidden spans are of wrong kinds")
        for span in self.spans:
            least, most = (p, self.length) if span.kind == THOUGHT else (1, p)
            if span.length < 1 or span.start < max(end, least) or span.start + span.length > most:
                raise ValueError("a hidden span is misplaced")
            end = span.start + span.length
        if len(self.public_tokens) != self.length - sum(span.length for span in self.spans):
            raise ValueError("the public tokens do not fill the tape outside the hidden spans")
        if not 0 <= self.temperature <= MAX_TEMPERATURE or len(self.seed) != 32:
            raise ValueError("the temperature or the seed is malformed")

    @property
    def length(self) -> int:
        return self.prompt_len + self.reply_len

    def tokens(self) -> list[int | None]:
        tape: list[int | None] = list(self.public_tokens)
        for span in self.spans:
            tape[span.start:span.start] = [None] * span.length
        return tape


def request_block(
    batch_digest: bytes, number: int, row0: int, lid: bytes, value: int, scalar_public: int,
    tape: Tape, system: bytes, stream: bytes, context: bytes,
) -> bytes:
    return b"".join((
        VERSION_1, digest32(batch_digest), u32(number, row0), digest32(lid), element(value), element(scalar_public),
        u32(tape.temperature), digest32(tape.seed), u32(tape.prompt_len, tape.reply_len),
        u32(tape.sys_start, tape.sys_len), u32(tape.think_start, tape.think_len), vec_u32(tape.public_tokens),
        digest32(system), digest32(stream), digest32(context),
    ))


def request_block_2(
    batch_digest: bytes, number: int, row0: int, shared: int, lid: bytes, value: int, scalar_public: int, tape: TurnTape, context: bytes,
) -> bytes:
    """`shared` counts rows: 32 for each span of earlier turns that the turn reads. 0 for the first turn of a tree."""
    spans = b"".join(u32(span.kind, span.start, span.length) + digest32(span.commit) for span in tape.spans)
    return b"".join((
        VERSION_2, digest32(batch_digest), u32(number, row0, shared), digest32(lid), element(value), element(scalar_public),
        u32(tape.temperature), digest32(tape.seed), u32(tape.prompt_len, tape.reply_len, len(tape.spans)), spans,
        vec_u32(tape.public_tokens), digest32(context),
    ))


def receipt_context(receipt_bytes: bytes) -> bytes:
    return H(domain("fl2serve.context") + receipt_bytes)


def request_digest(block: bytes) -> bytes:
    return H(domain("fl2serve.request") + block)


def public_values(digests: Sequence[bytes]) -> bytes:
    """The 32 bytes that the guest commits."""
    if not digests:
        raise ValueError("a proof covers at least one request")
    return H(domain("fl2serve.proof") + u32(len(digests)) + b"".join(map(digest32, digests)))


def write_hzin(strings: Iterable[bytes]) -> bytes:
    return b"".join(u32(len(s)) + s for s in strings)


def read_hzin(data: bytes) -> list[bytes]:
    strings, at = [], 0
    while at < len(data):
        if at + 4 > len(data):
            raise ValueError("the input file is cut")
        length = int.from_bytes(data[at:at + 4], "little")
        if at + 4 + length > len(data):
            raise ValueError("the input file is cut")
        strings.append(data[at + 4:at + 4 + length])
        at += 4 + length
    return strings
