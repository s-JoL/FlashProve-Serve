"""An independent, slow reading of FL2's client equation (PROTOCOL.md section 2, FL2's spec/ENDS.md section 2).

It shares no code with the Rust one and is there to cross-check it. A visible reply token costs one hash for every 16
words of the vocabulary; a hidden token costs one hash.
"""

from __future__ import annotations

import struct
from collections.abc import Iterable, Sequence
from copy import copy
from dataclasses import replace
from functools import cache
from hashlib import blake2b, sha256
from importlib import resources
from itertools import accumulate

from .wire import P, SPAN, Batch, Tape, TurnTape

CLIP = 2816  # 2.75 nats in units of 2^-10
GRADE_STEPS = (0, 4, 8, 16, 32, 64, CLIP)
NOISE_TABLE_SHA256 = "15f2c6ac4a527fc1377a887a1ace97e861deef3c493b0f855ea3699ad3cbcc78"

try:
    import numpy
except ImportError:
    numpy = None


@cache
def noise_table() -> tuple[int, ...]:
    raw = resources.files(__package__).joinpath("noise_table.u16").read_bytes()
    if sha256(raw).hexdigest() != NOISE_TABLE_SHA256:
        raise RuntimeError("the packaged noise table is damaged")
    return struct.unpack("<65536H", raw)


def table_index(word: int) -> int:
    a = min(word, 2**32 - 1 - word)
    k = min(a, 2**31 - 1 - a)
    e = k.bit_length()
    return (a >> 30) << 15 | e << 10 | ((k << 11) >> e) & 1023


def noise(seed: bytes, row: int, token: int, temperature: int) -> int:
    if temperature == 0:
        return 0
    words = blake2b(seed + struct.pack("<II", row, token // 16) + b"\x40").digest()
    word = int.from_bytes(words[token % 16 * 4:token % 16 * 4 + 4], "little")
    return noise_table()[table_index(word)] * temperature // 256


def _row_words(seed: bytes, row: int, vocabulary: int) -> bytes:
    prefix = blake2b(seed + struct.pack("<I", row))
    parts = []
    for block in range((vocabulary + 15) // 16):
        state = prefix.copy()
        state.update(struct.pack("<I", block) + b"\x40")
        parts.append(state.digest())
    return b"".join(parts)[:4 * vocabulary]


class Weights:
    """r[t] and w[v] as the products that the coins define, with running sums of w."""

    def __init__(self, batch: Batch) -> None:
        self.batch = batch
        words = [h * l % P for h in batch.wh for l in batch.wl][:batch.vocabulary]
        self.w = words
        self.below = [0, *accumulate(words, lambda a, b: (a + b) % P)]
        if numpy is not None:
            limbs = numpy.frombuffer(b"".join(x.to_bytes(16, "little") for x in words), dtype="<u4").reshape(-1, 4)
            self._limbs = limbs.astype(numpy.uint64)
            self._table = numpy.array(noise_table(), dtype=numpy.uint64)

    def row(self, t: int) -> int:
        """A request may fill its slot, and its last token then has no row of its own."""
        if t == SPAN * len(self.batch.rh):
            return 0
        return self.batch.rh[t // SPAN] * self.batch.rl[t % SPAN] % P

    def of_turn(self, row0: int, shared: int) -> Weights:
        """For a turn that shares rows: a shared token has the weight of the row at its depth, an own one that of the row where it lies."""
        made, rh = copy(self), self.batch.rh
        made.batch = replace(self.batch, rh=rh[:shared // SPAN] + rh[row0 // SPAN:])
        return made

    def noise_sum(self, seed: bytes, row: int, temperature: int) -> int:
        """sum over v of w[v] N(row, v)."""
        if temperature == 0:
            return 0
        raw = _row_words(seed, row, self.batch.vocabulary)
        if numpy is None:
            table = noise_table()
            words = struct.unpack(f"<{self.batch.vocabulary}I", raw)
            return sum(w * (table[table_index(x)] * temperature // 256) for w, x in zip(self.w, words)) % P
        entries = self._entries(numpy.frombuffer(raw, dtype="<u4").astype(numpy.int64))
        noises = self._table[entries] * numpy.uint64(temperature) // numpy.uint64(256)
        # Noise is under 2^15 and a limb under 2^32, so 2^17 rows of the vocabulary fit 64 bits; longer ones go in parts.
        sums = [0, 0, 0, 0]
        for start in range(0, len(noises), 1 << 16):
            part = noises[start:start + (1 << 16), None] * self._limbs[start:start + (1 << 16)]
            sums = [a + int(b) for a, b in zip(sums, part.sum(axis=0))]
        return sum(x << 32 * i for i, x in enumerate(sums)) % P

    @staticmethod
    def _entries(words):
        a = numpy.minimum(words, 2**32 - 1 - words)
        k = numpy.minimum(a, 2**31 - 1 - a)
        e = numpy.frexp(k.astype(numpy.float64))[1].astype(numpy.int64)  # The bit length, 0 for 0.
        return (a >> 30) << 15 | e << 10 | ((k << 11) >> e) & 1023


def is_listed(score: Sequence[int], reply_len: int, temperature: int, listed: Sequence[int]) -> bool:
    """Whether FL2's key lists a grade with this score, and takes the temperature."""
    grades, hottest = listed
    m = reply_len

    def grade(i: int) -> tuple[int, int, int]:
        return min(GRADE_STEPS[i % 7] * (m + 128), m * CLIP), min((0, 1 + m // 1024, m)[i // 7 % 3], m), i // 21

    return temperature <= hottest and any(grades >> i & 1 and grade(i) == tuple(score) for i in range(42))


def scalar_public(
    batch: Batch, tape: Tape | TurnTape, score: Sequence[int], row0: int = 0, closing_lag: int = 0, weights: Weights | None = None,
) -> int:
    """The part of the client's value that public knowledge fixes. `closing_lag` counts from the last judged row."""
    weights = weights or Weights(batch)
    k, n = batch.k, tape.length
    tokens = tape.tokens()
    G, K, E = score
    rows = SPAN * len(batch.rh) - row0
    if n > rows + 1 or batch.guarded and n - 2 + closing_lag >= rows:
        raise ValueError("the request does not fit the rows of the batch")
    row = lambda t: weights.row(row0 + t)

    total = k[0] * G + k[1] * K
    if batch.guarded:
        marked = tape.seed == b"\xff" * 32
        total += k[7] * (1 + 2 * marked) * row(n - 2 + closing_lag)
    for t, token in enumerate(tokens):
        if token is not None:
            total += k[2] * row(t) * token
            if t:
                total += k[3] * row(t - 1) * token
    for t in range(tape.prompt_len - 1, n - 1):
        here, following = row(t), tokens[t + 1]
        total += k[4] * here
        inner = weights.noise_sum(tape.seed, t, tape.temperature)
        if following is not None:
            inner += weights.below[following] - weights.below[-1] * noise(tape.seed, t, following, tape.temperature)
        total += k[6] * here * inner
    total += k[5] * E * row(n - 2)
    return total % P


def hidden_sum(batch: Batch, tape: Tape | TurnTape, hidden: Iterable[tuple[int, int]], row0: int = 0, weights: Weights | None = None) -> int:
    """The guest's half of the equation, for tests and for a provider's own check. `hidden` gives (position, token)."""
    weights = weights or Weights(batch)
    k, total = batch.k, 0
    for t, token in hidden:
        before = weights.row(row0 + t - 1)
        total += k[2] * weights.row(row0 + t) * token + k[3] * before * token
        if t >= tape.prompt_len:
            inner = weights.below[token] - weights.below[-1] * noise(tape.seed, t - 1, token, tape.temperature)
            total += k[6] * before * inner
    return total % P


def scalar_public_turn(
    batch: Batch, tape: Tape | TurnTape, score: Sequence[int], row0: int, shared: int, closing_lag: int = 0, weights: Weights | None = None,
) -> int:
    """scalar_public of a turn that shares its first rows with earlier turns (version 2).

    Its whole history is one flat request under the weights of `of_turn`, but for the next-token terms that a shared row lacks.
    """
    if row0 % SPAN or shared % SPAN or not 0 <= shared <= row0 or shared >= tape.prompt_len:
        raise ValueError("the turn shares too much")
    own = (weights or Weights(batch)).of_turn(row0, shared)
    public = ((t, token) for t, token in enumerate(tape.tokens()) if token is not None)
    return (scalar_public(own.batch, tape, score, 0, closing_lag, own) - _next_of_shared(own, public, shared)) % P


def hidden_sum_turn(
    batch: Batch, tape: Tape | TurnTape, hidden: Iterable[tuple[int, int]], row0: int, shared: int, weights: Weights | None = None,
) -> int:
    own, hidden = (weights or Weights(batch)).of_turn(row0, shared), list(hidden)
    return (hidden_sum(own.batch, tape, hidden, 0, own) - _next_of_shared(own, hidden, shared)) % P


def _next_of_shared(own: Weights, tokens: Iterable[tuple[int, int]], shared: int) -> int:
    return own.batch.k[3] * sum(own.row(t - 1) * token for t, token in tokens if 0 < t <= shared)
