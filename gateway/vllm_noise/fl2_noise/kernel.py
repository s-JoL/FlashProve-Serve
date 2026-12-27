"""The fused sampling step on the GPU: logits in nats -> floor(logits * 1024) + N(t, v), in place, for a whole batch in one kernel."""

import torch
import triton
import triton.language as tl

GROUPS = 64  # hashes, so 1024 tokens, for one program


@triton.jit
def _rotr(x, n: tl.constexpr):
    return (x >> n) | (x << (64 - n))


@triton.jit
def _g(a, b, c, d, x, y):
    a = a + b + x
    d = _rotr(d ^ a, 32)
    c = c + d
    b = _rotr(b ^ c, 24)
    a = a + b + y
    d = _rotr(d ^ a, 16)
    c = c + d
    b = _rotr(b ^ c, 63)
    return a, b, c, d


@triton.jit
def _round(v0, v1, v2, v3, v4, v5, v6, v7, v8, v9, v10, v11, v12, v13, v14, v15, m0, m1, m2, m3, m4, m5, m6, m7, m8, m9, m10, m11, m12, m13, m14, m15):
    v0, v4, v8, v12 = _g(v0, v4, v8, v12, m0, m1)
    v1, v5, v9, v13 = _g(v1, v5, v9, v13, m2, m3)
    v2, v6, v10, v14 = _g(v2, v6, v10, v14, m4, m5)
    v3, v7, v11, v15 = _g(v3, v7, v11, v15, m6, m7)
    v0, v5, v10, v15 = _g(v0, v5, v10, v15, m8, m9)
    v1, v6, v11, v12 = _g(v1, v6, v11, v12, m10, m11)
    v2, v7, v8, v13 = _g(v2, v7, v8, v13, m12, m13)
    v3, v4, v9, v14 = _g(v3, v4, v9, v14, m14, m15)
    return v0, v1, v2, v3, v4, v5, v6, v7, v8, v9, v10, v11, v12, v13, v14, v15


@triton.jit
def _blake2b_41(m0, m1, m2, m3, m4):
    """BLAKE2b-512 of 41 bytes: the seed, u32 t, u32 group and the byte 64. The zero words of the block fold away."""
    m5 = tl.cast(64, tl.uint64)
    z = tl.cast(0, tl.uint64)
    i0 = tl.cast(0x6A09E667F3BCC908, tl.uint64)
    i1 = tl.cast(0xBB67AE8584CAA73B, tl.uint64)
    i2 = tl.cast(0x3C6EF372FE94F82B, tl.uint64)
    i3 = tl.cast(0xA54FF53A5F1D36F1, tl.uint64)
    i4 = tl.cast(0x510E527FADE682D1, tl.uint64)
    i5 = tl.cast(0x9B05688C2B3E6C1F, tl.uint64)
    i6 = tl.cast(0x1F83D9ABFB41BD6B, tl.uint64)
    i7 = tl.cast(0x5BE0CD19137E2179, tl.uint64)
    h0 = i0 ^ 0x01010040
    v = (h0, i1, i2, i3, i4, i5, i6, i7, i0, i1, i2, i3, i4 ^ 41, i5, ~i6, i7)
    v = _round(*v, m0, m1, m2, m3, m4, m5, z, z, z, z, z, z, z, z, z, z)
    v = _round(*v, z, z, m4, z, z, z, z, z, m1, z, m0, m2, z, z, m5, m3)
    v = _round(*v, z, z, z, m0, m5, m2, z, z, z, z, m3, z, z, m1, z, m4)
    v = _round(*v, z, z, m3, m1, z, z, z, z, m2, z, m5, z, m4, m0, z, z)
    v = _round(*v, z, m0, m5, z, m2, m4, z, z, z, m1, z, z, z, z, m3, z)
    v = _round(*v, m2, z, z, z, m0, z, z, m3, m4, z, z, m5, z, z, m1, z)
    v = _round(*v, z, m5, m1, z, z, z, m4, z, m0, z, z, m3, z, m2, z, z)
    v = _round(*v, z, z, z, z, z, m1, m3, z, m5, m0, z, m4, z, z, m2, z)
    v = _round(*v, z, z, z, z, z, m3, m0, z, z, m2, z, z, m1, m4, z, m5)
    v = _round(*v, z, m2, z, m4, z, z, m1, m5, z, z, z, z, m3, z, z, m0)
    v = _round(*v, m0, m1, m2, m3, m4, m5, z, z, z, z, z, z, z, z, z, z)
    v = _round(*v, z, z, m4, z, z, z, z, z, m1, z, m0, m2, z, z, m5, m3)
    return (
        h0 ^ v[0] ^ v[8], i1 ^ v[1] ^ v[9], i2 ^ v[2] ^ v[10], i3 ^ v[3] ^ v[11],
        i4 ^ v[4] ^ v[12], i5 ^ v[5] ^ v[13], i6 ^ v[6] ^ v[14], i7 ^ v[7] ^ v[15],
    )  # fmt: skip


@triton.jit
def _add_noise(row_ptr, token, word, temperature, table_ptr, vocabulary):
    a = tl.minimum(word, ~word)
    k = tl.minimum(a, 0x7FFFFFFF - a)
    # As a float, k shows its bit length and the ten bits after its first. A cleared bit stops any carry from rounding.
    bits = (k & ~(k >> 12)).to(tl.int32).to(tl.float32).to(tl.int32, bitcast=True)
    index = ((a >> 30) << 15).to(tl.int32) | tl.maximum((bits >> 13) - (126 << 10), 0)
    noise = (tl.load(table_ptr + index).to(tl.int32) * temperature) >> 8
    mask = token < vocabulary
    logits = tl.load(row_ptr + token, mask=mask, other=0.0)
    tl.store(row_ptr + token, tl.floor(logits * 1024.0) + noise.to(tl.float32), mask=mask)


@triton.jit
def _score_kernel(
    logits_ptr,
    logits_stride,
    slots_ptr,
    positions_ptr,
    seeds_ptr,
    temperatures_ptr,
    table_ptr,
    vocabulary,
    GROUPS: tl.constexpr,
):
    row = tl.program_id(0).to(tl.int64)
    slot = tl.load(slots_ptr + row).to(tl.int64)
    temperature = tl.load(temperatures_ptr + slot, mask=slot >= 0, other=-1)
    if temperature < 0:
        return
    row_ptr = logits_ptr + row * logits_stride
    first = tl.program_id(1) * GROUPS
    if temperature == 0:
        token = first * 16 + tl.arange(0, GROUPS * 16)
        mask = token < vocabulary
        logits = tl.load(row_ptr + token, mask=mask, other=0.0)
        tl.store(row_ptr + token, tl.floor(logits * 1024.0), mask=mask)
        return
    group = first + tl.arange(0, GROUPS)
    t = tl.load(positions_ptr + row).to(tl.uint64)
    seed = seeds_ptr + slot * 4
    m0 = tl.load(seed).to(tl.uint64)
    m1 = tl.load(seed + 1).to(tl.uint64)
    m2 = tl.load(seed + 2).to(tl.uint64)
    m3 = tl.load(seed + 3).to(tl.uint64)
    h = _blake2b_41(m0, m1, m2, m3, t | (group.to(tl.uint64) << 32))
    for i in tl.static_range(8):
        _add_noise(row_ptr, group * 16 + 2 * i, h[i].to(tl.uint32), temperature, table_ptr, vocabulary)
        _add_noise(row_ptr, group * 16 + 2 * i + 1, (h[i] >> 32).to(tl.uint32), temperature, table_ptr, vocabulary)


def score_(
    logits: torch.Tensor,  # [rows, vocabulary] float32, becomes the scores
    slots: torch.Tensor,  # [rows] row -> slot, or -1
    positions: torch.Tensor,  # [rows] t: the position of the token that the row has read
    seeds: torch.Tensor,  # [slots, 4] int64, little endian words
    temperatures: torch.Tensor,  # [slots] int32 in 256ths; negative leaves the row alone
    table: torch.Tensor,  # [65536] int16
) -> torch.Tensor:
    rows, vocabulary = logits.shape
    _score_kernel[(rows, triton.cdiv(vocabulary, GROUPS * 16))](
        logits,
        logits.stride(0),
        slots.contiguous(),
        positions.contiguous(),
        seeds,
        temperatures,
        table,
        vocabulary,
        GROUPS=GROUPS,
    )
    return logits
