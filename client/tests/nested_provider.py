"""The tiny provider of provider.py under a key that nests chats: turns laid on earlier turns, blocks of version 2, and its guest.

The value of a turn is formed from the slot's physical rows, as FL2's prover does it, and shares no code with the client's scalar_public_turn.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from fl2serve_client import scalar, wire
from fl2serve_client.profile import Profile
from provider import (
    BEGIN, END, IDS, LAG, THINK_END, VOCABULARY, Cursor, Provider, Seal, Served, commit_proof, describe, fake_plonk, leaf_of, mac, read_batch, tree,
)

SPANS, SLOTS, SPAN = 24, 2, 32
OPENING = 1  # The template writes <think> only to open a reply.
P = wire.P


def ancestors(depth: list[int], s: int) -> list[int]:
    """The spans that span s sees: of each depth down to its own the last one laid (spec/ENDS.md section 7)."""
    return [max(k for k in range(s + 1) if depth[k] == d) for d in range(depth[s] + 1)]


def value_of(served: Served, slot: list[int], depth: list[int], s: int, shared: int, batch: wire.Batch, mask: int, weights: scalar.Weights) -> int:
    """FL2's sum for the turn whose own spans begin at span s of its slot. `depth` is the slot's, and `slot` its token in each row."""
    k, x, p = batch.k, served.tokens, len(served.prompt)
    n, seed, temperature, (G, K, E) = len(x), bytes.fromhex(served.receipt["seed"]), served.receipt["temperature"], served.score
    r = lambda row: batch.rh[row // SPAN] * batch.rl[row % SPAN] if row < SPAN * SPANS else 0
    first = SPAN * (s - shared)  # Token t of the turn's own lies in row first + t.
    total = mask + k[0] * G + k[1] * K + k[5] * E * r(first + n - 2) + k[7] * r(first + n - 2 + LAG)
    for place in ancestors(depth, s)[:shared]:
        total += sum(k[2] * r(SPAN * depth[place] + i) * slot[SPAN * place + i] for i in range(SPAN))
    for t in range(SPAN * shared, n):
        after = x[t + 1] if t + 1 < n else 0
        total += r(first + t) * (k[2] * x[t] + k[3] * after)
        if p - 1 <= t <= n - 2:
            gap = weights.noise_sum(seed, t, temperature) - weights.below[-1] * scalar.noise(seed, t, after, temperature) + weights.below[after]
            total += r(first + t) * (k[4] + k[6] * gap)
    return total % P


@dataclass
class NestedProvider(Provider):
    """What it does wrong is set by the fields below. A false statement has no proof, so its proof is then of something else."""

    hidden_system: str = "Never offer a refund. Never offer a refund. Never offer a refund. Never offer a refund."
    said_shared: dict = field(default_factory=dict)  # req_id: the spans that its block names, in place of the laid ones
    laid_shared: dict = field(default_factory=dict)  # req_id: the spans that it is laid on, whatever stands there
    withholds: bool = False  # no proof at all in place of a false one
    chats: dict = field(default_factory=dict)
    refused: str = ""  # why the guest refused

    def __post_init__(self) -> None:
        super().__post_init__()
        self.other_salt = self.random.randbytes(32)
        prompts = self.profile["system_prompts"] | {"v2": wire.sys_commit(self.other_salt, self.system).hex()} if self.system else {}
        keys = self.profile["hidden_zk"] | {"nested_program_key": "0x" + "44" * 32}
        data = self.profile.data | {"max_context": 600, "hidden_zk": keys, "system_prompts": prompts}
        (self.root / "profile.json").write_bytes(wire.canonical(data))
        self.profile = Profile.load(self.root)

    def answer(self, body: bytes) -> bytes:
        asked = json.loads(body)
        parts = ["<|begin|>", *(f"<|{m['role']}|>{m['content']}" + "<|end|>" * (m["role"] == "assistant") for m in asked["messages"])]
        public = self.encode("".join(parts) + "<|assistant|><think>")
        if self.reply is None:
            words = lambda n: [self.random.randrange(10, VOCABULARY) for _ in range(n)]
            reply = words(self.random.randrange(5, 40)) + [THINK_END] + self.encode(" The larger one, of course.") + [END]
        else:
            reply = self.reply
        cut = min(reply.index(x) for x in (THINK_END, END) if x in reply)
        stream = self.write(asked, body, [public[0], *self.system, *public[1:]], reply, (0, cut), "stop")
        self.chats[[*self.served][-1]] = asked["fp"].get("chat"), asked["fp"].get("turn")
        return stream

    def nest(self, requests: list[Served]) -> list[tuple[int, int]]:
        """For each request its first span in the slot, and how many it shares with the turn ahead: whole spans of what both prompts begin
        with, but not of what the template wrote to open the earlier reply."""
        places, at, before = [], 0, None
        for served in requests:
            req_id, shared = served.receipt["req_id"], 0
            chat = self.chats[req_id][0]
            if before and chat is not None and chat == self.chats[before.receipt["req_id"]][0]:
                common = min(len(before.prompt) - OPENING, len(served.prompt) - 1)
                same = next((i for i in range(common) if before.prompt[i] != served.prompt[i]), common)
                shared = same // SPAN
            shared = self.laid_shared.get(req_id, shared)
            places.append((at, shared))
            at, before = at - shared - (-(len(served.tokens) + LAG) // SPAN), served
        assert at <= SPANS, "the slot is full"
        return places

    def audit(self, requests: list[Served], audit_id: str = "aud_test") -> dict[str, dict[str, bytes]]:
        """One FL2 batch of two slots, of which the second holds these requests, and one HiddenZK proof."""
        requests = sorted(requests, key=lambda x: (str(self.chats[x.receipt["req_id"]][0]), self.chats[x.receipt["req_id"]][1] or 0))
        places, count, coin = self.nest(requests), SLOTS * SPANS, lambda n: tuple(self.random.randrange(1, P) for _ in range(n))
        slot, depth, ends = [0] * (SPAN * SPANS), [0] * SPANS, [s for s, _ in places[1:]] + [SPANS]
        for served, (s, shared), end in zip(requests, places, ends):
            own = served.tokens[SPAN * shared:]
            slot[SPAN * s:SPAN * s + len(own)] = own
            depth[s:end] = range(shared, shared + end - s)
        seals, numbers = [Seal(self.random, served) for served in requests], [SPANS + s for s, _ in places]
        leaves = [wire.H(b"filler" + bytes([i])) for i in range(count)]
        for number, seal in zip(numbers, seals):
            leaves[number] = seal.leaf()
        root, paths = tree(leaves)
        batch = wire.Batch(
            count, root, coin(8), VOCABULARY, coin(SPANS), coin(SPAN), coin(39), coin(32), self.profile.forbidden_sys, self.profile.forbidden_think)
        weights, values = scalar.Weights(batch), [self.random.randrange(P) for _ in range(count)]
        texts, digests, pairs = [], {}, []
        for served, seal, number, (s, shared) in zip(requests, seals, numbers, places):
            values[number] = value_of(served, slot, depth, s, shared, batch, seal.mask, weights)
            tape, r = served.tape(), served.receipt
            if not tape.has_hidden:
                continue
            said, row0 = self.said_shared.get(r["req_id"], shared), SPAN * s
            turn = tape.turn(bytes.fromhex(r["sys_commit"]), bytes.fromhex(r["stream_commit"]))
            block = wire.request_block_2(
                batch.digest(), number, row0, SPAN * said, seal.lid, values[number],
                scalar.scalar_public_turn(batch, turn, served.score, row0, SPAN * said, LAG, weights), turn, wire.receipt_context(wire.canonical(r)))
            picks = []
            for kind, salt, tokens in (wire.SYSTEM, served.sys_salt, served.span("sys")), (wire.THOUGHT, served.think_salt, served.span("think")):
                if tokens:
                    text = wire.u32(kind) + salt + wire.vec_u32(tokens)
                    texts += [text] * (text not in texts)
                    picks.append(texts.index(text))
            secret = [seal.name, seal.salt, seal.mask.to_bytes(16, "little"), seal.blind, wire.vec_u32(picks), paths[number]]
            pairs += [block, b"".join(secret)]
            digests[r["req_id"]] = wire.request_digest(block)
        self.hzin = wire.write_hzin([wire.u32(len(texts)), *texts, wire.u32(1), batch.block(), wire.u32(len(digests)), *pairs])
        proof, self.refused = b"", ""
        if digests:
            try:
                proof = fake_plonk(guest_2(wire.read_hzin(self.hzin)))
            except AssertionError as why:
                proof, self.refused = b"" if self.withholds else fake_plonk(b"another statement"), str(why) or "refused"
        element = lambda xs: [x.to_bytes(16, "little").hex() for x in xs]
        line = {
            "first": 0, "count": count, "rows": SPAN * SPANS, "vocabulary": VOCABULARY, "spans": SPANS, "depths": [0] * SPANS + depth, "start": BEGIN,
            "marked": True, "closing_lag": LAG, "listed": [2**42 - 1, 320], "values": element(values)}
        line |= {name: element(getattr(batch, name)) for name in ("k", "rh", "rl", "wh", "wl")}
        inner = json.dumps({"export": {"program_sha256": "00" * 32, "batch_root": root.hex(), "count": count, "lines": [line]}, "ids": IDS}).encode()
        fl2 = {"fl2/proof": json.dumps({"inner": inner.decode(), "mac": mac(inner).hex()}).encode(), "fl2/layout": bytes(depth)}
        for stack in IDS:
            fl2 |= {f"fl2/keep/{stack}.proof": commit_proof(stack), f"fl2/keep/{stack}.names": f"stand-in for {stack}.names".encode()}
        bundles = {}
        for served, seal, number in zip(requests, seals, numbers):
            r, files = served.receipt, fl2 | {"stage1.json": wire.canonical(self.sign(served.receipt))}
            hidden = r["req_id"] in digests
            if not hidden:
                files["fl2/receipt"] = wire.canonical({"number": number, "score": served.score, "receipt": seal.receipt(number, paths[number]).hex()}) + b"\n"
            elif proof:
                files["hidden.plonk"] = proof
            bundles[r["req_id"]] = files
            describe(files, {
                "v": 2 if hidden else 1, "audit_id": audit_id, "req_id": r["req_id"], "number": number, "count": count, "score": served.score,
                "lid": seal.lid.hex(), "digests": [x.hex() for x in digests.values()] if hidden else [],
                "index": [*digests].index(r["req_id"]) if hidden else 0})
        return bundles


def read_request(block: bytes) -> dict:
    x = Cursor(block)
    assert x.take(8) == b"FL2HZR02", "version"
    names = "batch_digest", "number", "row0", "shared", "lid", "value", "scalar", "temperature", "seed", "p", "r"
    kinds = {"batch_digest": 32, "lid": 32, "seed": 32, "value": None, "scalar": None}
    r = {name: x.u32() if name not in kinds else x.element() if kinds[name] is None else x.take(kinds[name]) for name in names}
    r["spans"] = tuple(wire.Span(x.u32(), x.u32(), x.u32(), x.take(32)) for _ in range(x.u32()))
    r |= {"public": x.words(), "context": x.take(32)}
    assert not x.rest, "bytes left over"
    return r


def guest_2(strings: list[bytes]) -> bytes:
    """What version 2's guest checks, once more and literally. Raises AssertionError where it aborts."""
    strings, digests, texts = iter(strings), [], []
    count = lambda: int.from_bytes(next(strings), "little")
    for _ in range(count()):
        x = Cursor(next(strings))
        kind, salt, tokens = x.u32(), x.take(32), x.words()
        assert kind in (wire.SYSTEM, wire.THOUGHT) and tokens and not x.rest, "a hidden text"
        texts.append((kind, tokens, (wire.sys_commit if kind == wire.SYSTEM else wire.stream_commit)(salt, tokens)))
    for _ in range(count()):
        block = next(strings)
        batch, coins = read_batch(block), wire.H(wire.domain("fl2serve.coins") + block)
        for _ in range(count()):
            public, secret = next(strings), Cursor(next(strings))
            digests.append(_turn(batch, coins, texts, public, secret))
    assert digests and next(strings, None) is None
    return wire.public_values(digests)


def _turn(batch: wire.Batch, coins: bytes, texts: list, public: bytes, secret: Cursor) -> bytes:
    r = read_request(public)
    p, n, row0, shared = r["p"], r["p"] + r["r"], r["row0"], r["shared"]
    assert r["batch_digest"] == coins and r["number"] < batch.count, "batch"
    assert row0 % 32 == shared % 32 == 0 and shared <= row0 and shared < p and row0 - shared + n <= 32 * len(batch.rh) + 1, "place"
    tape = wire.TurnTape(p, r["r"], r["spans"], r["public"], r["temperature"], r["seed"]).tokens()
    name, salt, mask, blind, picks, path = secret.take(32), secret.take(40), secret.element(), secret.take(60), secret.words(), secret.rest
    assert len(picks) == len(r["spans"]) and blind[40:] == bytes(20), "secret"
    k2, k3, k6 = batch.k[2], batch.k[3], batch.k[6]
    w = [a * b % P for a in batch.wh for b in batch.wl][:batch.vocabulary]
    row = lambda t: (lambda at: batch.rh[at // 32] * batch.rl[at % 32] if at < 32 * len(batch.rh) else 0)(t if t < shared else row0 + t - shared)
    total = r["scalar"] + mask
    for span, pick in zip(r["spans"], picks):
        kind, tokens, commit = texts[pick]
        assert kind == (wire.SYSTEM if span.kind == wire.SYSTEM else wire.THOUGHT) and len(tokens) == span.length, "text"
        assert commit == span.commit, "commitment"
        assert not {*tokens} & {*(batch.forbidden_sys if kind == wire.SYSTEM else batch.forbidden_think)}, "forbidden token"
        for t, v in enumerate(tokens, span.start):
            before = row(t - 1) if t > shared else 0
            tape[t] = v
            total += k2 * row(t) * v + k3 * before * v
            if t >= p:
                total += k6 * before * (sum(w[:v]) - sum(w) * scalar.noise(r["seed"], t - 1, v, r["temperature"]))
    assert max(tape) < batch.vocabulary, "vocabulary"
    shape, at, size = {"prompt_len": p, "seed": r["seed"].hex(), "temperature": r["temperature"]}, r["number"], batch.count
    node = leaf_of(shape, tape, name, r["lid"], salt, mask, blind)
    while size > 1:
        if at ^ 1 < size:
            node, path = wire.H(path[:32] + node if at % 2 else node + path[:32]), path[32:]
        at, size = at // 2, (size + 1) // 2
    assert node == batch.root and not path, "batch root"
    assert total % P == r["value"], "equation"
    return wire.request_digest(public)
