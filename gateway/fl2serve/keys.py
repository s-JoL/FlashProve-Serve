"""Signing keys with rotation, seed hands, and stage-1 receipts (PROTOCOL.md section 7)."""

import hmac
import os
import re
import time
from hashlib import blake2b, sha256
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat, load_pem_private_key

from .wire import canonical, commit, seed_commit, visible_commit

DOMAIN = b"fl2serve.stage1\0"


def private_file(path, data):
    """Writes a new file that only this account can read, whole or not at all. An older file of that name stays."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    part = path.with_name(f".{path.name}.{os.getpid()}.{os.urandom(4).hex()}")
    with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
    try:
        os.link(part, path)
    except FileExistsError:
        pass
    finally:
        part.unlink()
    return path.read_bytes()


class Keys:
    """state/keys holds one PEM file a key. The newest signs; the older ones stay in the profile for receipts of the past."""

    def __init__(self, folder):
        self.folder, self.seen = Path(folder), None
        if not self.files():
            self.rotate()
        self.refresh()

    def files(self):
        return sorted(self.folder.glob("*.pem"))

    def rotate(self):
        key = Ed25519PrivateKey.generate()
        name = f"{time.time_ns():020d}.pem"
        private_file(self.folder / name, key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
        return self.identity(key)[0]

    @staticmethod
    def identity(key):
        public = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        return sha256(public).hexdigest()[:16], public.hex()

    def refresh(self):
        """Takes up keys that another process made. Whether there were any."""
        if (files := self.files()) == self.seen:
            return False
        self.seen = files
        loaded = [load_pem_private_key(path.read_bytes(), None) for path in files]
        self.key, (self.key_id, _) = loaded[-1], self.identity(loaded[-1])
        self.public = dict(map(self.identity, loaded))
        return True

    def sign(self, receipt):
        """The signed receipt's bytes."""
        return canonical(receipt | {"sig": self.key.sign(DOMAIN + canonical(receipt)).hex()})


class HandError(Exception):
    pass


class Hands:
    """Seeds that the provider is bound to before it sees a request. The number itself names the seed, so that any worker
    can serve it and unused ones need no memory. The store takes note of used ones."""

    def __init__(self, path, life):
        self.secret, self.life = private_file(Path(path), os.urandom(32)), life

    def derive(self, kind, text):
        return blake2b(text.encode(), key=self.secret, digest_size=32, person=kind).digest()

    def make(self):
        text = f"{os.urandom(16).hex()}{int(time.time()) + self.life:010x}"
        return text + self.derive(b"mac", text).hex()[:32], self.derive(b"seed", text)

    def offer(self):
        hand, seed = self.make()
        return {"hand_id": hand, "server_seed_commit": seed_commit(seed).hex(), "expires": int(hand[32:42], 16)}

    def open(self, hand):
        """The seed of a hand, and when it expires."""
        if not re.fullmatch("[0-9a-f]{74}", hand):
            raise HandError("the hand is malformed")
        text, mac = hand[:42], hand[42:]
        if not hmac.compare_digest(mac, self.derive(b"mac", text).hex()[:32]):
            raise HandError("this service did not give out this hand")
        if (expires := int(text[32:], 16)) < time.time():
            raise HandError("the hand has expired")
        return self.derive(b"seed", text), expires


def receipt_of(reply, request, profile_sha256, key_id, finish, cached, think_salt):
    """The receipt without its signature. request is a chat.Request whose seed is fixed."""
    ahead, hidden, visible = reply.spans()
    prompt, system = len(request.prompt), request.system
    system_length = len(system.tokens) if system else 0
    return {
        "v": 1,
        "req_id": request.req_id,
        "created": request.created,
        "key_id": key_id,
        "model": request.model,
        "profile_sha256": profile_sha256,
        "request_sha256": request.sha256.hex(),
        "client_nonce": request.nonce.hex(),
        "server_seed": request.server_seed.hex(),
        "server_seed_commit": seed_commit(request.server_seed).hex(),
        "seed": request.seed.hex(),
        "temperature": request.temperature,
        "prompt_len": prompt,
        "sys_start": 1 if system else 0,
        "sys_len": system_length,
        "sys_commit": system.commit.hex() if system else bytes(32).hex(),
        "reply_len": len(reply.tokens),
        "think_start": prompt + len(ahead) if hidden else 0,
        "think_len": len(hidden),
        "stream_commit": commit("think", think_salt, hidden).hex(),
        "visible_commit": visible_commit(ahead + visible).hex(),
        "framing": "bytes-v1" if reply.framed else "unsupported",
        "finish_reason": finish,
        "usage": {
            "prompt_public": prompt - system_length,
            "hidden_system": system_length,
            "hidden_reasoning": len(hidden),
            "visible": len(ahead) + len(visible),
            "cached": min(cached, prompt),
            "total": prompt + len(reply.tokens),
        },
    }

