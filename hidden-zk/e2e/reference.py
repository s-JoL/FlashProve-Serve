"""FL2's client equation and the hidden-token split in plain Python, written from spec/ENDS.md and PROTOCOL.md alone.

    python reference.py FILE.hzin     runs every check of the guest (PROTOCOL.md, section 5) and prints the digest it commits

A second implementation beside the Rust core: the two share no code and must agree on every block, scalar and refusal.
"""

import hashlib
import struct
import sys
from functools import cache
from pathlib import Path

import numpy as np

P = 2**128 - 9 * 2**32 + 1
ZERO = bytes(32)


class Refused(Exception):
    pass


def need(true, why):
    if not true:
        raise Refused(why)


# Hashes


def H(*pieces):
    return hashlib.blake2b(b"".join(pieces)).digest()[:32]


def FH(tag, *pieces):
    b = b"".join(pieces)
    return H(b, bytes([tag]) if len(b) % 2 == 0 else bytes([0, tag + 128]))


def u32(*xs):
    return struct.pack(f"<{len(xs)}I", *xs)


def domain(name):
    return name.encode().ljust(16, b"\0")


def commit(kind, salt, tokens):
    """sys_commit for the kind "system", stream_commit for "think"."""
    return H(domain(f"fl2serve.{kind}"), salt, u32(len(tokens), *tokens))


def visible_commit(tokens):
    return H(domain("fl2serve.visible"), u32(len(tokens), *tokens))


def seal(tape, prompt, seed, temperature, own, blind):
    """FL2's request commitment. own is the salt and the mask."""
    words = u32(prompt + 9) + seed + u32(temperature, *tape[:prompt], len(tape) - prompt, *tape[prompt:])
    return FH(6, own, FH(23, blind), words)


def root_of(leaf, i, count, path):
    """The root above leaf i. An odd last node has no sibling and moves up."""
    need(i < count and len(path) % 32 == 0, "the leaf or its path is malformed")
    siblings = [path[j : j + 32] for j in range(0, len(path), 32)]
    while count > 1:
        if i ^ 1 < count:
            need(siblings, "the path is too short")
            pair = [leaf, siblings.pop(0)]
            leaf = H(*pair[:: -1 if i % 2 else 1])
        i, count = i // 2, (count + 1) // 2
    need(not siblings, "the path is too long")
    return leaf


# Noise. The table's steps are those of FL2's functions/ends/gumbel.py (Apache-2.0), which defines it.


def round24(y):
    cut = y.bit_length() - 24
    return y if cut <= 0 else (y + (1 << cut - 1) - 1 + (y >> cut & 1)) >> cut << cut


def minus_ln(y, point):
    whole = y.bit_length() - 1
    w, log = y << 63 - whole, whole
    for _ in range(48):
        w *= w
        bit = w >> 127
        w, log = w >> 63 + bit, 2 * log + bit
    return 195_103_586_505_167 * ((point << 48) - log) >> 48


def gumbel(x):
    u = max(round24(round24(x) * (2**24 - 1)), 2**24 - 1)
    return minus_ln(u, 60) if u < 2**39 else minus_ln(minus_ln(2**55 - u, 55), 53)


@cache
def table():
    entries = [0] * 65536
    for side in (0, 1):
        for e in range(31):
            for m in range(1024):
                low, high = (-(-(k << e) // 2048) for k in (1024 + m, 1025 + m)) if e else (m, 1)
                if low < high:
                    ends = [2**31 - 1 - k if side else k for k in (low, high - 1)]
                    entries[side << 15 | e << 10 | m] = sum(map(gumbel, ends)) // 2
    digest = hashlib.sha256(struct.pack("<65536Q", *entries)).hexdigest()
    assert digest.startswith("090e3da3a772ee5a"), "not FL2's noise table"
    return np.array(entries, np.uint64) >> np.uint64(38)


def words(seed, t, blocks):
    """The hash words of row t for tokens 16b to 16b + 15, b in blocks."""
    head = hashlib.blake2b(seed + u32(t))
    out = bytearray()
    for b in blocks:
        h = head.copy()
        h.update(u32(b) + b"\x40")
        out += h.digest()
    return np.frombuffer(bytes(out), "<u4").astype(np.int64)


def noise(seed, t, temperature, vocabulary):
    """N(t, v) for all v, as in ENDS.md, section 2."""
    return pick(words(seed, t, range(-(-vocabulary // 16))), temperature)[:vocabulary]


def noise_at(seed, t, temperature, v):
    return int(pick(words(seed, t, [v // 16])[v % 16 : v % 16 + 1], temperature)[0])


def pick(w, temperature):
    a = np.minimum(w, 2**32 - 1 - w)
    k = np.minimum(a, 2**31 - 1 - a)
    e = np.frexp(k.astype(np.float64))[1].astype(np.int64)
    entry = (a >> 30 << 15) + (e << 10) + ((k << 11 >> e) & 1023)
    return table()[entry].astype(np.int64) * temperature // 256


# The equation


class Coins:
    """What one input line of FL2's verifier fixes, from the JSON of --export-client-inputs."""

    def __init__(self, export, number=0):
        find = [x for x in export["lines"] if x["first"] <= number < x["first"] + x["count"]]
        need(len(find) == 1, f"no single input line takes request {number}")
        line = find[0]
        self.root, self.count = bytes.fromhex(export["batch_root"]), export["count"]
        self.first, self.rows, self.vocabulary, self.spans = (line[x] for x in ("first", "rows", "vocabulary", "spans"))
        self.start, self.marked, self.lag, self.listed = (line[x] for x in ("start", "marked", "closing_lag", "listed"))
        for name in ("k", "rh", "rl", "wh", "wl", "values"):
            read = [int.from_bytes(bytes.fromhex(x), "little") for x in line[name]]
            need(all(x < P for x in read), f"{name} is not of the field")
            setattr(self, name, read)
        self.spread()

    def spread(self):
        """All weights on the vocabulary, their sums and their digits of 16 bits."""
        w = [a * b % P for a in self.wh for b in self.wl][: self.vocabulary]
        need(len(w) == self.vocabulary, "too few weights on the vocabulary")
        self.below = [0]
        for x in w:
            self.below.append((self.below[-1] + x) % P)
        digits = np.frombuffer(b"".join(x.to_bytes(16, "little") for x in w), "<u2")
        self.digits = digits.reshape(-1, 8).astype(np.int64)

    def r(self, t):
        return self.rh[t // 32] * self.rl[t % 32] % P

    def value(self, number):
        return self.values[number - self.first]

    def row0(self, number):
        return 32 * (number % self.spans)

    def scan(self, seed, t, temperature):
        """The sum over v of w[v] N(t, v)."""
        sums = noise(seed, t, temperature, self.vocabulary) @ self.digits
        return sum(int(x) << 16 * i for i, x in enumerate(sums)) % P


def public_part(coins, number, tape, prompt, seed, temperature, score):
    """scalar_public: the equation's terms without the mask and without the hidden tokens, which are None in tape."""
    n, row0, k = len(tape), coins.row0(number), coins.k
    need(0 < prompt < n and row0 + n <= coins.rows + 1, "the request does not fit")
    need(coins.start is None or tape[0] == coins.start, "the request starts with a wrong token")
    need(temperature <= coins.listed[1], "the temperature is not listed")
    total = k[0] * score[0] + k[1] * score[1] + k[5] * score[2] * coins.r(row0 + n - 2)
    if coins.lag is not None:
        # The verifier puts its mark (3 for a piece of a longer text) at a row that n fixes.
        closing = row0 + n - 2 + coins.lag
        need(closing < coins.rows, "no room for the safeguard's question")
        total += k[7] * (3 if coins.marked and seed == b"\xff" * 32 else 1) * coins.r(closing)
    for t, x in enumerate(tape):
        if x is not None:
            total += token_part(coins, row0, t, x, prompt, seed, temperature)
        if t >= prompt:
            r = coins.r(row0 + t - 1)
            total += k[4] * r + k[6] * r * coins.scan(seed, t - 1, temperature)
    return total % P


def token_part(c, row0, t, x, prompt, seed, temperature):
    """hidden(t) of PROTOCOL.md, section 2: all that depends on token t."""
    before = c.r(row0 + t - 1) if t else 0
    total = c.k[2] * c.r(row0 + t) * x + c.k[3] * before * x if row0 + t < c.rows else c.k[3] * before * x
    if t >= prompt:
        total += c.k[6] * before * (c.below[x] - c.below[-1] * noise_at(seed, t - 1, temperature, x))
    return total % P


def whole_part(c, number, tape, prompt, seed, temperature, score):
    """The same sum, row by row as FL2's verifier forms it, for a tape without hidden tokens."""
    n, row0, k = len(tape), c.row0(number), c.k
    total = k[0] * score[0] + k[1] * score[1]
    if c.lag is not None:
        total += k[7] * (3 if c.marked and seed == b"\xff" * 32 else 1) * c.r(row0 + n - 2 + c.lag)
    at = lambda t: tape[t] if t < n else 0
    for t in range(c.rows - row0):
        row = k[2] * at(t) + k[3] * at(t + 1)
        if prompt - 1 <= t <= n - 2:
            y = at(t + 1)
            own = noise_at(seed, t, temperature, y)
            row += k[4] + k[6] * (c.scan(seed, t, temperature) - c.below[-1] * own + c.below[y])
        if t == n - 2:
            row += k[5] * score[2]
        total += c.r(row0 + t) * row
    return total % P


def receipt_of(line):
    """The parts of a line of FL2's receipts."""
    b, parts, at = bytes.fromhex(line["receipt"]), {}, 0
    for name, size in dict(kind=1, i=4, name=32, lid=32, salt=40, mask=16, blind=60).items():
        parts[name], at = b[at : at + size], at + size
    need(len(b) >= at and parts["kind"] == b"\0" and parts["i"] == u32(line["number"]), "not this request's receipt")
    need(parts["blind"][40:] == bytes(20), "the blind does not end in zeros")
    return parts | {"path": b[at:]}


def accepts(coins, line):
    """FL2's whole check of a request whose texts are at hand. line is one of FL2's receipts."""
    p, tape, seed = receipt_of(line), line["prompt"] + line["reply"], bytes.fromhex(line["seed"])
    need(all(x < coins.vocabulary for x in tape), "a token is not in the vocabulary")
    s = seal(tape, len(line["prompt"]), seed, line["temperature"], p["salt"] + p["mask"], p["blind"])
    need(root_of(FH(22, s, p["name"], p["lid"]), line["number"], coins.count, p["path"]) == coins.root, "wrong root")
    given = (line["number"], tape, len(line["prompt"]), seed, line["temperature"], line["score"])
    whole = whole_part(coins, *given)
    need(whole == public_part(coins, *given), "the two forms of the equation differ")
    mask = int.from_bytes(p["mask"], "little")
    need(mask < P and (whole + mask) % P == coins.value(line["number"]), "the value is another")


# Blocks


def vec(items, size=4):
    return u32(len(items)) + b"".join(x.to_bytes(size, "little") for x in items)


def batch_block(coins, forbidden_sys, forbidden_think):
    k = b"".join(coins.k[i].to_bytes(16, "little") for i in (2, 3, 6))
    weights = b"".join(vec(x, 16) for x in (coins.rh, coins.rl, coins.wh, coins.wl))
    names = vec(sorted(set(forbidden_sys))) + vec(sorted(set(forbidden_think)))
    return b"FL2HZB01" + u32(coins.count) + coins.root + k + u32(coins.vocabulary) + weights + names


def request_block(batch, coins, r):
    """r has the public facts of a request: number, lid, tape with None where hidden, prompt, seed, temperature, score, spans, commitments, context."""
    scalar = public_part(coins, r["number"], r["tape"], r["prompt"], r["seed"], r["temperature"], r["score"])
    return b"".join(
        [
            b"FL2HZR01",
            H(domain("fl2serve.coins"), batch),
            u32(r["number"], coins.row0(r["number"])),
            r["lid"],
            coins.value(r["number"]).to_bytes(16, "little"),
            scalar.to_bytes(16, "little"),
            u32(r["temperature"]),
            r["seed"],
            u32(r["prompt"], len(r["tape"]) - r["prompt"], *r["sys"], *r["think"]),
            vec([x for x in r["tape"] if x is not None]),
            r["sys_commit"],
            r["stream_commit"],
            r["context"],
        ]
    )


def secret_block(parts, sys_salt, think_salt, sys_tokens, think_tokens):
    fixed = parts["name"] + parts["salt"] + parts["mask"] + parts["blind"] + sys_salt + think_salt
    return fixed + vec(sys_tokens) + vec(think_tokens) + parts["path"]


def write_hzin(batches):
    """batches: (batch block, [(request block, secret block), …]) for each."""
    strings = [u32(len(batches))]
    for block, requests in batches:
        strings += [block, u32(len(requests))] + [x for pair in requests for x in pair]
    return b"".join(u32(len(x)) + x for x in strings)


class Reader:
    def __init__(self, data):
        self.data, self.at = data, 0

    def take(self, n):
        need(self.at + n <= len(self.data), "the input is too short")
        self.at += n
        return self.data[self.at - n : self.at]

    def u32(self):
        return int.from_bytes(self.take(4), "little")

    def F(self):
        x = int.from_bytes(self.take(16), "little")
        need(x < P, "not of the field")
        return x

    def vec(self, read):
        n = self.u32()
        need(n <= len(self.data), "a list is too long")
        return [read() for _ in range(n)]

    def rest(self):
        return self.take(len(self.data) - self.at)

    def end(self):
        need(self.at == len(self.data), "bytes are left over")


class BatchBlock(Coins):
    def __init__(self, block):
        b = Reader(block)
        need(b.take(8) == b"FL2HZB01", "not a batch block")
        self.count, self.root = b.u32(), b.take(32)
        k2, k3, k6 = b.F(), b.F(), b.F()
        self.k = [None, None, k2, k3, None, None, k6]
        self.vocabulary = b.u32()
        self.rh, self.rl, self.wh, self.wl = (b.vec(b.F) for _ in range(4))
        self.forbidden = [b.vec(b.u32), b.vec(b.u32)]
        b.end()
        need(len(self.rl) == 32 and self.wl, "the weights are malformed")
        need(all(x < y for f in self.forbidden for x, y in zip(f, f[1:])), "a forbidden list does not increase")
        self.rows = 32 * len(self.rh)
        self.spread()


def check(batch, digest, block, secret):
    """The guest's checks for one request. Returns d_j."""
    b = Reader(block)
    need(b.take(8) == b"FL2HZR01" and b.take(32) == digest, "not a request block of this batch")
    number, row0, lid, value, scalar = b.u32(), b.u32(), b.take(32), b.F(), b.F()
    temperature, seed, prompt, reply = b.u32(), b.take(32), b.u32(), b.u32()
    (s0, s), (h0, h) = (b.u32(), b.u32()), (b.u32(), b.u32())
    public, sys_commit, stream_commit, _ = b.vec(b.u32), b.take(32), b.take(32), b.take(32)
    b.end()
    n = prompt + reply
    need(temperature <= 320 and prompt and reply and s + h > 0, "the request is malformed")
    need((s0 >= 1 and s0 + s <= prompt) if s else s0 == 0, "the system span is misplaced")
    need((h0 >= prompt and h0 + h <= n) if h else h0 == 0, "the think span is misplaced")
    need(len(public) == n - s - h, "the public tokens do not fill the tape")

    x = Reader(secret)
    name, own, blind, salts = x.take(32), x.take(56), x.take(60), (x.take(32), x.take(32))
    hidden, path = (x.vec(x.u32), x.vec(x.u32)), x.rest()
    mask = int.from_bytes(own[40:], "little")
    need(mask < P and blind[40:] == bytes(20), "the seal's secrets are malformed")
    need([len(y) for y in hidden] == [s, h], "a hidden span has another length")
    for kind, count, salt, tokens, sealed in zip(("system", "think"), (s, h), salts, hidden, (sys_commit, stream_commit)):
        need(sealed == (commit(kind, salt, tokens) if count else ZERO), f"the commitment to {kind} does not open")
    need(all(not set(y) & set(f) for y, f in zip(hidden, batch.forbidden)), "a hidden token is forbidden")

    tape = list(public)
    for at, tokens in ((s0, hidden[0]), (h0, hidden[1])):
        tape[at:at] = tokens
    need(all(y < batch.vocabulary for y in tape), "a token is not in the vocabulary")
    leaf = FH(22, seal(tape, prompt, seed, temperature, own, blind), name, lid)
    need(root_of(leaf, number, batch.count, path) == batch.root, "the seal does not lead to the root")
    need(row0 % 32 == 0 and row0 + n <= batch.rows + 1, "the request does not fit the rows")
    spots = [*range(s0, s0 + s), *range(h0, h0 + h)]
    total = scalar + mask + sum(token_part(batch, row0, t, tape[t], prompt, seed, temperature) for t in spots)
    need(total % P == value, "the equation does not hold")
    return H(domain("fl2serve.request"), block)


def execute(hzin):
    """The guest: its digests d_j and the 32 bytes that it commits, or Refused."""
    r = Reader(hzin)
    string = lambda: r.take(r.u32())
    count = lambda: struct.unpack("<I", string())[0]
    digests = []
    for _ in range(count()):
        block = string()
        batch, digest = BatchBlock(block), H(domain("fl2serve.coins"), block)
        digests += [check(batch, digest, string(), string()) for _ in range(count())]
    r.end()
    need(digests, "no request")
    return digests, H(domain("fl2serve.proof"), u32(len(digests)), *digests)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    try:
        digests, committed = execute(Path(sys.argv[1]).read_bytes())
    except Refused as e:
        sys.exit(f"REFUSED: {e}")
    print(f"{len(digests)} requests\n{committed.hex()}")
