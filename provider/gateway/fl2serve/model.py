"""A model folder's tokenizer, chat template and token classes."""

import json
from pathlib import Path

from jinja2 import TemplateError
from jinja2.ext import loopcontrols
from jinja2.sandbox import ImmutableSandboxedEnvironment
from tokenizers import Tokenizer

from .wire import common, sha256_hex


def byte_alphabet():
    """The characters that ByteLevel tokenizers write for the 256 bytes."""
    printable = {*range(0x21, 0x7F), *range(0xA1, 0xAD), *range(0xAE, 0x100)}
    rest = [byte for byte in range(256) if byte not in printable]
    return {chr(byte): byte for byte in printable} | {chr(256 + i): byte for i, byte in enumerate(rest)}


def template_error(message):
    raise TemplateError(message)


class Model:
    def __init__(self, config):
        folder = Path(config.folder)
        raw = (folder / "tokenizer.json").read_bytes()
        settings = json.loads((folder / "tokenizer_config.json").read_text())
        shape = json.loads((folder / "config.json").read_text())
        document = json.loads(raw)
        if document["model"]["type"] != "BPE" or document["decoder"]["type"] != "ByteLevel":
            raise ValueError("only ByteLevel BPE tokenizers give each token its exact bytes")
        self.id, self.config = config.id, config
        self.vocabulary = shape["vocab_size"]
        self.tokenizer_sha256 = sha256_hex(raw)
        tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tokenizer = tokenizer.compile() if hasattr(tokenizer, "compile") else tokenizer  # since tokenizers 1.0

        # Added tokens (roles, turns, tools, thinking) are control tokens: named by number in fp.b, and never text.
        self.added = {token["content"]: token["id"] for token in document["added_tokens"]}
        self.pieces = [None] * max(self.vocabulary, 1 + max(self.added.values()))
        alphabet, control = byte_alphabet(), {*self.added.values()}
        for piece, token in document["model"]["vocab"].items():
            if token not in control:
                self.pieces[token] = bytes(alphabet[symbol] for symbol in piece)

        def named(key):
            name = settings.get(key)
            return name["content"] if isinstance(name, dict) else name

        self.bos = self.added[named("bos_token")]
        generation = folder / "generation_config.json"
        ends = (json.loads(generation.read_text()) if generation.exists() else shape).get("eos_token_id", [])
        ends = {*(ends if isinstance(ends, list) else [ends]), self.added[named("eos_token")]}
        self.stops = sorted(ends | {self.added[name] for name in config.stops})
        self.opens, self.closes = (self.added[name] for name in config.think)
        self.forbidden_think = sorted({self.closes, *self.stops})
        self.forbidden_sys = sorted(control)

        jinja = folder / "chat_template.jinja"
        self.template_file = jinja.name if jinja.exists() else "tokenizer_config.json"
        text = jinja.read_text() if jinja.exists() else settings["chat_template"]
        self.template_sha256 = sha256_hex(text.encode())
        environment = ImmutableSandboxedEnvironment(trim_blocks=True, lstrip_blocks=True, extensions=[loopcontrols])
        environment.globals["raise_exception"] = template_error
        environment.filters["tojson"] = lambda value, **more: json.dumps(value, ensure_ascii=False, **more)
        self.template = environment.from_string(text)
        self.names = {key: named(key) for key in ("bos_token", "eos_token", "pad_token", "unk_token") if named(key)}
        self.thinking = self.opened()
        self.opening = self.opening_tokens()

    def encode(self, text):
        return self.tokenizer.encode(text, add_special_tokens=False).ids

    def text(self, messages):
        return self.template.render(messages=messages, tools=None, documents=None, add_generation_prompt=True, **self.names)

    def prompt(self, messages):
        """The public tokens of a prompt, exactly those that a client computes from its own messages."""
        tokens = self.encode(self.text(messages))
        if tokens[:1] != [self.bos]:
            raise ValueError("the chat template does not begin with the start token")
        return tokens

    def opened(self):
        """Whether the template itself opens the reasoning, so that a reply begins inside it. The same for every prompt."""
        marks = [token for token in self.prompt([{"role": "user", "content": "x"}]) if token in (self.opens, self.closes)]
        return marks[-1:] == [self.opens]

    def opening_tokens(self):
        """How many tokens of a prompt the template writes only to open the reply. The chat's next prompt does not have them there."""
        asked = [{"role": "user", "content": "x"}]
        first = self.prompt(asked)
        later = self.prompt([*asked, {"role": "assistant", "content": "y"}, {"role": "user", "content": "z"}])
        return len(first) - common(first, later)

    def hidden_system(self, text):
        """The tokens of a hidden system prompt. They follow the start token, where the template prints system texts."""
        mark = "\x02system\x03"
        messages = [{"role": "system", "content": mark}, {"role": "user", "content": "x"}]
        if not self.text(messages).startswith(self.names["bos_token"] + mark):
            raise ValueError("this chat template does not print the system text right behind the start token")
        tokens = self.encode(text)
        if not tokens or {*tokens} & {*self.forbidden_sys}:
            raise ValueError("a hidden system prompt needs text, and no control tokens")
        return tokens
