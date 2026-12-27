"""The operator's TOML file. README.md shows the fields and external site inputs. An unknown key is an error, so a typo cannot disable a rule."""

import hashlib
import json
import math
import re
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path


@dataclass(frozen=True)
class Server:
    host: str = "127.0.0.1"
    port: int = 8100
    workers: int = 1
    state: Path = Path("state")
    keepalive_s: float = 10.0
    max_body: int = 32 << 20


@dataclass(frozen=True)
class Upstream:
    url: str = "http://127.0.0.1:8000"
    model: str = ""  # the name that vLLM serves
    api_key: str = ""
    connect_s: float = 10.0
    read_s: float = 300.0
    swap: tuple = ()  # two tokens that vLLM's checkpoint has at each other's number, seen from [model] folder (engine/numbered.py)
    idle_reuse_s: float = 0.0  # fresh connections by default, independent of the client's SSE heartbeat


@dataclass(frozen=True)
class Model:
    id: str = ""  # of the profile; receipts name it
    name: str = ""  # that clients ask for; the id if empty
    folder: Path = Path(".")
    max_context: int = 8192  # tokens of prompt and reply together; no more than the FL2 key takes
    default_max_tokens: int = 4096
    default_temperature: float = 1.0
    stops: tuple = ()  # besides those of the model's own files
    think: tuple = ("<think>", "</think>")


@dataclass(frozen=True)
class HiddenSystem:
    active: str = ""
    versions: dict = field(default_factory=dict)  # name: file


@dataclass(frozen=True)
class Access:
    default_mode: str = "fp"  # of a request that names none: "fp" or "passthrough"
    passthrough: bool = False
    clients: dict = field(default_factory=dict)  # name: SHA-256 of the bearer token; empty lets everybody in
    hand_s: int = 600


@dataclass(frozen=True)
class Audit:
    rate: float = 0.05  # of a client's tokens, 0.01 to 0.05
    window_s: int = 86400
    burst_tokens: int = 0  # on top of that in each window, for clients of few requests
    retention_s: int = 7 * 86400
    bundle_s: int = 7 * 86400
    linger_s: float = 30.0  # how long a round waits for more requests
    batch_requests: int = 8  # of one FL2 batch; no more than the key has slots
    batch_tokens: int = 1 << 20
    slot_tokens: int = 0  # of one slot of a key that nests chats; 0 stands for the model's max_context
    isolated_deadline_s: int = 0  # opt-in, single-turn server-side work budget
    round_batches: int = 4  # FL2 batches that share one HiddenZK proof
    attempts: int = 2
    timeout_s: float = 7200.0
    prove: tuple = ()  # one FL2 batch: {requests} {out}
    hide: tuple = ()  # one HiddenZK proof: {input} {proof} {public_values} {program_key}
    hide_nested: tuple = ()  # the same of version 2's program, for a key that nests chats
    check: tuple = ()  # of that proof ahead of its release, with the same names
    dispatch: str = "fifo"
    queue_tokens: int = 0
    queue_floor_tokens: int = 32
    dispute_tokens: int = 0


@dataclass(frozen=True)
class Profile:
    """Parts of the public profile that this service only passes on."""

    temperatures: tuple = (0, 179, 256)
    fl2: dict = field(default_factory=dict)
    hidden_zk: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Config:
    server: Server = Server()
    upstream: Upstream = Upstream()
    model: Model = Model()
    hidden_system: HiddenSystem = HiddenSystem()
    access: Access = Access()
    audit: Audit = Audit()
    profile: Profile = Profile()


SECTIONS = {f.name: f.type for f in fields(Config)}


def parse(document, base=Path(".")):
    if unknown := document.keys() - SECTIONS.keys():
        raise ValueError(f"unknown sections: {sorted(unknown)}")
    made = {}
    for name, kind in SECTIONS.items():
        given, known = dict(document.get(name, {})), {f.name: f for f in fields(kind)}
        given = {key: f.default for key, f in known.items() if f.type is Path} | given
        if unknown := given.keys() - known.keys():
            raise ValueError(f"[{name}] has unknown keys: {sorted(unknown)}")
        for key, value in given.items():
            wanted = known[key].type
            if wanted is Path:
                given[key] = (base / value).resolve()
            elif wanted is tuple:
                given[key] = tuple(value)
            elif wanted is float and type(value) is int:
                given[key] = float(value)
            elif type(value) is not wanted:
                raise ValueError(f"[{name}] {key} must be of type {wanted.__name__}")
        made[name] = kind(**given)
    config = Config(**made)
    check(config)
    versions = {name: (base / file).resolve() for name, file in config.hidden_system.versions.items()}
    object.__setattr__(config.hidden_system, "versions", versions)
    return config


def check(config):
    if not math.isfinite(config.upstream.idle_reuse_s) or config.upstream.idle_reuse_s < 0:
        raise ValueError("[upstream] idle_reuse_s must be finite and nonnegative")
    if not config.model.id or not config.upstream.model:
        raise ValueError("[model] id and [upstream] model are needed")
    if not 0.01 <= config.audit.rate <= 0.05:
        raise ValueError("[audit] rate must be from 0.01 to 0.05")
    if config.audit.dispatch not in ("fifo", "round_robin"):
        raise ValueError("[audit] dispatch must be fifo or round_robin")
    from . import bounded
    a = config.audit
    bounded.check(a)
    if not 0 <= a.dispute_tokens <= a.queue_tokens or a.queue_floor_tokens <= 0:
        raise ValueError("invalid audit queue capacity or dispute reserve")
    if a.queue_tokens and (a.queue_tokens - a.dispute_tokens < a.queue_floor_tokens
                           or 0 < a.dispute_tokens < a.queue_floor_tokens):
        raise ValueError("audit capacity must fit at least one work unit per enabled lane")
    if a.dispatch == "round_robin" or a.queue_tokens:
        clients = config.access.clients
        empty = hashlib.sha256(b"").hexdigest()
        valid = {v for k, v in clients.items() if k.strip() and isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v)}
        if not clients or len(valid) != len(clients) or empty in valid:
            raise ValueError("bounded queues and round_robin require distinct authenticated [access.clients] accounts")
        if min(config.audit.round_batches, config.audit.batch_requests) < 1:
            raise ValueError("bounded queues and round_robin need positive batch_requests and round_batches")
    if config.access.default_mode not in ("fp", "passthrough"):
        raise ValueError('[access] default_mode must be "fp" or "passthrough"')
    if config.access.default_mode == "passthrough" and not config.access.passthrough:
        raise ValueError("[access] default_mode needs passthrough = true")
    if len(swap := config.upstream.swap) not in (0, 2) or len({*swap}) != len(swap) or not all(type(x) is int and x >= 0 for x in swap):
        raise ValueError("[upstream] swap takes two tokens")
    told = config.model.folder / "numbers.json"  # engine/numbered.py writes it beside the tokenizer.json that it changed
    if sorted(swap) != sorted(json.loads(told.read_text())["swap"] if told.exists() else ()):
        # Everything would still be signed and proved, with one of the two words shown as the other.
        raise ValueError("[upstream] swap and the tokenizer in [model] folder number the tokens differently")
    system = config.hidden_system
    if system.active and system.active not in system.versions:
        raise ValueError(f"[hidden_system] has no version {system.active!r}")
    if system.active and config.access.passthrough:
        # Both modes share vLLM's prefix cache, whose timing would confirm guesses at the hidden prompt.
        raise ValueError("passthrough and a hidden system prompt cannot share one gateway")


def load(path):
    path = Path(path)
    return parse(tomllib.loads(path.read_text()), path.resolve().parent)
