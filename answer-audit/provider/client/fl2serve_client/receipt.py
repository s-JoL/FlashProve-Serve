"""The stage-1 receipt (PROTOCOL.md section 7), checked against the client's own record of the request."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .profile import Profile
from .stream import Reply
from .verdict import CheckFailed, Report, Unsettled
from .wire import ZERO32, Tape, TurnTape, canonical, derive_seed, hand_commit, receipt_context, sha256_hex, visible_commit

DOMAIN = b"fl2serve.stage1\0"
USAGE = ("prompt_public", "hidden_system", "hidden_reasoning", "visible", "cached", "total")
NUMBERS = ("created", "temperature", "prompt_len", "sys_start", "sys_len", "reply_len", "think_start", "think_len")
DIGESTS = (
    "profile_sha256", "request_sha256", "client_nonce", "server_seed", "server_seed_commit", "seed", "sys_commit",
    "stream_commit", "visible_commit",
)
TEXTS = ("req_id", "key_id", "model", "framing", "finish_reason")
KEYS = {"v", "usage", "sig", *NUMBERS, *DIGESTS, *TEXTS}
CHECKS = ("receipt_signature", "handshake", "prompt", "framing", "commitments", "counts")


@dataclass(frozen=True)
class Asked:
    """What the client itself knows of a request, from its record and not from any answer."""

    body: bytes
    nonce: bytes
    server_seed_commit: bytes
    temperature: int
    public_prompt: tuple[int, ...]
    max_tokens: int | None


def signed_part(receipt: dict[str, Any]) -> bytes:
    return canonical({key: value for key, value in receipt.items() if key != "sig"})


def check_signature(receipt: dict[str, Any], keys: dict[str, str]) -> bytes:
    """Returns the receipt's bytes, which the context of a proof is made of."""
    if receipt.keys() != KEYS or receipt["v"] != 1:
        raise CheckFailed("receipt_malformed", "its fields are not those of version 1")
    if any(type(receipt[key]) is not int or not 0 <= receipt[key] < 2**53 for key in NUMBERS):
        raise CheckFailed("receipt_malformed", "a number is missing or out of range")
    if any(not _is_hex(receipt[key], 32) for key in DIGESTS) or not _is_hex(receipt["sig"], 64):
        raise CheckFailed("receipt_malformed", "a digest is malformed")
    usage = receipt["usage"]
    if not isinstance(usage, dict) or set(usage) != set(USAGE) or any(type(x) is not int or x < 0 for x in usage.values()):
        raise CheckFailed("receipt_malformed", "the usage does not have the six counts")
    if receipt["key_id"] not in keys:
        raise Unsettled("receipt_key_unknown", f"key {receipt['key_id']!r} is not in the pinned profile")
    signed = signed_part(receipt)
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(keys[receipt["key_id"]])).verify(bytes.fromhex(receipt["sig"]), DOMAIN + signed)
    except InvalidSignature:
        raise CheckFailed("receipt_signature", "the signature is not that of the pinned key") from None
    return signed


def _is_hex(value: Any, size: int) -> bool:
    return isinstance(value, str) and len(value) == 2 * size and set(value) <= set("0123456789abcdef")


def counts_of(tape: Tape) -> dict[str, int]:
    """Five of the six billing fields follow from the tape. `cached` does not."""
    return {
        "prompt_public": tape.prompt_len - tape.sys_len, "hidden_system": tape.sys_len,
        "hidden_reasoning": tape.think_len, "visible": tape.reply_len - tape.think_len, "total": tape.length,
    }


@dataclass(frozen=True)
class Stage1:
    receipt: dict[str, Any]
    encoded: bytes
    tape: Tape

    @property
    def context(self) -> bytes:
        return receipt_context(self.encoded)

    @property
    def turn(self) -> TurnTape:
        return self.tape.turn(*(bytes.fromhex(self.receipt[key]) for key in ("sys_commit", "stream_commit")))


def verify_stage1(profile: Profile, asked: Asked, reply: Reply, report: Report) -> Stage1 | None:
    """Runs the checks of CHECKS into the report. Gives the client's tape if it could be rebuilt."""
    receipt, state = reply.receipt, {}

    def signature() -> None:
        if receipt is None:
            raise Unsettled("receipt_missing", "the stream is complete but has no receipt")
        state["encoded"] = check_signature(receipt, profile["receipt_keys"])
        if receipt["model"] != profile.id or receipt["profile_sha256"] != profile.sha256:
            raise Unsettled("profile_unknown", "the receipt names another profile than the pinned one")

    report.run("receipt_signature", signature)
    if not report.passed("receipt_signature"):
        return None

    number = receipt.__getitem__
    digest = lambda key: bytes.fromhex(receipt[key])

    def handshake() -> None:
        request = bytes.fromhex(sha256_hex(asked.body))
        if digest("request_sha256") != request:
            raise CheckFailed("request_differs", "the receipt is for other request bytes than were sent")
        if digest("client_nonce") != asked.nonce:
            raise CheckFailed("nonce_differs", "the receipt has another client nonce")
        if digest("server_seed_commit") != asked.server_seed_commit or hand_commit(digest("server_seed")) != asked.server_seed_commit:
            raise CheckFailed("hand_differs", "the server seed is not the one committed before the nonce was sent")
        if digest("seed") != derive_seed(digest("server_seed"), asked.nonce, request):
            raise CheckFailed("seed_derivation", "the seed does not follow from both sides' shares")
        if number("temperature") != asked.temperature:
            raise CheckFailed("temperature_differs", f"asked {asked.temperature}/256, signed {number('temperature')}/256")

    def prompt() -> None:
        if number("sys_len") and number("sys_start") != 1:
            raise CheckFailed("system_place", "the hidden system prompt must lie right behind the first token")
        if number("prompt_len") - number("sys_len") != len(asked.public_prompt):
            detail = f"rendered {len(asked.public_prompt)} public tokens here, signed {number('prompt_len') - number('sys_len')}"
            raise CheckFailed("prompt_count", detail)

    def framing() -> None:
        if receipt["framing"] == "unsupported":
            raise Unsettled("framing_unsupported", "the provider could not frame this reply's bytes")
        if receipt["framing"] != "bytes-v1":
            raise Unsettled("framing_unknown", receipt["framing"])
        state["visible"] = profile.tokenizer.rebuild(reply.raw_bytes, reply.framing, profile["vocabulary"])

    def commitments() -> None:
        if "visible" not in state:
            raise Unsettled("not_reached", "the visible tokens were not rebuilt")
        if visible_commit(state["visible"]) != digest("visible_commit"):
            raise CheckFailed("visible_commit", "the receipt commits to other visible tokens than were received")
        if number("sys_len") == 0 and digest("sys_commit") != ZERO32 or number("think_len") == 0 and digest("stream_commit") != ZERO32:
            raise CheckFailed("commitment_of_nothing", "an absent span has a commitment")
        if number("sys_len") and profile.system_version(receipt["sys_commit"]) is None:
            raise CheckFailed("system_commitment", "the system prompt's commitment is none of those published in the profile")
        if number("think_len") and digest("stream_commit") == ZERO32:
            raise CheckFailed("stream_commitment", "hidden reasoning is billed without a commitment to it")

    def counts() -> None:
        if "visible" not in state:
            raise Unsettled("not_reached", "the visible tokens were not rebuilt")
        visible = state["visible"]
        if number("reply_len") - number("think_len") != len(visible):
            raise CheckFailed("visible_count", f"received {len(visible)} visible tokens, signed {number('reply_len') - number('think_len')}")
        try:
            tape = Tape(
                number("prompt_len"), number("reply_len"), number("sys_start"), number("sys_len"), number("think_start"),
                number("think_len"), (*asked.public_prompt, *visible), number("temperature"), digest("seed"),
            )
        except ValueError as why:
            raise CheckFailed("tape_malformed", str(why)) from None
        usage = receipt["usage"]
        wrong = {name: (usage[name], count) for name, count in counts_of(tape).items() if usage[name] != count}
        if wrong:
            raise CheckFailed("usage_contradicts_tape", ", ".join(f"{name}: signed {a}, tape {b}" for name, (a, b) in wrong.items()))
        if usage["cached"] > tape.prompt_len:
            raise CheckFailed("cached_exceeds_prompt", f"{usage['cached']} of {tape.prompt_len}")
        _check_end(profile, asked, reply, receipt, visible)
        state["tape"] = tape

    for name, step in (("handshake", handshake), ("prompt", prompt), ("framing", framing), ("commitments", commitments), ("counts", counts)):
        report.run(name, step)
    return Stage1(receipt, state["encoded"], state["tape"]) if "tape" in state else None


def _check_end(profile: Profile, asked: Asked, reply: Reply, receipt: dict[str, Any], visible: tuple[int, ...]) -> None:
    """The guest bounds a hidden span from inside. These checks bound it from outside, so that its count has one lawful value."""
    if receipt["think_len"]:
        ahead = receipt["think_start"] - receipt["prompt_len"]
        if visible[:ahead] not in ((), *((token,) for token in profile.tokenizer.think_start())):
            raise CheckFailed("tokens_ahead_of_thinking", f"{ahead} public tokens lie ahead of the hidden reasoning")
        if len(visible) > ahead and visible[ahead] not in profile.stops | profile.tokenizer.think_end():
            raise CheckFailed("thinking_without_end", f"public token {visible[ahead]} follows the hidden reasoning and does not end it")
    if reply.finish_reason != receipt["finish_reason"]:
        raise CheckFailed("finish_reason", f"streamed {reply.finish_reason!r}, signed {receipt['finish_reason']!r}")
    if reply.usage is not None and any(reply.usage.get(key, value) != value for key, value in receipt["usage"].items()):
        raise CheckFailed("usage_differs", "the streamed usage differs from the signed one")
    stops = [i for i, token in enumerate(visible) if token in profile.stops]
    if any(i != len(visible) - 1 for i in stops):
        raise CheckFailed("tokens_after_stop", "the reply goes on behind a stop token")
    if (receipt["finish_reason"] == "stop") != bool(stops):
        raise CheckFailed("stop_differs", f"signed {receipt['finish_reason']!r}, and the last token is {'' if stops else 'not '}a stop token")
    room = profile["max_context"] - receipt["prompt_len"]
    limit, length = min(asked.max_tokens or room, room), receipt["reply_len"]
    if length > limit:
        raise CheckFailed("limit_exceeded", f"{length} tokens under a limit of {limit}")
    if receipt["finish_reason"] == "length" and length != limit:
        if asked.max_tokens is None:
            raise Unsettled("limit_unknown", "the request set no limit, so nobody can say whether the cut was due")
        raise CheckFailed("length_without_limit", f"cut at {length} tokens under a limit of {limit}")
