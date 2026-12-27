"""Stand-ins for the two provers, run as commands. Seals, tree, coins and values follow FL2's spec/ENDS.md literally, only the proof is none.

    python fake_provers.py prove REQUESTS OUT      python fake_provers.py hide INPUT PROOF      python fake_provers.py check PROOF VALUES
"""

import json
import os
import struct
import sys
from hashlib import blake2b
from pathlib import Path
from random import Random

from fl2serve_client.scalar import noise

P = 2**128 - 9 * 2**32 + 1
SPAN, WIDTH, LAG, COUNT = 32, 16, 5, 6


def h(data, tag=None):
    if tag is not None:
        data += bytes([tag]) if len(data) % 2 == 0 else bytes([0, tag + 128])
    return blake2b(data).digest()[:32]


def words(tokens):
    return struct.pack(f"<{len(tokens)}I", *tokens)


def text_of(r):
    return words([len(r["prompt"]) + 9]) + bytes.fromhex(r["seed"]) + words([r["temperature"], *r["prompt"], len(r["reply"]), *r["reply"]])


def tree(leaves):
    """The root and each leaf's path. A node without a neighbour rises as it is."""
    paths, level, places = [b""] * len(leaves), list(leaves), list(range(len(leaves)))
    while len(level) > 1:
        for i, at in enumerate(places):
            if at ^ 1 < len(level):
                paths[i] += level[at ^ 1]
            places[i] = at // 2
        level = [h(level[i] + level[i + 1]) if i + 1 < len(level) else level[i] for i in range(0, len(level), 2)]
    return level[0], paths


def value_of(r, score, mask, coins, rh, rl, w):
    """FL2's client equation, term by term."""
    k, p, x = coins, len(r["prompt"]), r["prompt"] + r["reply"]
    n, seed, row = len(x), bytes.fromhex(r["seed"]), lambda t: rh[t // SPAN] * rl[t % SPAN]
    total = mask + k[0] * score[0] + k[1] * score[1] + k[7] * row(n - 2 + LAG)
    for t in range(n):
        after = x[t + 1] if t + 1 < n else 0
        total += row(t) * (k[2] * x[t] + k[3] * after)
        if p - 1 <= t <= n - 2:
            drawn = [noise(seed, t, v, r["temperature"]) for v in range(len(w))]
            total += row(t) * (k[4] + k[6] * sum(w[v] * (drawn[v] - drawn[after] + (v < after)) for v in range(len(w))))
    return (total + k[5] * score[2] * row(n - 2)) % P


def prove(requests, out):
    asked = [json.loads(line) for line in Path(requests).read_text().splitlines()]
    if mode := os.environ.get("FAKE_PROVE"):
        print("it broke on", asked[0]["prompt"])
        sys.exit(1) if mode == "fail" else None
    vocabulary = int(os.environ["FAKE_VOCABULARY"])
    draw = Random(str(asked))
    element = lambda: draw.randrange(P)
    filler = {"prompt": [asked[0]["prompt"][0]], "reply": [0], "seed": "0" * 64, "temperature": 0}
    order = [filler, *reversed(asked)]  # FL2 deals requests as it likes.
    order += [filler] * (COUNT - len(order))
    rows = SPAN * -(-(max(len(r["prompt"] + r["reply"]) for r in order) + LAG + 1) // SPAN)
    coins, rh, rl = [element() for _ in range(8)], [element() for _ in range(rows // SPAN)], [element() for _ in range(SPAN)]
    wh, wl = [element() for _ in range(-(-vocabulary // WIDTH))], [element() for _ in range(WIDTH)]
    w = [a * b % P for a in wh for b in wl][:vocabulary]
    receipts, leaves, values, sealed = [], [], [], []
    for r in order:
        name, own, blind, read = draw.randbytes(32), draw.randbytes(40), draw.randbytes(40) + bytes(20), draw.randbytes(48)
        mask, score = element(), [0, 0, int(r["reply"][-1] in r.get("stops", []))]
        own += mask.to_bytes(16, "little")
        seal, lid = h(own + h(blind, 23) + text_of(r), 6), h(read, 24)
        leaves.append(h(seal + name + lid, 22))
        values.append(value_of(r, score, mask, coins, rh, rl, w))
        sealed.append((name, lid, own, blind, seal, read, score))
    root, paths = tree(leaves)
    for i, (r, (name, lid, own, blind, seal, read, score), path) in enumerate(zip(order, sealed, paths)):
        place = words([i])
        receipts.append(
            {key: r[key] for key in ("prompt", "reply", "seed", "temperature")}
            | {"number": i, "score": score, "receipt": (b"\0" + place + name + lid + own + blind + path).hex()}
            | {"bits": 0, "opening": (place + seal + name + read + path).hex()}
        )
    out = Path(out)
    (out / "keep").mkdir(parents=True)
    leak = receipts[1]["receipt"] if os.environ.get("FAKE_PROVE") == "leak" else ""
    (out / "proof").write_bytes(b"no proof, only a stand-in " + root + leak.encode())
    (out / "keep/weights.proof").write_bytes(b"weights")
    (out / "keep/weights.names").write_bytes(b"names")
    (out / "receipts").write_text("".join(json.dumps(r) + "\n" for r in receipts))
    many = lambda numbers: [x.to_bytes(16, "little").hex() for x in numbers]
    line = {
        "first": 0, "count": COUNT, "rows": rows, "vocabulary": vocabulary, "spans": 1, "start": order[0]["prompt"][0], "marked": True,
        "closing_lag": LAG, "listed": [2**42 - 1, 320], "k": many(coins), "rh": many(rh), "rl": many(rl), "wh": many(wh), "wl": many(wl),
        "values": many(values),
    }  # fmt: skip
    (out / "export.json").write_text(json.dumps({"program_sha256": "00" * 32, "batch_root": root.hex(), "count": COUNT, "lines": [line]}))


class Reader:
    def __init__(self, data):
        self.data, self.at = data, 0

    def take(self, n):
        assert self.at + n <= len(self.data), "a block is cut"
        self.at += n
        return self.data[self.at - n : self.at]

    def u32(self, n=1):
        found = struct.unpack(f"<{n}I", self.take(4 * n))
        return found if n > 1 else found[0]

    def elements(self, n=None):
        found = [int.from_bytes(self.take(16), "little") for _ in range(self.u32() if n is None else n)]
        assert all(x < P for x in found)
        return found

    def tokens(self):
        return [self.u32() for _ in range(self.u32())]

    def rest(self):
        return self.take(len(self.data) - self.at)


def guest(data):
    """The statement of PROTOCOL.md, section 5, read once more. Gives the 32 public bytes."""
    whole, strings = Reader(data), []
    while whole.at < len(data):
        strings.append(whole.take(whole.u32()))
    strings, digests = iter(strings), []
    named = lambda name, data: h(name.encode().ljust(16, b"\0") + data)
    number = lambda: Reader(next(strings)).u32()
    for _ in range(number()):
        block = next(strings)
        b = Reader(block)
        assert b.take(8) == b"FL2HZB01"
        count, root, (k2, k3, k6), vocabulary = b.u32(), b.take(32), b.elements(3), b.u32()
        rh, rl, wh, wl = (b.elements() for _ in range(4))
        no_sys, no_think = b.tokens(), b.tokens()
        assert not b.rest() and all(x == sorted({*x}) for x in (no_sys, no_think)) and len(rl) == 32
        w = [x * y % P for x in wh for y in wl][:vocabulary]
        for _ in range(number()):
            public, secret = next(strings), Reader(next(strings))
            r = Reader(public)
            assert r.take(8) == b"FL2HZR01" and r.take(32) == named("fl2serve.coins", block)
            place, row0, lid, (value, scalar), temperature, seed = r.u32(), r.u32(), r.take(32), r.elements(2), r.u32(), r.take(32)
            p, n, a, m, c, l = r.u32(6)
            shown, commits, _ = iter(r.tokens()), (r.take(32), r.take(32)), r.take(32)
            assert not r.rest() and m + l and place < count
            name, salt, mask, blind, sys_salt, think_salt = (secret.take(x) for x in (32, 40, 16, 60, 32, 32))
            system, think, path = secret.tokens(), secret.tokens(), secret.rest()
            assert (len(system), len(think)) == (m, l) and not {*system} & {*no_sys} and not {*think} & {*no_think}
            for kind, own, tokens, commit in ("system", sys_salt, system, commits[0]), ("think", think_salt, think, commits[1]):
                assert commit == (named(f"fl2serve.{kind}", own + words([len(tokens), *tokens])) if tokens else bytes(32))
            hidden = dict(zip(range(a, a + m), system)) | dict(zip(range(c, c + l), think))
            x = [hidden[t] if t in hidden else next(shown) for t in range(p + n)]
            assert next(shown, None) is None and max(x) < vocabulary and blind[40:] == bytes(20)
            node = h(salt + mask + h(blind, 23) + text_of({"prompt": x[:p], "reply": x[p:], "seed": seed.hex(), "temperature": temperature}), 6)
            node, at, size = h(node + name + lid, 22), place, count
            while size > 1:
                if at | 1 < size:
                    other, path = path[:32], path[32:]
                    node = h(other + node if at % 2 else node + other)
                at, size = at // 2, (size + 1) // 2
            assert node == root and not path
            row = lambda t: rh[(row0 + t) // 32] * rl[(row0 + t) % 32]
            total = scalar + int.from_bytes(mask, "little")
            for t, v in hidden.items():
                total += k2 * row(t) * v + k3 * row(t - 1) * v
                if t >= p:
                    total += k6 * row(t - 1) * (sum(w[:v]) - sum(w) * noise(seed, t - 1, v, temperature))
            assert (total - value) % P == 0, "the equation does not hold"
            digests.append(named("fl2serve.request", public))
    assert digests and next(strings, None) is None
    return named("fl2serve.proof", words([len(digests)]) + b"".join(digests))


if __name__ == "__main__":
    command, *paths = sys.argv[1:]
    if command == "prove":
        prove(*paths)
    elif command == "hide":
        if os.environ.get("FAKE_HIDE") == "fail":
            sys.exit("no GPU")
        Path(paths[1]).write_bytes(guest(Path(paths[0]).read_bytes()).ljust(964, b"\0"))
    else:
        assert Path(paths[0]).read_bytes()[:32].hex() == paths[1]
