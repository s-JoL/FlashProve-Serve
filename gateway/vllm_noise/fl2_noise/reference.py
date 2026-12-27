"""FlashProve 2's noise N(t, v) on the CPU (spec/ENDS.md, section 2), and the table that the GPU kernel shares."""

import hashlib
import struct
from functools import cache
from pathlib import Path

import numpy as np

TABLE_SHA256 = "15f2c6ac4a527fc1377a887a1ace97e861deef3c493b0f855ea3699ad3cbcc78"
HOTTEST = 320


@cache
def table() -> np.ndarray:
    data = Path(__file__).with_name("noise_table.u16").read_bytes()
    if hashlib.sha256(data).hexdigest() != TABLE_SHA256:
        raise ValueError("noise_table.u16 is not FlashProve 2's table")
    return np.frombuffer(data, "<u2")


def noise(seed: bytes, t: int, vocabulary: int, temperature256: int) -> np.ndarray:
    blocks = (hashlib.blake2b(seed + struct.pack("<IIB", t, j, 64)).digest() for j in range(-(-vocabulary // 16)))
    word = np.frombuffer(b"".join(blocks), "<u4")[:vocabulary].astype(np.int64)
    a = np.minimum(word, 2**32 - 1 - word)
    k = np.minimum(a, 2**31 - 1 - a)
    e = np.frexp(k)[1]  # the bit length of k
    return table()[(a >> 30 << 15) + (e << 10) + (k << 11 >> e) % 1024].astype(np.int64) * temperature256 >> 8


def choose(logits: np.ndarray, seed: bytes, t: int, temperature256: int) -> int:
    """The only token with a gap of 0 for these logits, in nats: the first maximum."""
    scores = np.floor(np.asarray(logits, np.float64) * 1024) + noise(seed, t, len(logits), temperature256)
    return int(scores.argmax())
