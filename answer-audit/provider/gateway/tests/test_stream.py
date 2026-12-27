"""Streaming over real HTTP against the fake vLLM. Every answer is read by independent.py."""

import asyncio
import hashlib
import json
import time

import pytest
from conftest import SECRET, tiny_model
from independent import Stream, commitment, visible


def marks(g):
    return g.model.opens, g.model.closes, g.model.stops[0]


async def stored(g, stream):
    from fl2serve import store

    return await g.service.store.ask(store.load(stream.receipt["req_id"]))


def hides(g, raw, hidden):
    """No event shows a hidden token, a hidden text, or the hidden system prompt."""
    for text in SECRET, hidden:
        assert text.encode() not in raw and json.dumps(text)[1:-1].encode() not in raw
    return True


@pytest.mark.parametrize("sizes", [[1], [3], [1, 4, 2], [100]])
@pytest.mark.parametrize("split", [None, 7])
@pytest.mark.parametrize("streamed", [True, False])
async def test_long_reply(gateway, sizes, split, streamed):
    g, thought, said = gateway, "secret thought 思考🤔 twice", "\n\nhello wörld 你好 🎉!"
    _, closes, eos = marks(g)
    reply = [*g.ids(thought), closes, *g.ids(said), eos]
    g.fake.script, g.fake.sizes, g.fake.split, g.fake.cached = lambda body: (reply, "stop"), sizes, split, 5
    status, stream = await g.ask("héllo", stream=streamed, messages=[{"role": "system", "content": "be kind"}, {"role": "user", "content": "héllo"}])
    assert status == 200 and stream.done and stream.text == said and stream.finish == ["stop"] and not stream.errors
    assert stream.tokens(g.words) == [closes, *g.ids(said), eos] and hides(g, stream.raw, thought)

    r, public = stream.receipt, g.model.prompt([{"role": "system", "content": "be kind"}, {"role": "user", "content": "héllo"}])
    system = g.service.system
    assert g.fake.bodies[-1]["prompt"] == [public[0], *g.ids(SECRET), *public[1:]]
    assert (r["sys_start"], r["sys_len"], r["sys_commit"]) == (1, len(g.ids(SECRET)), commitment("system", system.salt, g.ids(SECRET)))
    assert json.loads(g.service.profile)["system_prompts"] == {"v1": r["sys_commit"]}
    kept = await stored(g, stream)
    assert r["think_start"] == r["prompt_len"] and r["think_len"] == len(g.ids(thought)) and r["finish_reason"] == "stop"
    assert r["stream_commit"] == commitment("think", kept.think_salt, g.ids(thought)) and r["visible_commit"] == visible(stream.tokens(g.words))
    assert r["usage"]["cached"] == 5 and r["framing"] == "bytes-v1" and kept.reply == reply
    assert kept.receipt == json.dumps(r, sort_keys=True, separators=(",", ":")).encode()
    assert stream.usage["prompt_tokens"] == r["prompt_len"] and stream.usage["completion_tokens_details"]["reasoning_tokens"] == r["think_len"]


async def test_nothing_visible(gateway):
    g = gateway
    g.fake.script = lambda body: (g.ids("x" * 100), "length")
    status, stream = await g.ask(max_tokens=48)
    r = stream.receipt
    assert (stream.text, stream.frames, stream.finish) == ("", [], ["length"])
    assert (r["usage"]["visible"], r["usage"]["hidden_reasoning"], r["finish_reason"], r["reply_len"]) == (0, 48, "length", 48)
    assert r["visible_commit"] == visible([]) and len(stream.chunks) == 3  # role, finish, receipt


async def test_stop_inside_the_reasoning(gateway):
    g = gateway
    _, _, eos = marks(g)
    g.fake.script = lambda body: ([*g.ids("hmm"), eos], "stop")
    _, stream = await g.ask()
    assert stream.text == "" and stream.tokens(g.words) == [eos] and stream.finish == ["stop"]
    assert (stream.receipt["think_len"], stream.receipt["usage"]["visible"]) == (len(g.ids("hmm")), 1)


async def test_no_reasoning_and_no_system(start):
    g = await start(system=None)
    _, closes, eos = marks(g)
    g.fake.script = lambda body: ([closes, *g.ids("hello"), eos], "stop")
    _, stream = await g.ask()
    r = stream.receipt
    assert stream.tokens(g.words) == [closes, *g.ids("hello"), eos]
    assert (r["think_start"], r["think_len"], r["sys_start"], r["sys_len"]) == (0, 0, 0, 0)
    assert r["stream_commit"] == r["sys_commit"] == "00" * 32


@pytest.mark.parametrize("opens", [True, False])
async def test_model_opens_the_reasoning_itself(start, tmp_path, opens):
    g = await start(folder=tiny_model(tmp_path / "other", opens=False))
    first, closes, eos = marks(g)
    reply = [first, *g.ids("why"), closes, *g.ids("ok"), eos] if opens else [*g.ids("ok"), eos]
    g.fake.script, g.fake.sizes = lambda body: (reply, "stop"), [2]
    _, stream = await g.ask()
    r = stream.receipt
    assert stream.text == "ok" and stream.tokens(g.words) == ([first, closes, *g.ids("ok"), eos] if opens else reply)
    assert (r["think_start"], r["think_len"]) == ((r["prompt_len"] + 1, 3) if opens else (0, 0))
    assert r["visible_commit"] == visible(stream.tokens(g.words))


@pytest.mark.parametrize("bad", [b"\xe4\xbd", b"ab\xe4z\xff", b"\xed\xa0\x80q"])
async def test_bytes_that_are_no_text(gateway, bad):
    g = gateway
    _, closes, eos = marks(g)
    g.fake.script = lambda body: ([closes, *g.ids("hello"), *bad, *g.ids("hello"), eos], "stop")
    _, stream = await g.ask()
    assert stream.tokens(g.words) == [closes, *g.ids("hello"), *bad, *g.ids("hello"), eos] and stream.receipt["framing"] == "bytes-v1"
    assert stream.rest and (stream.text.encode() + stream.rest) == b"hello" + bad + b"hello"
    _, plain = await g.ask(shake=False)  # A client that reads no frames gets the rest of the text, too.
    assert plain.text == (b"hello" + bad + b"hello").decode(errors="replace") and plain.receipt["framing"] == "unsupported" and not plain.rest
    assert plain.receipt["visible_commit"] == stream.receipt["visible_commit"]


async def test_temperature_and_seed_reach_the_engine(gateway):
    g = gateway
    g.fake.script = lambda body: (g.ids("ab"), "length")
    for given, units in (0, 0), (0.7, 179), (1, 256), (1.25, 320), (..., 256), (None, 256):
        _, stream = await g.ask(temperature=given, max_tokens=2)
        body = g.fake.bodies[-1]
        assert stream.receipt["temperature"] == units and body["temperature"] == 0 and body["stop_token_ids"] == g.model.stops
        assert body.get("vllm_xargs") == ({"fl2_seed": stream.receipt["seed"], "fl2_temperature256": units} if units else None)
        assert (body["top_p"], body["top_k"], body["min_p"], body["repetition_penalty"]) == (1, 0, 0, 1)


async def test_two_tokens_at_each_others_number(start, tmp_path):
    """[upstream] swap: vLLM's checkpoint has a and b the other way round, and nobody else notices."""
    folder = tiny_model(tmp_path / "numbered")
    (folder / "numbers.json").write_text('{"swap": [98, 97]}')
    plain, g = await start(state="plain"), await start(folder=folder, upstream={"swap": [97, 98]})
    vllms = lambda tokens: [{97: 98, 98: 97}.get(token, token) for token in tokens]
    asked = [{"role": "user", "content": "abba, a or b?"}]
    for sizes in [1], [3]:
        for one, tokens in (plain, g.ids("ab</think>abba")), (g, vllms(g.ids("ab</think>abba"))):
            one.fake.sizes, one.fake.script = sizes, lambda body, tokens=tokens: (tokens, "length")
        (_, first), (_, second) = [await one.ask(messages=asked, temperature=1) for one in (plain, g)]
        assert first.text == second.text == "abba"
        given, renumbered = plain.fake.bodies[-1], g.fake.bodies[-1]
        assert renumbered["prompt"] == vllms(given["prompt"]) != given["prompt"] and renumbered["stop_token_ids"] == given["stop_token_ids"]
        assert renumbered["vllm_xargs"]["fl2_swap"] == "97,98" and "fl2_swap" not in given["vllm_xargs"]
    for wrong in [97], [97, 97], [97, 98, 99], ["97", "98"], [-1, 5]:
        with pytest.raises(ValueError, match="swap"):
            await start(folder=folder, upstream={"swap": wrong})
    for place, swap in (None, [97, 98]), (folder, []), (folder, [97, 99]):
        with pytest.raises(ValueError, match="number the tokens differently"):
            await start(folder=place, upstream={"swap": swap})


REFUSED = [
    ("top_p", 0.9), ("top_k", 40), ("min_p", 0.1), ("presence_penalty", 0.5), ("frequency_penalty", 1), ("repetition_penalty", 1.1),
    ("logit_bias", {"5": 1}), ("stop", ["\n"]), ("stop", "x"), ("n", 2), ("seed", 7), ("logprobs", True), ("top_logprobs", 3),
    ("tools", [{"type": "function"}]), ("tool_choice", "auto"), ("response_format", {"type": "json_object"}), ("temperature", 1.3),
    ("temperature", -0.1), ("temperature", 1e308), ("temperature", 10**400), ("temperature", "1"), ("temperature", True), ("max_tokens", 0),
    ("max_tokens", 1.5), ("messages", []), ("vllm_xargs", {"fl2_seed": "00"}), ("anything", 1), ("stream", "yes"), ("ignore_eos", True),
    ("messages", [{"role": "tool", "content": "x"}]), ("messages", [{"role": "user", "content": [{"type": "text", "text": "x"}]}]),
    ("messages", [{"role": "user", "content": "x"}, {"role": "assistant", "content": "y", "tool_calls": [{}]}]),
    ("messages", [{"role": "user", "content": "\ud800"}]),
]  # fmt: skip


async def test_refusals_name_their_field(gateway):
    g = gateway
    for name, value in REFUSED:
        status, error = await g.ask(**{name: value})
        assert status == 400 and error["param"].startswith(name) and error["type"] == "invalid_request_error", (name, value, error)
    assert not g.fake.bodies
    status, error = await g.ask(model="gpt-9")
    assert (status, error["code"]) == (404, "model_not_found")
    status, error = await g.ask("word " * 9000)
    assert (status, error["code"]) == (400, "context_length_exceeded")
    neutral = dict(top_p=1.0, n=1, stop=None, tools=[], logit_bias={}, seed=None, user="u", tool_choice="none", presence_penalty=0.0)
    status, _ = await g.ask(max_tokens=3, **neutral)
    assert status == 200


async def test_several_turns(gateway):
    g = gateway
    g.fake.script = lambda body: (g.ids("a"), "length")
    talk = [
        {"role": "user", "content": "one"},
        {"role": "assistant", "content": "plan</think>two", "refusal": None, "tool_calls": None},
        {"role": "user", "content": "three"},
    ]
    _, stream = await g.ask(messages=talk, max_tokens=1)
    assert stream.receipt["usage"]["prompt_public"] == len(g.ids("<bos><U>one<A>two<eos><U>three<A><think>\n"))


async def test_hands_serve_once(gateway):
    g = gateway
    g.fake.script = lambda body: (g.ids("a"), "length")
    status, many = await g.get("/v1/fp/hands?n=5")
    assert status == 200 and len({x["hand_id"] for x in many["hands"]}) == 5
    hand = many["hands"][0]["hand_id"]

    async def use(hand, nonce="11" * 32, headers=None):
        fp = {} if headers else {"fp": {"hand_id": hand, "client_nonce": nonce}}
        body = {"model": "tiny-r1", "messages": [{"role": "user", "content": "x"}], "max_tokens": 1} | fp
        async with await g.call("POST", "/v1/chat/completions", json=body, headers=headers or {}) as answer:
            return answer.status, await answer.json()

    assert (await use(hand))[0] == 200
    status, said = await use(hand)
    assert (status, said["error"]["code"]) == (409, "hand_spent")
    for wrong in "0" * 74, hand[:-1] + ("0" if hand[-1] != "0" else "1"), "x", 5:
        assert (await use(wrong))[0] == 400
    assert (await use(many["hands"][1]["hand_id"], "11" * 31))[0] == 400
    status, said = await use(None, headers={"X-FP-Hand": many["hands"][2]["hand_id"], "X-FP-Nonce": "22" * 32})
    assert status == 200 and said["fp_receipt"]["client_nonce"] == "22" * 32
    object.__setattr__(g.service.config.access, "hand_s", -5)
    g.service.hands.life = -5
    status, said = await use((await g.hand())["hand_id"])
    assert status == 400 and "expired" in said["error"]["message"]


async def test_client_leaves(gateway):
    g, thought = gateway, "a long secret thought " * 50
    g.fake.script, g.fake.pause = lambda body: (g.ids(thought), "length"), 0.005
    body = {"model": "tiny-r1", "messages": [{"role": "user", "content": "x"}], "stream": True, "max_tokens": 1000}
    answer = await g.call("POST", "/v1/chat/completions", json=body)
    await asyncio.sleep(0.2)
    req_id = answer.headers["X-FP-Req-Id"]
    answer.close()
    for _ in range(100):
        await asyncio.sleep(0.02)
        if g.fake.aborted:
            break
    assert g.fake.aborted == 1
    status, receipt = await g.get(f"/v1/fp/receipts/{req_id}")
    assert status == 200 and receipt["finish_reason"] == "cancelled" and 0 < receipt["think_len"] < 1000
    assert (await g.get(f"/v1/fp/receipts/{req_id}", token="another"))[0] == 404


async def test_upstream_faults(gateway):
    g = gateway
    _, closes, _ = marks(g)
    g.fake.script = lambda body: ([*g.ids("plan"), closes, *g.ids("hello" * 9)], "length")
    g.fake.status = 500
    status, error = await g.ask()
    assert (status, error["code"]) == (502, "upstream_error") and "input" not in error["message"]
    g.fake.status = 200
    for name in "cut_after", "error_after":
        setattr(g.fake, name, 7)
        status, stream = await g.ask()
        assert status == 200 and stream.errors[0]["code"] == "upstream_error" and stream.done and "broke" not in str(stream.errors)
        assert stream.receipt["finish_reason"] == "error" and stream.receipt["reply_len"] == 7 and len(stream.tokens(g.words)) == 3
        assert (await g.ask(stream=False))[0] == 502
        setattr(g.fake, name, None)
    g.fake.script = lambda body: (g.ids("hm"), "stop")  # vLLM says that it stopped, but on no stop token.
    assert (await g.ask())[1].receipt["finish_reason"] == "error"


async def test_silence_while_hidden(start):
    g = await start(server={"keepalive_s": 0.05})
    g.fake.script, g.fake.pause = lambda body: (g.ids("x" * 60), "length"), 0.01
    body = {"model": "tiny-r1", "messages": [{"role": "user", "content": "x"}], "stream": True, "max_tokens": 60}
    answer = await g.call("POST", "/v1/chat/completions", json=body)
    raw, times = b"", []
    async for data in answer.content.iter_any():
        raw += data
        times += [time.monotonic()] * (data == b": keep-alive\n\n")
    stream = Stream(raw)
    assert stream.receipt["think_len"] == 60 and stream.comments >= 5 and len(stream.chunks) == 3
    assert all(0.03 < b - a < 0.2 for a, b in zip(times, times[1:]))


async def test_passthrough(start):
    g = await start(system=None, access={"passthrough": True, "default_mode": "passthrough"})
    body = {"model": "tiny-r1", "messages": [], "top_p": 0.5, "tools": [{"x": 1}]}
    async with await g.call("POST", "/v1/chat/completions", json=body) as answer:
        said = await answer.json()
    assert said["echo"] == body | {"model": "served"} and "fp_receipt" not in said
    g.fake.script = lambda body: (g.ids("a"), "length")
    assert (await g.ask(max_tokens=1))[1].receipt["reply_len"] == 1
    closed = await start(state="closed")
    async with await closed.call("POST", "/v1/chat/completions", json=body, headers={"X-FP-Mode": "passthrough"}) as answer:
        assert answer.status == 403
    with pytest.raises(ValueError, match="cannot share"):
        await start(access={"passthrough": True}, state="third")


async def test_key_rotation(gateway):
    g = gateway
    g.fake.script = lambda body: (g.ids("a"), "length")
    _, before = await g.ask(max_tokens=1)
    old, old_sha = g.service.keys.key_id, g.service.profile_sha256
    from fl2serve.keys import Keys

    new = Keys(g.service.state / "keys").rotate()
    assert g.service.keys.refresh() and not g.service.keys.refresh()
    g.service.publish()
    _, after = await g.ask(max_tokens=1)
    assert before.receipt["key_id"] == old != new == after.receipt["key_id"]
    assert before.receipt["profile_sha256"] == old_sha != after.receipt["profile_sha256"]
    _, profile = await g.get("/v1/fp/profile")
    assert set(profile["receipt_keys"]) == {old, new}
    async with await g.call("GET", f"/v1/fp/profile/{old_sha}") as answer:
        assert hashlib.sha256(await answer.read()).hexdigest() == old_sha


async def test_private_files_and_versions(start, tmp_path):
    g = await start()
    g.fake.script = lambda body: (g.ids("a"), "length")
    await g.ask(max_tokens=1)
    for path in (tmp_path / "state").rglob("*"):
        assert path.stat().st_mode & 0o077 == 0, path
    again = await start()  # A second worker, or a restart, has the same salts and keys.
    assert again.service.profile == g.service.profile
    hand = (await g.hand())["hand_id"]
    body = {"model": "tiny-r1", "messages": [{"role": "user", "content": "x"}], "max_tokens": 1, "fp": {"hand_id": hand, "client_nonce": "11" * 32}}
    again.fake.script = g.fake.script
    answers = await asyncio.gather(*[x.call("POST", "/v1/chat/completions", json=body) for x in (again, g, again, g)])
    assert sorted(x.status for x in answers) == [200, 409, 409, 409]
    with pytest.raises(ValueError, match="another text"):
        await start(system="changed")
    with pytest.raises(ValueError, match="no control tokens"):
        await start(system="a<U>b", state="other")


async def test_known_clients(start):
    g = await start(access={"clients": {"acme": hashlib.sha256(b"client-a").hexdigest()}})
    g.fake.script = lambda body: (g.ids("a"), "length")
    assert (await g.ask(max_tokens=1))[0] == 200
    g.token = "stranger"
    assert (await g.get("/v1/fp/hands"))[0] == 401
