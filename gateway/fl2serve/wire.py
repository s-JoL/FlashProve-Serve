"""Hashes, commitments and canonical JSON of hidden-zk/PROTOCOL.md."""

import json
import struct
import sys
from array import array
from hashlib import blake2b, sha256

ZERO32 = bytes(32)
MAX_TEMPERATURE = 320

assert sys.byteorder == "little" and array("I").itemsize == 4


def h(domain, *parts):
    """The first 32 bytes of plain BLAKE2b-512, behind a domain of 16 bytes."""
    state = blake2b(domain.encode().ljust(16, b"\0"))
    for part in parts:
        state.update(part)
    return state.digest()[:32]


def u32(*numbers):
    return struct.pack(f"<{len(numbers)}I", *numbers)


def pack(tokens):
    return array("I", tokens).tobytes()


def unpack(raw):
    return array("I", raw).tolist()


def common(one, other):
    """How many tokens two lists begin with alike."""
    return next((i for i, (a, b) in enumerate(zip(one, other)) if a != b), min(len(one), len(other)))


def commit(kind, salt, tokens):
    """sys_commit ("system") and stream_commit ("think"). An absent span has the zero commitment."""
    return h("fl2serve." + kind, salt, u32(len(tokens)), pack(tokens)) if tokens else ZERO32


def visible_commit(tokens):
    return h("fl2serve.visible", u32(len(tokens)), pack(tokens))


def seed_commit(server_seed):
    return h("fl2serve.hand", server_seed)


def derive_seed(server_seed, client_nonce, request_sha256):
    return h("fl2serve.seed", server_seed, client_nonce, request_sha256)


def context(receipt):
    return h("fl2serve.context", unsigned(receipt))


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode()


def unsigned(receipt):
    return canonical({key: value for key, value in receipt.items() if key != "sig"})


def sha256_hex(data):
    return sha256(data).hexdigest()


def request_digest(block):
    return h("fl2serve.request", block)


def proof_digest(digests):
    """The 32 bytes that the guest commits for one proof of many requests."""
    return h("fl2serve.proof", u32(len(digests)), *digests)


def read_hzin(data):
    """The byte strings of a guest input file (.hzin)."""
    strings, at = [], 0
    while at < len(data):
        size = int.from_bytes(data[at : at + 4], "little")
        if at + 4 + size > len(data):
            raise ValueError("the input file is cut")
        strings.append(data[at + 4 : at + 4 + size])
        at += 4 + size
    return strings


def write_hzin(strings):
    return b"".join(u32(len(s)) + s for s in strings)
