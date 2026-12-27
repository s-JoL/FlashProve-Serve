"""A tiny provider for tests: own keys, made-up coins, random replies. It follows FL2's equation and PROTOCOL.md by the letter.

Its two "proofs" are MACs under a key that the fake verifiers share. The fake HiddenZK prover first runs `guest`, a plain
reading of what the guest checks, so that a false statement has no proof here either.
"""

from __future__ import annotations

import base64
import codecs
import hashlib
import hmac
import json
import random
import shutil
import tarfile
import io
from dataclasses import dataclass, field, replace
from pathlib import Path

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from fl2serve_client import scalar, wire
from fl2serve_client.profile import Profile, folder_digest
from fl2serve_client.receipt import DOMAIN
from fl2serve_client.record import fl2_temperature

TOY = Path(__file__).parent.parent / "toy_model"
MAC_KEY = b"fake tools of client/tests"
VOCABULARY, ROWS, LAG = 1248, 64, 4
END, BEGIN, USER, ASSISTANT, THINK, THINK_END = 2, 5, 6, 7, 8, 9
IDS = {"weights": "11" * 32, "safeguard": "22" * 32}


def mac(data: bytes) -> bytes:
    return hmac.digest(MAC_KEY, data, "sha512")


def commit_proof(stack: str, identity: str | None = None) -> bytes:
    inner = json.dumps({"ids": {stack: identity or IDS[stack]}})
    return json.dumps({"inner": inner, "mac": mac(inner.encode()).hex()}).encode()


def fake_plonk(public: bytes) -> bytes:
    return (mac(public) * 16)[:964]


@dataclass
class Served:
    """A request with all that only its provider knows."""

    receipt: dict
    prompt: list[int]
    reply: list[int]
    sys_salt: bytes
    think_salt: bytes
    score: list[int]

    @property
    def tokens(self) -> list[int]:
        return self.prompt + self.reply

    def span(self, kind: str) -> list[int]:
        start, length = self.receipt[f"{kind}_start"], self.receipt[f"{kind}_len"]
        return self.tokens[start:start + length]

    def tape(self) -> wire.Tape:
        r = self.receipt
        hidden = {*range(r["sys_start"], r["sys_start"] + r["sys_len"]), *range(r["think_start"], r["think_start"] + r["think_len"])}
        return wire.Tape(
            r["prompt_len"], r["reply_len"], r["sys_start"], r["sys_len"], r["think_start"], r["think_len"],
            tuple(x for i, x in enumerate(self.tokens) if i not in hidden), r["temperature"], bytes.fromhex(r["seed"]),
        )


def make_profile(folder: Path, signer: Ed25519PrivateKey, systems: dict[str, tuple[bytes, list[int]]], own: dict | None = None) -> Profile:
    folder.mkdir(parents=True)
    for name in ("tokenizer.json", "tokenizer_config.json"):
        shutil.copy(TOY / name, folder)
    (folder / "kit").mkdir()
    for name in ("proof.thin", "proof.seal", "ranges.thin", "ranges.seal", "guard.thin", "guard.seal"):
        (folder / "kit" / name).write_text(f"a stand-in for FL2's {name}\n")
    settings = json.loads((TOY / "tokenizer_config.json").read_text())
    control = list(range(10))
    profile = {
        "v": 1, "id": "fl2-toy", "served_model": "toy", "vocabulary": VOCABULARY, "start_token": BEGIN, "max_context": 61, "system_lengths": {name: len(value[1]) for name, value in systems.items()},
        "tokenizer": {"file": "tokenizer.json", "sha256": wire.sha256_hex((TOY / "tokenizer.json").read_bytes())},
        "template": {"file": "tokenizer_config.json", "sha256": wire.sha256_hex(settings["chat_template"].encode())},
        "tokens": {"stop": [END], "think_end": [THINK_END]}, "forbidden_sys": control, "forbidden_think": [END, THINK_END],
        "system_prompts": {name: wire.sys_commit(*value).hex() for name, value in systems.items()}, "temperatures": [0, 179, 256],
        "fl2": {"key": "kit", "key_digest": folder_digest(folder / "kit"), "commitments": IDS, "toy": True} | (own or {}),
        "hidden_zk": {"program_key": "0x" + "33" * 32},
        "receipt_keys": {"k1": signer.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()},
    }
    (folder / "profile.json").write_bytes(wire.canonical(profile))
    return Profile.load(folder)


@dataclass
class Provider:
    """What it serves can be bent with `twist`, a function on the receipt that is called before it is signed."""

    root: Path
    hidden_system: str = "Never offer a refund"
    reply: list[int] | None = None  # the whole reply; made at random if absent
    hide: tuple[int, int] | None = None  # which part of the reply it hides; the lawful one if absent
    twist: object = None
    twist_stream: object = None
    own: dict | None = None  # what the profile says of a class key: its own start_token and vocabulary
    seed: int = 0
    signer: Ed25519PrivateKey = field(default_factory=Ed25519PrivateKey.generate)
    hands: dict = field(default_factory=dict)
    served: dict = field(default_factory=dict)
    audits: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.random = random.Random(self.seed)
        self.sys_salt = self.random.randbytes(32)
        from tokenizers import Tokenizer

        tokenizer = Tokenizer.from_file(str(TOY / "tokenizer.json"))
        encode = (tokenizer.compile() if hasattr(tokenizer, "compile") else tokenizer).encode
        self.encode = lambda text: list(encode(text, add_special_tokens=False).ids)
        self.system = self.encode(self.hidden_system) if self.hidden_system else []
        self.profile = make_profile(self.root, self.signer, {"v1": (self.sys_salt, self.system)} if self.system else {}, self.own)
        self.start, self.vocabulary = (self.own or {}).get("start_token", BEGIN), (self.own or {}).get("vocabulary", VOCABULARY)
        self.pieces = self.profile.tokenizer.text_bytes

    # The HTTP side

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/hands":
            hand, seed = self.random.randbytes(16).hex(), self.random.randbytes(32)
            self.hands[hand] = seed
            return httpx.Response(200, json={"hand_id": hand, "server_seed_commit": wire.hand_commit(seed).hex()})
        if path == "/v1/chat/completions":
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Pieces(self.answer(request.content)))
        if path == "/v1/audits/challenge":
            wanted = [item["req_id"] for item in json.loads(request.content)["items"]]
            audit = "aud_" + self.random.randbytes(8).hex()
            self.audits[audit] = self.audit([self.served[x] for x in wanted], audit)
            return httpx.Response(202, json={"audit_id": audit, "state": "queued"})
        _, _, _, audit, *rest = path.split("/")
        if not rest:
            items = [{"req_id": x, "state": "ready"} for x in self.audits[audit]]
            return httpx.Response(200, json={"audit_id": audit, "state": "ready", "items": items})
        return httpx.Response(200, content=tar_of(self.audits[audit][request.url.params["req_id"]]))

    def answer(self, body: bytes) -> bytes:
        asked = json.loads(body)
        text = "<|begin|>" + "".join("<|user|>" + m["content"] for m in asked["messages"]) + "<|assistant|><think>"
        public = self.encode(text)
        limit = asked.get("max_tokens", 48)
        reply = self.reply if self.reply is not None else [self.random.randrange(10, VOCABULARY) for _ in range(limit)]
        closed = THINK_END in reply or END in reply
        cut = min((reply.index(x) for x in (THINK_END, END) if x in reply), default=len(reply)) if closed else len(reply)
        return self.write(asked, body, [public[0], *self.system, *public[1:]], reply, self.hide or (0, cut), "stop" if reply[-1] == END else "length")

    def write(self, asked: dict, body: bytes, prompt: list[int], reply: list[int], hide: tuple[int, int], finish: str) -> bytes:
        hidden, visible = reply[slice(*hide)], [*reply[:hide[0]], *reply[hide[1]:]]
        think = len(hidden)
        nonce, server_seed = bytes.fromhex(asked["fp"]["client_nonce"]), self.hands.pop(asked["fp"]["hand_id"])
        request_sha = hashlib.sha256(body).digest()
        think_salt = self.random.randbytes(32)
        zero = wire.ZERO32.hex()
        receipt = {
            "v": 1, "req_id": self.random.randbytes(16).hex(), "created": 1766500000, "key_id": "k1", "model": self.profile.id,
            "profile_sha256": self.profile.sha256, "request_sha256": request_sha.hex(), "client_nonce": nonce.hex(),
            "server_seed": server_seed.hex(), "server_seed_commit": wire.hand_commit(server_seed).hex(),
            "seed": wire.derive_seed(server_seed, nonce, request_sha).hex(), "temperature": fl2_temperature(asked["temperature"]),
            "prompt_len": len(prompt), "sys_start": 1 if self.system else 0, "sys_len": len(self.system),
            "sys_commit": wire.sys_commit(self.sys_salt, self.system).hex() if self.system else zero,
            "reply_len": len(reply), "think_start": len(prompt) + hide[0] if think else 0, "think_len": think,
            "stream_commit": wire.stream_commit(think_salt, hidden).hex() if think else zero,
            "visible_commit": wire.visible_commit(visible).hex(), "framing": "bytes-v1", "finish_reason": finish,
            "usage": {
                "prompt_public": len(prompt) - len(self.system), "hidden_system": len(self.system), "hidden_reasoning": think,
                "visible": len(visible), "cached": 0, "total": len(prompt) + len(reply),
            },
        }
        self.served[receipt["req_id"]] = Served(dict(receipt), prompt, reply, self.sys_salt, think_salt, [0, 0, 0])
        if self.twist:
            self.twist(receipt)
        stream = self.stream(visible, finish, self.sign(receipt))
        return self.twist_stream(stream) if self.twist_stream else stream

    def sign(self, receipt: dict) -> dict:
        unsigned = {key: value for key, value in receipt.items() if key != "sig"}
        return unsigned | {"sig": self.signer.sign(DOMAIN + wire.canonical(unsigned)).hex()}

    def stream(self, visible: list[int], finish: str, receipt: dict) -> bytes:
        decoder, events, dead = codecs.getincrementaldecoder("utf-8")(), [], b""
        chunk = lambda choices, **more: {"id": "chatcmpl-" + receipt["req_id"], "object": "chat.completion.chunk", "choices": choices} | more
        for token in visible:
            piece = self.pieces.get(token)
            try:
                text = decoder.decode(piece) if piece and not dead else ""
                dead += piece if piece and dead else b""
            except UnicodeDecodeError as why:  # From here on nothing can be sent as text.
                text, dead = why.object[:why.start].decode(), why.object[why.start:]
            frame = len(piece) if piece else -(token + 1)
            events.append(chunk([{"index": 0, "delta": {"content": text}, "finish_reason": None}], fp={"b": [frame]}))
        events.append(chunk([{"index": 0, "delta": {}, "finish_reason": finish}]))
        left = dead or decoder.getstate()[0]
        events.append(chunk([], usage=receipt["usage"], fp={"x": base64.b64encode(left).decode()} if left else {}, fp_receipt=receipt))
        return b"".join(b"data: " + json.dumps(event).encode() + b"\n\n" for event in events) + b"data: [DONE]\n\n"

    # The audit side

    def batch(self, count: int) -> wire.Batch:
        coin = lambda: self.random.randrange(1, wire.P)
        coins = lambda n: tuple(coin() for _ in range(n))
        return wire.Batch(count, bytes(32), coins(8), self.vocabulary, coins(ROWS // 32), coins(32), coins(-(-self.vocabulary // 32)), coins(32),
                          self.profile.forbidden_sys, self.profile.forbidden_think)

    def audit(self, requests: list[Served], audit_id: str = "aud_test") -> dict[str, dict[str, bytes]]:
        """One FL2 batch and one HiddenZK proof for all of them. Gives each request's bundle as files by name."""
        requests = [replace(x, prompt=[self.start, *x.prompt[1:]]) for x in requests]
        count = max(4, len(requests))
        batch = self.batch(count)
        secrets = [Seal(self.random, served) for served in requests]
        leaves = [seal.leaf() for seal in secrets] + [wire.H(b"filler" + bytes([i])) for i in range(count - len(requests))]
        root, paths = tree(leaves)
        batch = wire.Batch(count, root, *[getattr(batch, x) for x in ("k", "vocabulary", "rh", "rl", "wh", "wl", "forbidden_sys", "forbidden_think")])
        weights, values = scalar.Weights(batch), [self.random.randrange(wire.P) for _ in range(count)]
        hidden = [bool(x.receipt["sys_len"] or x.receipt["think_len"]) for x in requests]
        blocks, digests = {}, []
        strings: list[bytes] = [wire.u32(1), batch.block(), wire.u32(sum(hidden))]
        for i, (served, seal) in enumerate(zip(requests, secrets)):
            tape, r = served.tape(), served.receipt
            public = scalar.scalar_public(batch, tape, served.score, 0, LAG, weights)
            tokens = [(t, x) for t, (x, seen) in enumerate(zip(served.tokens, tape.tokens())) if seen is None]
            values[i] = (public + scalar.hidden_sum(batch, tape, tokens, 0, weights) + seal.mask) % wire.P
            if hidden[i]:
                blocks[i] = wire.request_block(
                    batch.digest(), i, 0, seal.lid, values[i], public, tape, bytes.fromhex(r["sys_commit"]),
                    bytes.fromhex(r["stream_commit"]), wire.receipt_context(wire.canonical(r)))
                digests.append(wire.request_digest(blocks[i]))
                strings += [blocks[i], seal.secret_block(paths[i])]
        self.hzin = wire.write_hzin(strings)
        proof = fake_plonk(guest(strings)) if any(hidden) else b""
        element = lambda xs: [x.to_bytes(16, "little").hex() for x in xs]
        export = {"program_sha256": "00" * 32, "batch_root": root.hex(), "count": count, "lines": [{
            "first": 0, "count": count, "rows": ROWS, "vocabulary": self.vocabulary, "spans": 1, "start": self.start, "marked": True, "closing_lag": LAG,
            "listed": [2**42 - 1, 320], "k": element(batch.k), "rh": element(batch.rh), "rl": element(batch.rl),
            "wh": element(batch.wh), "wl": element(batch.wl), "values": element(values)}]}
        inner = json.dumps({"export": export, "ids": IDS}).encode()
        fl2 = {"fl2/proof": json.dumps({"inner": inner.decode(), "mac": mac(inner).hex()}).encode()}
        for stack in IDS:
            fl2 |= {f"fl2/keep/{stack}.proof": commit_proof(stack), f"fl2/keep/{stack}.names": f"stand-in for {stack}.names".encode()}
        bundles = {}
        for i, (served, seal) in enumerate(zip(requests, secrets)):
            files = fl2 | {"stage1.json": wire.canonical(self.sign(served.receipt))}
            if hidden[i]:
                files["hidden.plonk"] = proof
            else:
                line = {"number": i, "score": served.score, "receipt": seal.receipt(i, paths[i]).hex()}
                files["fl2/receipt"] = wire.canonical(line) + b"\n"
            bundles[served.receipt["req_id"]] = files
            describe(files, {
                "v": 1, "audit_id": audit_id, "req_id": served.receipt["req_id"], "number": i, "count": count, "score": served.score,
                "lid": seal.lid.hex(), "digests": [x.hex() for x in digests] if hidden[i] else [], "index": sum(hidden[:i]) if hidden[i] else 0})
        return bundles


def move_one(receipt):
    receipt["think_len"] -= 1
    receipt["usage"]["hidden_reasoning"] -= 1
    receipt["usage"]["visible"] += 1


class Pieces(httpx.SyncByteStream):
    """Cuts a body at odd places, as networks do."""

    def __init__(self, data: bytes) -> None:
        self.data = data

    def __iter__(self):
        yield from (self.data[i:i + 77] for i in range(0, len(self.data), 77))


def describe(files: dict[str, bytes], head: dict) -> None:
    files["bundle.json"] = wire.canonical(head | {"files": {k: wire.sha256_hex(v) for k, v in files.items() if k != "bundle.json"}})


def lay(files: dict[str, bytes], folder: Path) -> Path:
    for name, data in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)
    return folder


def tar_of(files: dict[str, bytes]) -> bytes:
    with tarfile.open(fileobj=(out := io.BytesIO()), mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name, data in sorted(files.items()):
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            tar.addfile(entry, io.BytesIO(data))
    return out.getvalue()


class Seal:
    """FL2's commitment to one request, and what opens it."""

    def __init__(self, source: random.Random, served: Served) -> None:
        self.served, self.mask = served, source.randrange(wire.P)
        self.name, self.lid, self.salt = source.randbytes(32), source.randbytes(32), source.randbytes(40)
        self.blind = source.randbytes(40) + bytes(20)

    def leaf(self) -> bytes:
        return leaf_of(self.served.receipt, self.served.tokens, self.name, self.lid, self.salt, self.mask, self.blind)

    def receipt(self, number: int, path: bytes) -> bytes:
        return b"\0" + wire.u32(number) + self.name + self.lid + self.salt + self.mask.to_bytes(16, "little") + self.blind + path

    def secret_block(self, path: bytes) -> bytes:
        s = self.served
        return b"".join((self.name, self.salt, self.mask.to_bytes(16, "little"), self.blind, s.sys_salt, s.think_salt,
                         wire.vec_u32(s.span("sys")), wire.vec_u32(s.span("think")), path))


def leaf_of(r: dict, tokens: list[int], name: bytes, lid: bytes, salt: bytes, mask: int, blind: bytes) -> bytes:
    p = r["prompt_len"]
    text = salt + mask.to_bytes(16, "little") + wire.FH(blind, 23) + wire.u32(p + 9) + bytes.fromhex(r["seed"])
    text += wire.u32(r["temperature"], *tokens[:p], len(tokens) - p, *tokens[p:])
    return wire.FH(wire.FH(text, 6) + name + lid, 22)


def tree(leaves: list[bytes]) -> tuple[bytes, list[bytes]]:
    paths, places, level = [b""] * len(leaves), list(range(len(leaves))), leaves
    while len(level) > 1:
        for i, at in enumerate(places):
            if at ^ 1 < len(level):
                paths[i] += level[at ^ 1]
            places[i] = at // 2
        level = [wire.H(level[i] + level[i + 1]) if i + 1 < len(level) else level[i] for i in range(0, len(level), 2)]
    return level[0], paths


def guest(strings: list[bytes]) -> bytes:
    """PROTOCOL.md section 5 in Python. Raises AssertionError where the guest aborts."""
    strings, digests = iter(strings), []
    for _ in range(int.from_bytes(next(strings), "little")):
        block = next(strings)
        batch, batch_digest = read_batch(block), wire.H(wire.domain("fl2serve.coins") + block)
        weights = scalar.Weights(batch)
        for _ in range(int.from_bytes(next(strings), "little")):
            public, secret = next(strings), Cursor(next(strings))
            x = Cursor(public)
            assert x.take(8) == b"FL2HZR01" and x.take(32) == batch_digest
            number, row0, lid, value, told = x.u32(), x.u32(), x.take(32), x.element(), x.element()
            temperature, seed = x.u32(), x.take(32)
            p, r, sys_start, sys_len, think_start, think_len = (x.u32() for _ in range(6))
            tokens, commits, _context = x.words(), (x.take(32), x.take(32)), x.take(32)
            assert not x.rest and number < batch.count
            tape = wire.Tape(p, r, sys_start, sys_len, think_start, think_len, tokens, temperature, seed)
            name, salt, mask, blind, sys_salt, think_salt = (secret.take(n) for n in (32, 40, 16, 60, 32, 32))
            system, think, path = secret.words(), secret.words(), secret.rest
            assert (len(system), len(think)) == (sys_len, think_len)
            assert commits[0] == (wire.sys_commit(sys_salt, system) if system else wire.ZERO32), "system commitment"
            assert commits[1] == (wire.stream_commit(think_salt, think) if think else wire.ZERO32), "stream commitment"
            assert not set(system) & set(batch.forbidden_sys) and not set(think) & set(batch.forbidden_think), "forbidden token"
            hidden = iter((*system, *think))
            whole = [next(hidden) if token is None else token for token in tape.tokens()]
            assert max(whole) < batch.vocabulary and blind[40:] == bytes(20)
            shape = {"prompt_len": p, "seed": seed.hex(), "temperature": temperature}
            node, m = leaf_of(shape, whole, name, lid, salt, int.from_bytes(mask, "little"), blind), batch.count
            while m > 1:
                if number ^ 1 < m:
                    node, path = wire.H(path[:32] + node if number % 2 else node + path[:32]), path[32:]
                number, m = number // 2, (m + 1) // 2
            assert node == batch.root and not path, "batch root"
            pairs = [(t, whole[t]) for t, token in enumerate(tape.tokens()) if token is None]
            told += scalar.hidden_sum(batch, tape, pairs, row0, weights) + int.from_bytes(mask, "little")
            assert told % wire.P == value, "equation"
            digests.append(wire.request_digest(public))
    assert next(strings, None) is None
    return wire.public_values(digests)


def read_batch(block: bytes) -> wire.Batch:
    x = Cursor(block)
    assert x.take(8) == b"FL2HZB01"
    count, root, k2, k3, k6, vocabulary = x.u32(), x.take(32), x.element(), x.element(), x.element(), x.u32()
    lists = [x.elements() for _ in range(4)]
    batch = wire.Batch(count, root, (0, 0, k2, k3, 0, 0, k6, 0), vocabulary, *lists, x.words(), x.words())
    assert not x.rest and batch.block() == block
    return batch


class Cursor:
    def __init__(self, data: bytes) -> None:
        self.rest = data

    def take(self, n: int) -> bytes:
        assert len(self.rest) >= n
        taken, self.rest = self.rest[:n], self.rest[n:]
        return taken

    def u32(self) -> int:
        return int.from_bytes(self.take(4), "little")

    def element(self) -> int:
        value = int.from_bytes(self.take(16), "little")
        assert value < wire.P
        return value

    def elements(self) -> tuple[int, ...]:
        return tuple(self.element() for _ in range(self.u32()))

    def words(self) -> tuple[int, ...]:
        return tuple(self.u32() for _ in range(self.u32()))


