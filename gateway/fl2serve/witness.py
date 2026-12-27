"""The guest's input for one proof about many requests (PROTOCOL.md sections 3 and 4; for turns of nested chats section 11).

The public blocks come from the client's own package, so that both sides build them with the same code.
"""

from dataclasses import dataclass
from functools import partial
from types import SimpleNamespace

from .wire import context, pack, proof_digest, request_digest, u32, write_hzin


@dataclass(frozen=True)
class Opened:
    """FL2's receipt, which stays with the provider if a request hides anything."""

    number: int
    name: bytes
    lid: bytes
    salt: bytes
    mask: bytes
    blind: bytes
    path: bytes

    @classmethod
    def of(cls, raw):
        """0 | u32 number | name | lid | salt[40] mask[16] | blind[60] | path (FL2's spec/ENDS.md, section 2)."""
        if len(raw) < 185 or raw[0] or (len(raw) - 185) % 32:
            raise ValueError("this is no FL2 receipt")
        number = int.from_bytes(raw[1:5], "little")
        return cls(number, raw[5:37], raw[37:69], raw[69:109], raw[109:125], raw[125:185], raw[185:])


def tape_of(served):
    from fl2serve_client.wire import Tape

    r, tokens = served.signed, served.prompt + served.reply
    spans = [(r["sys_start"], r["sys_len"]), (r["think_start"], r["think_len"])]
    hidden = [[(t, tokens[t]) for t in range(start, start + length)] for start, length in spans]
    places = {t for span in hidden for t, _ in span}
    public = tuple(token for t, token in enumerate(tokens) if t not in places)
    tape = Tape(r["prompt_len"], r["reply_len"], *spans[0], *spans[1], public, r["temperature"], bytes.fromhex(r["seed"]))
    return tape, hidden


def build(batches, forbidden_sys, forbidden_think, nests=True):
    """batches: pairs of the verifier's export and [(Served, its FL2 line)]. Gives the statement's version, the .hzin file, the digests, and
    the 32 public bytes. A key that nests chats exports the depths of its requests, and all of them then take version 2. A provider whose
    profile has no key for that (`nests` is false) proves its requests flat with version 1, which only holds for those that share no rows.

    A provider that hands the guest a false statement wastes a proof, so the equation is tried here first.
    """
    from fl2serve_client.scalar import Weights
    from fl2serve_client.tools import read_export
    from fl2serve_client.wire import P

    sets, strings, digests = SimpleNamespace(forbidden_sys=tuple(forbidden_sys), forbidden_think=tuple(forbidden_think)), [], []
    groups, versions, texts = {}, set(), {}  # One FL2 batch has several blocks if its input lines have coins of their own.
    for export, members in batches:
        for served, line in members:
            opened = Opened.of(bytes.fromhex(line["receipt"]))
            facts = read_export(export, opened.number, sets, True)
            groups.setdefault(facts.batch.block(), []).append((served, line, opened, facts))
            versions.add(2 if nests and facts.depths is not None else 1)
            if not nests and facts.depths is not None and facts.shared(opened.number):
                raise ValueError("version 1 has no statement for a request that shares rows")
    if len(versions) != 1:
        raise ValueError("one proof is about requests of one version")
    order, pair = [], flat if versions == {1} else partial(nested, texts=texts)
    for block, members in groups.items():
        strings += [block, u32(len(members))]
        weights = Weights(members[0][3].batch)
        for served, line, opened, facts in members:
            scalar, hidden, own, secret = pair(served, line["score"], opened, facts, weights)
            if (scalar + hidden + int.from_bytes(opened.mask, "little") - facts.value(opened.number)) % P:
                raise ValueError("the client's equation does not hold for a request")
            strings += [own, secret]
            digests.append(request_digest(own))
            order.append(served.req_id)
    table = [u32(len(texts)), *texts] if versions == {2} else []
    return versions.pop(), write_hzin([*table, u32(len(groups)), *strings]), dict(zip(order, digests)), proof_digest(digests)


def flat(served, score, opened, facts, weights):
    """The public scalar, the hidden sum, and the two blocks of version 1."""
    from fl2serve_client.scalar import hidden_sum, scalar_public
    from fl2serve_client.wire import request_block

    (tape, hidden), number, receipt = tape_of(served), opened.number, served.signed
    row0, value = facts.row0(number), facts.value(number)
    scalar = scalar_public(facts.batch, tape, score, row0, facts.closing_lag, weights)
    commits = [bytes.fromhex(receipt[key]) for key in ("sys_commit", "stream_commit")]
    own = request_block(facts.batch.digest(), number, row0, opened.lid, value, scalar, tape, *commits, context(receipt))
    tokens = [pack(token for _, token in span) for span in hidden]
    salts = [salt if raw else bytes(32) for salt, raw in zip((served.sys_salt, served.think_salt), tokens)]
    secret = [opened.name, opened.salt, opened.mask, opened.blind, *salts, *(u32(len(raw) // 4) + raw for raw in tokens), opened.path]
    return scalar, hidden_sum(facts.batch, tape, sum(hidden, []), row0, weights), own, b"".join(secret)


def nested(served, score, opened, facts, weights, texts):
    """The same of version 2. How many rows the turn shares is what the verifier exports, as it is for the client.

    texts numbers the hidden texts of the whole proof: the guest hashes a system prompt once, however many turns begin with it.
    """
    from fl2serve_client.scalar import hidden_sum_turn, scalar_public_turn
    from fl2serve_client.wire import SYSTEM, THOUGHT, request_block_2

    (tape, hidden), number, receipt = tape_of(served), opened.number, served.signed
    row0, shared, value = facts.row0(number), facts.shared(number), facts.value(number)
    turn = tape.turn(*(bytes.fromhex(receipt[key]) for key in ("sys_commit", "stream_commit")))
    scalar = scalar_public_turn(facts.batch, turn, score, row0, shared, facts.closing_lag, weights)
    own = request_block_2(facts.batch.digest(), number, row0, shared, opened.lid, value, scalar, turn, context(receipt))
    picks = []
    for kind, salt, span in (SYSTEM, served.sys_salt, hidden[0]), (THOUGHT, served.think_salt, hidden[1]):
        if span:
            picks.append(texts.setdefault(u32(kind) + salt + u32(len(span)) + pack(token for _, token in span), len(texts)))
    secret = [opened.name, opened.salt, opened.mask, opened.blind, u32(len(picks), *picks), opened.path]
    return scalar, hidden_sum_turn(facts.batch, turn, sum(hidden, []), row0, shared, weights), own, b"".join(secret)
