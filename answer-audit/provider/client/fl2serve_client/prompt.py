"""Renders the pinned chat template on this machine. The hidden system prompt is a gap: its length is all we learn."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from .wire import parse_json, sha256_hex

if TYPE_CHECKING:
    from .profile import Profile


def _names(profile: Profile) -> dict[str, str]:
    """The marks that templates print by name. The start token is pinned; the others stand in the model's own settings."""
    settings = profile.folder / "tokenizer_config.json"
    found = parse_json(settings.read_bytes()) if settings.is_file() else {}
    named = {key: found.get(key) for key in ("eos_token", "pad_token", "unk_token")}
    names = {key: value["content"] if isinstance(value, dict) else value for key, value in named.items() if value}
    return names | {"bos_token": profile.tokenizer.control[profile["start_token"]]}


class Renderer:
    def __init__(self, profile: Profile) -> None:
        from jinja2.sandbox import ImmutableSandboxedEnvironment
        from tokenizers import Tokenizer

        pin = profile["template"]
        raw = (profile.folder / pin["file"]).read_bytes()
        template = parse_json(raw)["chat_template"].encode() if pin["file"].endswith(".json") else raw
        if sha256_hex(template) != pin["sha256"]:
            raise ValueError("the chat template differs from the pinned SHA-256")

        def refuse(message: str) -> None:
            raise ValueError(message)

        # The same settings as transformers' own renderer.
        environment = ImmutableSandboxedEnvironment(trim_blocks=True, lstrip_blocks=True, extensions=["jinja2.ext.loopcontrols"])
        environment.globals["raise_exception"] = refuse
        environment.filters["tojson"] = lambda value, **more: json.dumps(value, ensure_ascii=False, **more)
        self._template = environment.from_string(template.decode())
        self._names, self._start = _names(profile), profile["start_token"]
        tokenizer = Tokenizer.from_str(profile.tokenizer.path.read_text(encoding="utf-8"))
        self._encode = (tokenizer.compile() if hasattr(tokenizer, "compile") else tokenizer).encode  # tokenizers 1 and 0.x

    def text(self, messages: Sequence[dict[str, Any]], **options: Any) -> str:
        return self._template.render(messages=messages, add_generation_prompt=True, **self._names, **options)

    def public_tokens(self, messages: Sequence[dict[str, Any]], **options: Any) -> tuple[int, ...]:
        """All prompt tokens but the provider's hidden ones, which lie right behind the first token."""
        tokens = tuple(self._encode(self.text(messages, **options), add_special_tokens=False).ids)
        if not tokens or tokens[0] != self._start:
            raise ValueError("the rendered prompt does not begin with the model's start token")
        return tokens
