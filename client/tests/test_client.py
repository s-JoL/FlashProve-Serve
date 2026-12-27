"""The whole path against the tiny provider: request, record, stream, receipt."""

import json

import httpx
import pytest

from fl2serve_client import Client, Profile, Record, Verdict, records
from fl2serve_client.stream import read_stream
from fl2serve_client.verdict import CheckFailed, Unsettled
from provider import BEGIN, END, THINK, THINK_END, move_one


def reasons(answer):
    return str(answer.report.verdict), answer.report.reasons


def visible_reply(world, text, think=3, stop=True):
    ids = world.provider.encode(text) if isinstance(text, str) else text
    return [500 + i for i in range(think)] + [THINK_END] + ids + [END] * stop


def test_no_visible_word_and_48_hidden_tokens(world):
    answer = world().ask(temperature=0.7)
    assert reasons(answer) == ("VERIFIED", [])
    assert answer.choices[0].message.content == "" and answer.choices[0].finish_reason == "length"
    assert answer.stage1.receipt["usage"] == {
        "prompt_public": 8, "hidden_system": 4, "hidden_reasoning": 48, "visible": 0, "cached": 0, "total": 60}
    assert answer.stage1.receipt["temperature"] == 179


def test_streaming_records_before_it_reads(world):
    w = world()
    w.provider.reply = visible_reply(w, "The larger one, 客户. Größe €!")
    stream = w.ask(stream=True)
    assert (stream.record.folder / "asked.json").exists() and (stream.record.folder / "request.body").exists()
    text = "".join(chunk.choices[0].delta.content or "" for chunk in stream if chunk.choices)
    assert text == "The larger one, 客户. Größe €!"
    assert stream.report.verdict == Verdict.VERIFIED
    assert stream.stage1.tape.visible_tokens() == tuple(w.provider.reply[3:])
    again, _ = Record(stream.record.folder).check_stage1(w.provider.profile)
    assert again.verdict == Verdict.VERIFIED
    with pytest.raises(FileExistsError):
        stream.record.write("request.body", b"")
    assert [x.req_id for x in records(w.client.records)] == [stream.stage1.receipt["req_id"]]


def test_visible_ids_do_not_drift(world):
    """Tokens that no tokenizer would choose again, cut characters and bytes that never become text."""
    w = world()
    byte = lambda value: next(i for i, b in w.provider.pieces.items() if b == bytes([value]))
    split = [byte(x) for x in "客é".encode()]
    single = [byte(x) for x in b"refund"]
    for tail in (split + single, single + [byte(0xE5), byte(0xAE)], [byte(0xFF)]):
        w.provider.reply = visible_reply(w, tail, stop=False)
        answer = w.ask(max_tokens=len(w.provider.reply))
        assert reasons(answer) == ("VERIFIED", [])
        assert answer.stage1.tape.visible_tokens() == (THINK_END, *tail)
    assert w.provider.encode("refund") != single


def one_more(receipt):
    receipt["think_len"] += 1
    receipt["reply_len"] += 1
    receipt["usage"]["hidden_reasoning"] += 1
    receipt["usage"]["total"] += 1


FALSE_RECEIPTS = {
    "one token moved": (move_one, "visible_count"),
    "one token more": (one_more, "limit_exceeded"),
    "count beside the tape": (lambda r: r["usage"].update(hidden_reasoning=49), "usage_contradicts_tape"),
    "cached over the prompt": (lambda r: r["usage"].update(cached=99), "cached_exceeds_prompt"),
    "another request": (lambda r: r.update(request_sha256="ab" * 32), "request_differs"),
    "another nonce": (lambda r: r.update(client_nonce="ab" * 32), "nonce_differs"),
    "another hand": (lambda r: r.update(server_seed="ab" * 32), "hand_differs"),
    "a chosen seed": (lambda r: r.update(seed="ab" * 32), "seed_derivation"),
    "another temperature": (lambda r: r.update(temperature=0), "temperature_differs"),
    "a longer public prompt": (lambda r: r.update(prompt_len=r["prompt_len"] + 1), "prompt_count"),
    "an unknown system prompt": (lambda r: r.update(sys_commit="ab" * 32), "system_commitment"),
    "a system prompt elsewhere": (lambda r: r.update(sys_start=2), "system_place"),
    "thinking without commitment": (lambda r: r.update(stream_commit="00" * 32), "stream_commitment"),
    "other visible tokens": (lambda r: r.update(visible_commit="ab" * 32), "visible_commit"),
    "another end": (lambda r: r.update(finish_reason="stop"), "finish_reason"),
    "an extra field": (lambda r: r.update(note="x"), "receipt_malformed"),
}


@pytest.mark.parametrize("name", FALSE_RECEIPTS)
def test_false_receipts_are_rejected(world, name):
    change, reason = FALSE_RECEIPTS[name]
    answer = world(twist=change).ask()
    assert answer.report.verdict == Verdict.REJECTED and reason in answer.report.reasons


def test_wrong_signature_is_rejected(world):
    w = world(twist_stream=lambda raw: raw.replace(b'"created": 1766500000', b'"created": 1766500001'))
    assert reasons(w.ask())[0] == "REJECTED"
    assert w.ask().report.reasons[0] == "receipt_signature"


def test_the_public_tokens_around_the_thinking_bound_it(world):
    """All of these replies are signed and proved as they stand. Only the public tokens tell that a count is not the lawful one."""
    think, text = [500, 501, 502], [600, 601]
    for reply, hide, reason in (
        ([THINK, *think, THINK_END, *text, END], (1, 4), None),  # The model itself opened its reasoning.
        ([*think, END], (0, 3), None),
        ([*think, THINK_END, *text, END], (0, 2), "thinking_without_end"),  # One hidden token was sent as a visible one.
        ([*text, *think, THINK_END, END], (2, 5), "tokens_ahead_of_thinking"),
        ([THINK, THINK, *think, THINK_END, END], (2, 5), "tokens_ahead_of_thinking"),
        ([*think, THINK_END, END, 600], (0, 3), "tokens_after_stop"),
    ):
        w = world()
        w.provider.reply, w.provider.hide = reply, hide
        answer = w.ask(max_tokens=len(reply))
        assert reasons(answer) == (("REJECTED", [reason]) if reason else ("VERIFIED", []))


def test_a_reply_may_be_cut_only_at_the_clients_limit(world):
    w = world()
    w.provider.reply = [500] * 10
    assert reasons(w.ask(max_tokens=10)) == ("VERIFIED", [])
    assert reasons(w.ask(max_tokens=11)) == ("REJECTED", ["length_without_limit"])
    assert reasons(w.ask(max_tokens=9)) == ("REJECTED", ["limit_exceeded"])
    w.provider.reply = None
    answer = w.ask(max_tokens=None)
    assert json.loads(answer.record.read("request.body"))["max_tokens"] == 49  # 61 of context less 12. The SDK always sets a limit.


UNSETTLED = {
    "cut": (lambda raw: raw[: len(raw) // 2], "stream_truncated"),
    "no end mark": (lambda raw: raw.replace(b"data: [DONE]\n\n", b""), "stream_truncated"),
    "no receipt": (lambda raw: raw.replace(b'"fp_receipt"', b'"other"'), "receipt_missing"),
    "unknown key": (lambda raw: raw.replace(b'"key_id": "k1"', b'"key_id": "k9"'), "receipt_key_unknown"),
    "no JSON": (lambda raw: b"data: {\n\n" + raw, "stream_malformed"),
    "an error": (lambda raw: b'data: {"error": {"message": "overloaded"}}\n\n' + raw, "provider_error"),
    "empty": (lambda raw: b"", "stream_truncated"),
}


@pytest.mark.parametrize("name", UNSETTLED)
def test_missing_or_damaged_material_is_unsettled(world, name):
    change, reason = UNSETTLED[name]
    answer = world(twist_stream=change).ask()
    assert answer.report.verdict == Verdict.FAULT_OR_UNSETTLED and answer.report.reasons[0] == reason


def test_other_profile_and_unframed_replies_are_unsettled(world):
    for change, reason in ((lambda r: r.update(profile_sha256="ab" * 32), "profile_unknown"), (lambda r: r.update(framing="unsupported"), "framing_unsupported")):
        answer = world(twist=change).ask()
        assert answer.report.verdict == Verdict.FAULT_OR_UNSETTLED and answer.report.reasons[0] == reason


def test_frames_must_fit_the_text(world):
    def shift(raw):
        return raw.replace(b'"b": [4]', b'"b": [3]', 1)

    w = world(twist_stream=shift)
    w.provider.reply = visible_reply(w, "The larger one.")
    assert b'"b": [4]' in w.provider.stream(w.provider.encode("The larger one."), "stop", {"req_id": "", "usage": {}})
    assert reasons(w.ask())[0] == "REJECTED"


def test_text_sent_as_a_control_token_is_rejected(world):
    profile = world().provider.profile
    word = next(i for i, b in profile.tokenizer.text_bytes.items() if b == b" refund")
    with pytest.raises(CheckFailed, match="framing_hides_text"):
        profile.tokenizer.rebuild(b"", [-(word + 1)], profile["vocabulary"])


def test_network_failures_are_unsettled(world):
    w = world()

    def broken(request):
        raise httpx.ConnectError("refused")

    client = Client("http://provider.test", w.provider.profile, w.root / "other", transport=httpx.MockTransport(broken))
    with pytest.raises(Unsettled, match="network"):
        client.chat.completions.create(messages=[{"role": "user", "content": "x"}])
    client = Client("http://provider.test", w.provider.profile, w.root / "more", transport=httpx.MockTransport(lambda _: httpx.Response(503)))
    with pytest.raises(Unsettled, match="provider_error"):
        client.chat.completions.create(messages=[{"role": "user", "content": "x"}])


def test_stream_that_repeats_a_key_is_malformed():
    with pytest.raises(Unsettled, match="stream_malformed"):
        read_stream(b'data: {"choices": [], "choices": []}\n\ndata: [DONE]\n\n')


def test_profile_is_checked_against_the_tokenizer(world):
    profile = world().provider.profile
    path = profile.folder / "profile.json"
    good = json.loads(path.read_text())
    Profile.load(path, profile.sha256)
    for change in (
        {"forbidden_sys": [2, 9]}, {"forbidden_think": [2]}, {"forbidden_think": [9]}, {"forbidden_think": [9, 2]},
        {"tokens": {"stop": [2], "think_end": [8]}}, {"tokens": {"stop": [], "think_end": [9]}}, {"tokens": {"stop": [700], "think_end": [9]}},
        {"tokenizer": good["tokenizer"] | {"sha256": "ab" * 32}}, {"receipt_keys": {"k1": "ab"}}, {"v": 2}, {"system_prompts": {"v1": "00" * 32}},
    ):
        path.write_text(json.dumps(good | change))
        with pytest.raises(ValueError):
            Profile.load(path)
    path.write_text(json.dumps(good))
    with pytest.raises(ValueError):
        Profile.load(path, "ab" * 32)


def test_prompt_is_rendered_here(world):
    tokens = world().provider.profile.renderer.public_tokens([{"role": "user", "content": "Where is my refund"}])
    assert tokens[0] == BEGIN and len(tokens) == 8
