"""A second reading of hidden-zk/PROTOCOL.md for the tests. It shares no code with the gateway."""

import base64
import hashlib
import json
import struct

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


def digest(name, data):
    return hashlib.blake2b(name.ljust(16, "\0").encode() + data).digest()[:32]


def listed(tokens):
    return struct.pack("<I", len(tokens)) + b"".join(struct.pack("<I", t) for t in tokens)


def vocabulary(folder):
    """Bytes to token, for text tokens alone."""
    document = json.loads((folder / "tokenizer.json").read_text())
    added = {x["id"] for x in document["added_tokens"]}
    plain = [*range(ord("!"), ord("~") + 1), *range(ord("¡"), ord("¬") + 1), *range(ord("®"), ord("ÿ") + 1)]
    letters, extra = {chr(b): b for b in plain}, 0
    for b in range(256):
        if b not in plain:
            letters[chr(256 + extra)] = b
            extra += 1
    return {bytes(letters[c] for c in piece): t for piece, t in document["model"]["vocab"].items() if t not in added}


class Stream:
    """The events of one answer, or a whole answer that wasn't streamed."""

    def __init__(self, raw):
        self.raw, self.comments, self.chunks, self.errors, self.done = raw, 0, [], [], False
        if raw[:1] == b"{":
            whole = json.loads(raw)
            message = whole["choices"][0]
            self.chunks = [{"choices": [{"delta": message["message"], "finish_reason": message["finish_reason"]}]}, whole | {"choices": []}]
            self.done = True
        else:
            assert raw.endswith(b"\n\n")
            for event in raw.decode().split("\n\n")[:-1]:
                if event.startswith(":"):
                    self.comments += 1
                    continue
                assert event.startswith("data: ") and "\n" not in event and not self.done
                if event == "data: [DONE]":
                    self.done = True
                elif "error" in (chunk := json.loads(event[6:])):
                    self.errors.append(chunk["error"])
                else:
                    self.chunks.append(chunk)
        self.last = self.chunks[-1]
        self.receipt, self.usage = self.last.get("fp_receipt"), self.last.get("usage")
        choices = [c for chunk in self.chunks for c in chunk["choices"]]
        self.text = "".join(c["delta"].get("content") or "" for c in choices)
        self.finish = [c["finish_reason"] for c in choices if c["finish_reason"]]
        self.frames = [n for chunk in self.chunks for n in chunk.get("fp", {}).get("b", [])]
        self.rest = b"".join(base64.b64decode(chunk.get("fp", {}).get("x", "")) for chunk in self.chunks)

    def tokens(self, words):
        """The public reply tokens, from bytes and lengths alone."""
        data, at, found = self.text.encode() + self.rest, 0, []
        for n in self.frames:
            if n < 0:
                found.append(-n - 1)
            else:
                found.append(words[data[at : at + n]])
                at += n
        assert at == len(data)
        return found


def check_receipt(receipt, profile, body, nonce, offered):
    """Everything of a receipt that a client can check without its tokens. Gives the signed bytes."""
    unsigned = {k: v for k, v in receipt.items() if k != "sig"}
    data = json.dumps(unsigned, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(profile["receipt_keys"][receipt["key_id"]])).verify(
        bytes.fromhex(receipt["sig"]), b"fl2serve.stage1\0" + data
    )
    request, server = hashlib.sha256(body).digest(), bytes.fromhex(receipt["server_seed"])
    assert receipt["v"] == 1 and receipt["model"] == profile["id"]
    assert receipt["request_sha256"] == request.hex() and receipt["client_nonce"] == nonce
    assert receipt["server_seed_commit"] == offered == digest("fl2serve.hand", server).hex()
    assert receipt["seed"] == digest("fl2serve.seed", server + bytes.fromhex(nonce) + request).hex()
    usage, p, r = receipt["usage"], receipt["prompt_len"], receipt["reply_len"]
    assert usage["prompt_public"] == p - receipt["sys_len"] and usage["hidden_system"] == receipt["sys_len"]
    assert usage["hidden_reasoning"] == receipt["think_len"] and usage["visible"] == r - receipt["think_len"]
    assert usage["total"] == p + r == sum(usage[k] for k in ("prompt_public", "hidden_system", "hidden_reasoning", "visible"))
    assert 0 <= usage["cached"] <= p and set(usage) == {"prompt_public", "hidden_system", "hidden_reasoning", "visible", "cached", "total"}
    return data


def commitment(kind, salt, tokens):
    return digest("fl2serve." + kind, salt + listed(tokens)).hex() if tokens else "00" * 32


def visible(tokens):
    return digest("fl2serve.visible", listed(tokens)).hex()
