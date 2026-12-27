"""Reads an OpenAI chat request and refuses, by name, whatever FL2 cannot prove."""

import json
import re
import time
from dataclasses import dataclass, field

from .wire import MAX_TEMPERATURE


class ApiError(Exception):
    def __init__(self, status, message, code, param=None, **more):
        super().__init__(message)
        self.status = status
        self.body = {"error": {"message": message, "type": KINDS.get(status, "server_error"), "param": param, "code": code} | more}


KINDS = dict.fromkeys((400, 409, 410, 413, 422), "invalid_request_error") | {
    401: "authentication_error", 403: "permission_error", 404: "not_found_error", 429: "rate_limit_error",
}

# Values that change nothing. Each other value would alter the choice of tokens, and FL2 proves one rule for that choice:
# the largest logit plus noise from the seed.
NEUTRAL = {
    "n": (1,), "top_p": (1,), "top_k": (-1, 0), "min_p": (0,), "typical_p": (1,), "repetition_penalty": (1,),
    "presence_penalty": (0,), "frequency_penalty": (0,), "length_penalty": (1,), "logit_bias": ({},), "stop": ([], ""),
    "stop_token_ids": ([],), "seed": (), "min_tokens": (0,), "ignore_eos": (False,), "bad_words": ([],),
    "allowed_token_ids": (), "logprobs": (False,), "top_logprobs": (0,), "echo": (False,), "best_of": (1,),
    "tools": ([],), "tool_choice": ("none",), "parallel_tool_calls": (True, False), "functions": ([],), "function_call": ("none",),
    "response_format": ({"type": "text"},), "structured_outputs": (), "modalities": (["text"],), "audio": (),
    "prediction": (), "reasoning_effort": (), "chat_template": (), "chat_template_kwargs": ({},),
}
IGNORED = {"user", "metadata", "store", "service_tier", "safety_identifier", "prompt_cache_key"}
READ = {"model", "messages", "stream", "stream_options", "max_tokens", "max_completion_tokens", "temperature", "fp"}
HANDSHAKE = {"hand_id", "client_nonce", "chat", "turn"}
ROLES = "system", "user", "assistant"


@dataclass
class Request:
    messages: list
    stream: bool
    max_tokens: int | None
    temperature: int  # in 256ths
    hand: str | None
    nonce: bytes
    sha256: bytes = b""
    client: str = ""
    model: str = ""
    req_id: str = ""
    created: int = field(default_factory=lambda: int(time.time()))
    prompt: list = field(default_factory=list)
    system: object = None  # server.System
    chat: str | None = None  # the client's own name of the chat that this request is a turn of
    turn: int = 0
    server_seed: bytes = b""
    seed: bytes = b""


def loads(body):
    def unique(pairs):
        if len(made := dict(pairs)) != len(pairs):
            raise ValueError("an object repeats a key")
        return made

    try:
        value = json.loads(body, object_pairs_hook=unique)
    except (ValueError, RecursionError) as why:
        raise ApiError(400, f"the body is no JSON: {why}", "invalid_json") from None
    if not isinstance(value, dict):
        raise ApiError(400, "the body must be a JSON object", "invalid_json")
    return value


def neutral(value, allowed):
    return value is None or any(value == x and isinstance(value, bool) == isinstance(x, bool) for x in allowed)


def temperature_of(value):
    if type(value) not in (int, float) or not 0 <= value <= 2 or (units := round(256 * value)) > MAX_TEMPERATURE:
        raise ApiError(400, "temperature must be from 0 to 1.25, which FL2 counts in 256ths", "unsupported_value", "temperature")
    return units


def messages_of(value):
    if not isinstance(value, list) or not value:
        raise ApiError(400, "messages must be a list that is not empty", "invalid_value", "messages")
    for i, message in enumerate(value):
        at = f"messages[{i}]"
        if not isinstance(message, dict) or message.get("role") not in ROLES:
            raise ApiError(400, f"{at} needs one of the roles {', '.join(ROLES)}", "unsupported_value", at)
        if not isinstance(message.get("content"), str):
            raise ApiError(400, f"{at}.content must be a string", "unsupported_value", at)
        try:
            message["content"].encode()
        except UnicodeEncodeError:
            raise ApiError(400, f"{at}.content has a lone surrogate", "invalid_value", at) from None
        if more := sorted(key for key, x in message.items() if key not in ("role", "content", "name") and x not in (None, [])):
            raise ApiError(400, f"{at}.{more[0]} is not supported in fp mode", "unsupported_parameter", f"{at}.{more[0]}")
    return [{"role": message["role"], "content": message["content"]} for message in value]


def positive(body, name):
    value = body.get(name)
    if value is not None and (type(value) is not int or value < 1):
        raise ApiError(400, f"{name} must be a positive integer", "invalid_value", name)
    return value


def place_of(fp):
    """Which requests are turns of one chat, and in what order, is the client's word. It decides how they are proved and not what is proved."""
    chat, turn = fp.get("chat"), fp.get("turn")
    if (chat is None) != (turn is None):
        raise ApiError(400, "a chat and a turn go together", "invalid_value", "fp")
    if chat is None:
        return None, 0
    if not isinstance(chat, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", chat):
        raise ApiError(400, "chat is a name of 1 to 64 letters, digits, dots, colons, dashes and underscores", "invalid_value", "fp.chat")
    if type(turn) is not int or not 0 <= turn < 1 << 31:
        raise ApiError(400, "turn counts the chat's requests from 0", "invalid_value", "fp.turn")
    return chat, turn


def parse(body, headers, model):
    """model is the config's. The handshake lies in "fp", or in headers for clients that can't add a field."""
    for name, value in body.items():
        if name in NEUTRAL and not neutral(value, NEUTRAL[name]):
            raise ApiError(400, f"{name} cannot be used in fp mode, since FL2 does not prove it", "unsupported_parameter", name)
        if name not in NEUTRAL and name not in IGNORED and name not in READ and value is not None:
            raise ApiError(400, f"{name} is not known in fp mode", "unsupported_parameter", name)
    if body.get("model") != (model.name or model.id):
        raise ApiError(404, f"the model {body.get('model')!r} does not exist here", "model_not_found", "model")
    if not isinstance(stream := body.get("stream") or False, bool):
        raise ApiError(400, "stream must be a boolean", "invalid_value", "stream")
    fp = body.get("fp") or {}
    if not isinstance(fp, dict) or fp.keys() - HANDSHAKE:
        raise ApiError(400, "fp has hand_id and client_nonce, and chat and turn", "invalid_value", "fp")
    chat, turn = place_of(fp)
    hand = fp.get("hand_id") or headers.get("X-FP-Hand")
    nonce = fp.get("client_nonce") or headers.get("X-FP-Nonce")
    if (hand is None) != (nonce is None):
        raise ApiError(400, "a hand and a client nonce go together", "invalid_handshake", "fp")
    if hand is not None and not (isinstance(hand, str) and isinstance(nonce, str) and re.fullmatch("[0-9a-f]{64}", nonce)):
        raise ApiError(400, "client_nonce must be 64 small hex digits", "invalid_handshake", "fp")
    limits = [positive(body, name) for name in ("max_completion_tokens", "max_tokens")]
    if None not in limits and limits[0] != limits[1]:
        raise ApiError(400, "max_tokens and max_completion_tokens differ", "invalid_value", "max_tokens")
    temperature = body.get("temperature")
    return Request(
        messages=messages_of(body.get("messages")),
        stream=stream,
        max_tokens=limits[0] or limits[1],
        temperature=temperature_of(model.default_temperature if temperature is None else temperature),
        hand=hand,
        nonce=bytes.fromhex(nonce or "00" * 32),
        chat=chat,
        turn=turn,
    )
