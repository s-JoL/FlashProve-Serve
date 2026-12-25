"""Exact or unresolved. The client constructs the claim from its own stage-one record."""

import json
import os
import secrets
from dataclasses import replace

from fl2serve_client import Profile as Profile
from fl2serve_client import Record, Verdict
from fl2serve_client.wire import PAST

GUEST = "0x00420475f31785ac5a89aa5190f5ac90b2327357438615a531e39c9a2f18a385"


def ensure(value, reason):
    if not value:
        raise ValueError(reason)


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    name = path.with_name("." + secrets.token_hex(12))
    with open(name, "x") as f:
        json.dump(data, f, sort_keys=True, allow_nan=False)
        f.flush()
        os.fsync(f.fileno())
    name.replace(path)


def read(path):
    return json.loads(path.read_bytes())


def visible(tape, receipt):
    p, h = tape.prompt_len, tape.think_len
    ids = list(tape.visible_tokens())
    ensure(
        tape.sys_start == 1 and tape.sys_len > 0 and tape.think_start == p and h > 0,
        "unsupported-private-spans",
    )
    ensure(ids and ids[0] == 128014, "no-visible-answer")
    if receipt["finish_reason"] == "stop":
        ensure(ids[-1] == 128001, "unknown-stop")
        ids.pop()
    else:
        ensure(receipt["finish_reason"] == "length", "unsupported-finish")
    ensure(
        len(ids) > 1 and all(0 <= x < 128000 for x in ids[1:]),
        "no-ordinary-visible-answer",
    )
    return ids[1:]


def statement(tape, receipt, choice):
    ids = visible(tape, receipt)
    start = tape.prompt_len + tape.think_len + 1
    turn = tape.turn(
        *(bytes.fromhex(receipt[k]) for k in ("sys_commit", "stream_commit"))
    )
    system, thought = turn.spans
    header = turn.public_tokens[: start - tape.sys_len - tape.think_len]
    if choice is None:
        body = tuple(ids)
        n = start
    else:
        ensure(
            type(choice) is list
            and len(choice) == 2
            and type(choice[0]) is int
            and (choice[1] is None or type(choice[1]) is int),
            "invalid-choice",
        )
        at, token = choice
        ensure(
            0 <= at < len(ids)
            and (token is None or (0 <= token < 128000 and ids[at] != token)),
            "not-a-distinct-token",
        )
        n = start + at
        body = (*ids[:at], ids[at] if token is None else token)
    return replace(
        turn,
        prompt_len=n,
        reply_len=1 if choice is not None else len(ids),
        public_tokens=(*header, *body),
        spans=(system, replace(thought, kind=PAST)),
    )


def decide(ids, choice, grade):
    if grade != 0:
        return dict(verdict="UNRESOLVED", reason="positive-bound", G=grade)
    if choice is None:
        return dict(verdict="EXACT", G=0, tokens=len(ids))
    j, t = choice
    ensure(0 <= j < len(ids) and ids[j] != t and 0 <= t < 128000, "no-disagreement")
    return dict(verdict="MISMATCH", G=0, index=j, delivered=ids[j], reference=t)


def recorded(profile, folder):
    report, stage = Record(folder).check_stage1(profile)
    ensure(report.verdict == Verdict.VERIFIED and stage, "unverified-receipt")
    return stage


def policy(entries, inputs):
    """Only call after verifying all statements, in order. The second bound can only suppress an alert."""
    results = {}
    rows = iter(entries)
    for e in rows:
        key = e["id"]
        ensure(key not in results, "duplicate-answer")
        stage = inputs[key]
        ids = visible(stage.tape, stage.receipt)
        choice = e["choice"]
        ensure(choice is None or choice[1] is not None, "missing-reference")
        result = decide(ids, choice, e["score"][0])
        if choice is not None:
            delivered = next(rows, None)
            ensure(
                delivered
                and delivered["id"] == key
                and delivered["choice"] == [choice[0], None],
                "missing-delivered-claim",
            )
            result["delivered_G"] = delivered["score"][0]
            ensure(
                result["verdict"] != "MISMATCH" or result["delivered_G"] > 0,
                "incompatible-exact-claims",
            )
        result["alert"] = (
            result["verdict"] == "MISMATCH" and result["delivered_G"] >= 2816
        )
        results[key] = dict(id=key, **result)
    return results
