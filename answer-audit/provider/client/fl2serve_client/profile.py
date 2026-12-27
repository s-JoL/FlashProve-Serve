"""A model profile: everything the client fixes before it sends a request.

profile.json is public and its SHA-256 stands in every receipt. Beside it lie the files that it names by digest, so the
folder is all a client needs: tokenizer, chat template, and FL2's verifier key.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Any

from .tokens import Tokenizer
from .verdict import Unsettled
from .wire import VERSION_1, VERSION_2, ZERO32, H, domain, parse_json, sha256_hex, u32

KEYS = {
    "v", "id", "served_model", "vocabulary", "start_token", "tokenizer", "template", "tokens", "forbidden_sys",
    "forbidden_think", "max_context", "system_prompts", "temperatures", "fl2", "hidden_zk", "receipt_keys",
}


def folder_digest(folder: Path) -> str:
    """One digest for a verifier key: names, lengths and contents of its plain files, in order of their names."""
    files = sorted((path for path in folder.iterdir() if path.is_file() and not path.name.startswith(".")), key=lambda path: path.name)
    parts = [u32(len(files))]
    for path in files:
        name = path.name.encode()
        parts += [u32(len(name)), name, bytes.fromhex(sha256_hex(path.read_bytes()))]
    return H(domain("fl2serve.fl2key") + b"".join(parts)).hex()


@dataclass(frozen=True)
class Profile:
    folder: Path
    sha256: str
    data: dict[str, Any] = field(repr=False)

    @classmethod
    def load(cls, path: Path | str, expected_sha256: str | None = None) -> Profile:
        """Reads and checks a profile. Raises ValueError if it does not hold what a careful client needs."""
        path = Path(path)
        path = path / "profile.json" if path.is_dir() else path
        raw = path.read_bytes()
        profile = cls(path.parent, sha256_hex(raw), parse_json(raw))
        if expected_sha256 is not None and profile.sha256 != expected_sha256:
            raise ValueError("the profile differs from the pinned one")
        profile._check()
        return profile

    def __getitem__(self, key: str) -> Any:
        return self.data[key]

    @cached_property
    def tokenizer(self) -> Tokenizer:
        return Tokenizer.read(self.folder / self["tokenizer"]["file"], self["tokenizer"]["sha256"])

    @cached_property
    def renderer(self) -> Any:
        from .prompt import Renderer

        return Renderer(self)

    @property
    def id(self) -> str:
        return self["id"]

    @property
    def stops(self) -> frozenset[int]:
        return frozenset(self["tokens"]["stop"])

    @property
    def forbidden_sys(self) -> tuple[int, ...]:
        return tuple(self["forbidden_sys"])

    @property
    def forbidden_think(self) -> tuple[int, ...]:
        return tuple(self["forbidden_think"])

    @property
    def fl2_key_folder(self) -> Path:
        return self.folder / self["fl2"]["key"]

    def program_key(self, magic: bytes) -> str:
        """Of the guest that reads request blocks of this version."""
        name = {VERSION_1: "program_key", VERSION_2: "nested_program_key"}[magic]
        if name not in self["hidden_zk"]:
            raise Unsettled("program_unknown", f"the profile pins no hidden_zk.{name}")
        return self["hidden_zk"][name]

    def system_version(self, commitment: str) -> str | None:
        return next((name for name, value in self["system_prompts"].items() if value == commitment), None)

    def _check(self) -> None:
        data = self.data
        if not isinstance(data, dict) or data.get("v") != 1 or not KEYS <= data.keys():
            raise ValueError("the profile is no version 1 profile, or lacks fields")
        vocabulary = data["vocabulary"]
        for name in ("forbidden_sys", "forbidden_think"):
            _increasing(data[name], vocabulary, name)
        own, tokens = self.tokenizer, data["tokens"]
        stops, think_end = set(tokens["stop"]), set(tokens["think_end"])
        if not stops or not stops <= own.control.keys():
            raise ValueError("each stop token must be an added token of the tokenizer, and there must be one")
        if think_end != own.think_end():
            raise ValueError("the profile's end-of-thinking tokens are not those of the tokenizer")
        if missing := (own.required_forbidden_sys() | stops | think_end) - set(data["forbidden_sys"]):
            raise ValueError(f"forbidden_sys lacks control tokens {sorted(missing)}")
        if missing := (stops | think_end) - set(data["forbidden_think"]):
            raise ValueError(f"forbidden_think lacks tokens {sorted(missing)}")
        for value in (*data["system_prompts"].values(), *data["receipt_keys"].values()):
            if len(bytes.fromhex(value)) != 32 or value != value.lower() or bytes.fromhex(value) == ZERO32:
                raise ValueError("a commitment or key of the profile is malformed")


def _increasing(tokens: Sequence[int], vocabulary: int, name: str) -> None:
    fits = all(type(token) is int and 0 <= token < vocabulary for token in tokens)
    if not fits or any(a >= b for a, b in zip(tokens, tokens[1:])):
        raise ValueError(f"{name} must be strictly increasing tokens of the vocabulary")
