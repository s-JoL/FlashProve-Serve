"""Chats: their turns stay together from the request to the bundle, and the SDK judges them from its own records."""

import asyncio
import json
import os
import shlex
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import pytest
import pytest_asyncio
from conftest import DEEPSEEK, SECRET, tiny_model
from fake_nested import nest
from fake_provers import words
from fl2serve import chat, store, witness
from fl2serve.audit import Pool, deal, fl2_line, trees
from fl2serve.config import Model as Settings
from fl2serve.model import Model
from fl2serve.store import Served
from fl2serve.wire import common, read_hzin, sha256_hex
from fl2serve_client import Audit, ChatAudit, FL2Verifier, HiddenZKVerifier, Record, Tools, chat_turns
from fl2serve_client.client import Client
from fl2serve_client.fetch import Audits
from fl2serve_client.profile import Profile
from fl2serve_client.tools import read_export
from fl2serve_client.verdict import CheckFailed, Unsettled
from test_audit import RULES, say

CLIENT = Path(__file__).resolve().parents[2] / "client"
NESTED = [sys.executable, str(Path(__file__).with_name("fake_nested.py"))]
KEYS = {"program_key": "0x" + "11" * 32, "nested_program_key": "0x" + "22" * 32}
QUESTIONS = "Where is my refund? I asked twice.", "And the smaller one?", "Which of the two is larger, and why is that so?", "Why?"


@dataclass(frozen=True)
class FromTheProof(FL2Verifier):
    """fake_nested.py's proof is the export itself."""

    def verify(self, profile, folder, number, own=None, line=None):
        return read_export(json.loads((folder / "proof").read_bytes()), number, profile, True)


@dataclass(frozen=True)
class FromTheValues(HiddenZKVerifier):
    """The stand-in for a PLONK proof is its public bytes. The blocks come from fl2hz itself if FL2SERVE_FL2HZ names it."""

    program: str = KEYS["nested_program_key"]

    def _verify(self, proof, public_values, key):
        assert key == self.program
        if proof.read_bytes()[:32] != public_values:
            raise CheckFailed("hidden_proof_rejected")


FL2HZ = os.environ.get("FL2SERVE_FL2HZ", f"{shlex.quote(sys.executable)} {shlex.quote(str(CLIENT / 'tests/fake_fl2hz.py'))}")
TOOLS = Tools(FromTheProof(("none",)), FromTheValues(tuple(shlex.split(FL2HZ))))


class World:
    """A gateway whose key nests chats, its pool, and SDK clients with records of their own."""

    def __init__(self, g, root):
        self.g, self.root = g, root
        self.pool = Pool(g.service.config, g.service.store, g.model.stops, g.model.forbidden_sys, g.model.forbidden_think, g.model.opening)
        shutil.copytree(root / "model", root / "pinned", dirs_exist_ok=True)
        (root / "pinned/profile.json").write_bytes(g.service.profile)
        self.profile = Profile.load(root / "pinned")

    async def use(self, step, who="client-a"):
        def run():
            with Client(self.g.url, self.profile, self.root / who, api_key=who) as client:
                return step(client)

        return await asyncio.to_thread(run)

    async def talk(self, name="a", questions=QUESTIONS, who="client-a", thoughts=None, begin=(), first=0):
        """Asks the questions as turns of one chat. Gives the turns' req_ids and the messages so far."""
        messages, found = [*begin], []
        for turn, question in enumerate(questions, first):
            thought = f"thought {turn} of {name}, at some length" if thoughts is None else thoughts[turn - first]
            say(self.g, thought, f"\n\nanswer {turn}")
            messages.append({"role": "user", "content": question})
            place = {"temperature": (0.7, 1, 0)[turn % 3]} | ({"chat": name, "turn": turn} if name else {})
            answer = await self.use(lambda client: client.chat.completions.create(messages=[*messages], max_tokens=99, **place), who)
            messages.append({"role": "assistant", "content": answer.choices[0].message.content})
            found.append(answer.stage1.receipt["req_id"])
        return found, messages

    async def judge(self, req_ids, name="a", who="client-a"):
        """Challenge, one round, and the chat's verdict from the client's records and the bundles that it fetched."""
        audit_id = await self.use(lambda client: Audits(client).challenge(req_ids), who)
        assert await self.pool.round()
        turns = chat_turns(self.root / who, name)
        await self.use(lambda client: Audits(client).wait(audit_id, 1), who)
        folders = await self.use(lambda client: [Audits(client).fetch(audit_id, record) for _, record in turns], who)
        audit = ChatAudit(self.profile, [(n, record, folder) for (n, record), folder in zip(turns, folders)], TOOLS)
        return await asyncio.to_thread(audit.verify), folders

    async def served(self, req_ids):
        return [await self.g.service.store.ask(store.load(x)) for x in req_ids]

    async def states(self):
        return await self.g.service.store.ask(store.counts)


@pytest_asyncio.fixture
async def world(start, monkeypatch, tmp_path):
    async def make(system=SECRET, keys=KEYS, clients=None, **rules):
        rules = RULES | {"prove": [*NESTED, "prove", "{requests}", "{out}"], "hide_nested": [*NESTED, "hide", "{input}", "{proof}"]} | rules
        g = await start(system=system, access={"clients": clients or {}}, audit=rules | {"slot_tokens": 1280}, profile={"hidden_zk": keys})
        monkeypatch.setenv("FAKE_VOCABULARY", str(g.model.vocabulary))
        monkeypatch.setenv("PYTHONPATH", str(CLIENT))
        return World(g, tmp_path)

    return make


def lines_of(world):
    """The batches of the only round, as the prover got them. A round that succeeds erases them, so the test keeps its private part."""
    return [[json.loads(x) for x in path.read_text().splitlines()] for path in sorted((world.g.service.state / "rounds").glob("*/private/*/requests.jsonl"))]


@pytest.fixture
def kept(monkeypatch):
    """Rounds keep their private part."""
    erase = shutil.rmtree
    monkeypatch.setattr("fl2serve.audit.shutil.rmtree", lambda path, *more, **named: Path(path).name == "private" or erase(path, *more, **named))


async def test_four_turns(world, kept):
    """One FL2 batch, one HiddenZK proof, h > 0 from the second turn on, and VERIFIED from the client's records."""
    w = await world()
    req_ids, _ = await w.talk()
    report, folders = await w.judge(req_ids)
    assert report.verdict == "VERIFIED", json.dumps(report.as_dict())
    rows, served = [*report.facts["turns"].values()], await w.served(req_ids)
    sharing = [min(common(a.prompt, b.prompt), len(a.prompt) - 2) // 32 * 32 for a, b in zip(served, served[1:])]
    assert [x["shared_tokens"] for x in rows] == [0, *sharing] and min(sharing) >= 64
    heads = [json.loads((x / "bundle.json").read_text()) for x in folders]
    assert {x["v"] for x in heads} == {2} and sorted(x["index"] for x in heads) == [0, 1, 2, 3] and len(heads[0]["digests"]) == 4
    assert len({x["files"]["fl2/proof"] for x in heads}) == len({x["files"]["hidden.plonk"] for x in heads}) == 1

    # The bill is that of version 1: each turn has its own six fields, and the chat has their sum.
    assert [x["usage"] for x in rows] == [x.signed["usage"] for x in served]
    assert [x["usage"]["total"] for x in rows] == [len(x.prompt) + len(x.reply) for x in served]
    assert report.facts["usage"]["total"] == sum(len(x.prompt) + len(x.reply) for x in served)

    # The guest reads the system prompt once, and a thought for each turn.
    (path,) = (w.g.service.state / "rounds").glob("*/private/hidden.hzin")
    count, *texts = read_hzin(path.read_bytes())
    texts, system = texts[: int.from_bytes(count, "little")], [*w.g.service.system.tokens]
    assert [x[:4] for x in texts] == [words([1]), *[words([3])] * 4] and texts[0][40:] == words(system)

    # Nothing public shows a hidden token.
    everything = b"".join(x.read_bytes() for folder in folders for x in folder.rglob("*") if x.is_file())
    for tokens in system, *(x.reply[: x.signed["think_len"]] for x in served):
        for form in words(tokens), words(tokens[:4]), json.dumps(tokens)[1:-1].encode(), w.g.model.tokenizer.decode(tokens).encode():
            assert form not in everything


async def test_a_nested_batch_has_one_client(world, kept):
    """Two clients that give a chat the same name, one that has a single turn, and requests of no chat."""
    w = await world(batch_requests=8)
    mine, _ = await w.talk("same", QUESTIONS[:2])
    theirs, _ = await w.talk("same", QUESTIONS[:2], who="client-b")
    single, _ = await w.talk("one-turn", QUESTIONS[:1], who="client-b")
    plain, _ = await w.talk(None, QUESTIONS[:1], who="client-c")
    for who, req_ids in ("client-a", mine), ("client-b", theirs + single), ("client-c", plain):
        await w.use(lambda client: Audits(client).challenge(req_ids), who)
    assert await w.pool.round() and await w.states() == {"ready": 6}
    batches = lines_of(w)
    assert sorted(len(x) for x in batches) == [1, 2, 3]
    chats = [{x.get("chat") for x in batch} for batch in batches]
    assert len({*chats[0], *chats[1], *chats[2]} - {None}) == 4
    owner = {x.signed["seed"]: x.client for x in await w.served(mine + theirs + single + plain)}
    assert [len({owner[x["seed"]] for x in batch}) for batch in batches] == [1, 1, 1]


async def test_authenticated_rotation_with_same_name(world, kept):
    clients = {name: sha256_hex(name.encode()) for name in ("client-a", "client-b")}
    w = await world(batch_requests=2, round_batches=1, dispatch="round_robin", clients=clients)
    first, _ = await w.talk("same", QUESTIONS[:2])
    later, _ = await w.talk("second", QUESTIONS[:2])
    other, _ = await w.talk("same", QUESTIONS[:2], who="client-b")
    for who, ids in ("client-a", first + later), ("client-b", other):
        await w.use(lambda client: Audits(client).challenge(ids), who)
    # A single challenge may give multiple requests the same queue time.
    # In that case req_id breaks ties. The whole winning chat must be
    # serviced first, then client-b, then client-a's other chat.
    queued = await w.g.service.store.ask(lambda db: dict(db.execute(
        "SELECT req_id, queued FROM proofs WHERE state = 'queued'"
    )))
    assert set(queued) == set(first + later + other)
    assert max(queued[k] for k in first) <= min(queued[k] for k in later)
    early, late = sorted((first, later), key=lambda ids: min((queued[k], k) for k in ids))
    for wanted in early, other, late:
        assert await w.pool.round()
        for req_id in wanted:
            assert await w.g.service.store.ask(store.place(req_id))
    assert await w.states() == {"ready": 6}
    expected = {frozenset(x.signed["seed"] for x in await w.served(ids)) for ids in (first, later, other)}
    assert {frozenset(x["seed"] for x in batch) for batch in lines_of(w)} == expected


async def test_a_chat_is_audited_whole(world):
    w = await world()
    req_ids, messages = await w.talk(questions=QUESTIONS[:3])
    other, _ = await w.talk("b", QUESTIONS[:1])
    with pytest.raises(Unsettled):
        await w.use(lambda client: Audits(client).challenge([req_ids[2], other[0]]))
    async with await w.g.call("POST", "/v1/audits/challenge", json={"items": [{"req_id": req_ids[2]}]}) as answer:
        said = (await answer.json())["error"]
    assert (answer.status, said["code"], said["missing"]) == (422, "chat_incomplete", req_ids[:2]) and not await w.states()
    report, _ = await w.judge(req_ids)
    assert report.verdict == "VERIFIED"
    # The chat goes on. What was proved stays as it is and is not charged again.
    more, _ = await w.talk(questions=QUESTIONS[3:], begin=messages, first=3)
    async with await w.g.call("POST", "/v1/audits/challenge", json={"items": [{"req_id": x} for x in req_ids + more]}) as answer:
        said = await answer.json()
    assert said["tokens"] == (await w.served(more))[0].signed["usage"]["total"] and [x["state"] for x in said["items"]] == ["ready"] * 3 + ["queued"]
    report, folders = await w.judge(req_ids + more)
    assert report.verdict == "VERIFIED" and [x["shared_tokens"] > 0 for x in report.facts["turns"].values()] == [False, True, True, False]
    assert len({json.loads((x / "bundle.json").read_text())["files"]["fl2/proof"] for x in folders}) == 2


async def test_a_round_takes_all_turns(world):
    """The round has room for two requests. The chat's other turns come along, and what arrived after it waits."""
    w = await world(batch_requests=2, round_batches=1)
    req_ids, _ = await w.talk()
    plain, _ = await w.talk(None, QUESTIONS[:2])
    for wanted in req_ids, plain:
        await w.use(lambda client: Audits(client).challenge(wanted))
    assert await w.pool.round() and await w.states() == {"ready": 4, "queued": 2}
    assert (await w.served(req_ids))[3].chat == "a" and (await w.served(plain))[0].chat is None


async def test_turns_are_forgotten_with_their_requests(world):
    w = await world()
    req_ids, _ = await w.talk(questions=QUESTIONS[:2])
    count = lambda db: db.execute("SELECT COUNT(*) FROM turns").fetchone()[0]
    assert await w.g.service.store.ask(count) == 2
    await w.g.service.store.ask(store.purge(w.g.service.config.audit, time.time() + 8 * 86400))
    assert await w.g.service.store.ask(count) == 0 and await w.served(req_ids) == [None, None]


async def test_turns_fail_together(world, monkeypatch):
    """A turn that hides nothing needs no HiddenZK proof, and still waits for the turns that do."""
    w = await world(system=None)
    req_ids, _ = await w.talk(questions=QUESTIONS[:2], thoughts=["deep thought", ""])
    plain, _ = await w.talk(None, QUESTIONS[:1], thoughts=[""])
    await w.use(lambda client: Audits(client).challenge(req_ids + plain))
    monkeypatch.setenv("FAKE_HIDE", "fail")
    assert await w.pool.round() and await w.states() == {"queued": 2, "ready": 1}
    monkeypatch.delenv("FAKE_HIDE")
    report, folders = await w.judge(req_ids)
    assert report.verdict == "VERIFIED", json.dumps(report.as_dict())
    assert [json.loads((x / "bundle.json").read_text())["v"] for x in folders] == [2, 1] and (folders[1] / "fl2/receipt").exists()


async def test_a_failed_audit_can_be_asked_for_again(world, monkeypatch):
    """The client's own call finds the audit that waits or is ready, and opens a new one behind those that failed. The tokens are charged once."""
    w = await world(attempts=1)
    req_ids, _ = await w.talk(questions=QUESTIONS[:2])
    challenge = lambda: w.use(lambda client: Audits(client).challenge(req_ids))
    opened = lambda: w.g.service.store.ask(lambda db: [x[0] for x in db.execute("SELECT tokens FROM audits ORDER BY tokens DESC")])
    monkeypatch.setenv("FAKE_HIDE", "fail")
    for count in 1, 2:
        await challenge(), await challenge()
        assert len(await opened()) == count and await w.pool.round() and await w.states() == {"failed": 2}
    monkeypatch.delenv("FAKE_HIDE")
    report, _ = await w.judge(req_ids)
    assert report.verdict == "VERIFIED" and await w.states() == {"ready": 2}
    first, *more = await opened()
    assert first > 0 and more == [0, 0] and isinstance(await challenge(), str) and len(await opened()) == 3


async def test_no_turn_is_laid_on_an_earlier_thought(world, monkeypatch):
    """A client can guess at a thought in the next prompt. The rows that a turn shares must not tell it that it was right."""
    thought = "The user wants the refund of order 7319, which the shop has lost. I can't say so."
    for rule, count, state in ("", "a", "ready"), ("all", "b", "failed"):
        monkeypatch.setenv("FAKE_NEST", rule)
        w = await world(attempts=1)
        first, messages = await w.talk(count, QUESTIONS[:1], thoughts=[thought])
        messages[-1] = {"role": "assistant", "content": "<think>\n" + thought}
        second, _ = await w.talk(count, QUESTIONS[1:2], begin=messages, first=1)
        a, b = await w.served(first + second)
        assert common(a.prompt + a.reply, b.prompt) >= len(a.prompt) + 32
        audit_id = await w.use(lambda client: Audits(client).challenge(first + second))
        assert await w.pool.round()
        items = (await w.g.get(f"/v1/audits/{audit_id}"))[1]["items"]
        assert {(x["state"], x.get("error")) for x in items} == {(state, "fl2_shares_too_much" if rule else None)}


async def test_a_batch_takes_the_rows_of_its_slots(world):
    """Chats that need more go into two batches: FL2 can't prove one that is too full."""
    assert (await world(batch_requests=1)).pool.tokens == 1280 and (await world(batch_requests=3, batch_tokens=2000)).pool.tokens == 2000
    assert (await world(keys={"program_key": KEYS["program_key"]})).pool.tokens == 1 << 20


async def test_an_edited_history_shares_less(world):
    """The second question was changed before the third was asked: what the prompts still have in common is shared, and nothing else."""
    w = await world()
    first, messages = await w.talk(questions=QUESTIONS[:2])
    messages[2] = {"role": "user", "content": "Something else entirely, please."}
    second, _ = await w.talk(questions=QUESTIONS[2:3], begin=messages, first=2)
    report, _ = await w.judge(first + second)
    assert report.verdict == "VERIFIED", json.dumps(report.as_dict())
    a, b, c = await w.served(first + second)
    shared = [x["shared_tokens"] for x in report.facts["turns"].values()]
    assert shared[2] == common(b.prompt, c.prompt) // 32 * 32 < len(b.prompt) - 32 and shared[1] == (len(a.prompt) - 2) // 32 * 32


async def test_altered_bundles_of_a_chat(world):
    """An altered later turn is REJECTED by name. A block for the wrong number of shared rows is in no proof."""
    w = await world()
    req_ids, _ = await w.talk(questions=QUESTIONS[:3])
    report, folders = await w.judge(req_ids)
    records = chat_turns(w.root / "client-a", "a")
    head = json.loads((folders[2] / "bundle.json").read_text())
    judged = lambda: ChatAudit(w.profile, [(n, record, folder) for (n, record), folder in zip(records, folders)], TOOLS).verify()
    assert judged().verdict == "VERIFIED"
    for change, reason in ({"index": 1}, "digest_not_listed"), ({"v": 1}, "version_without_shared_rows"):
        (folders[2] / "bundle.json").write_text(json.dumps(head | change))
        report = judged()
        assert report.verdict == "REJECTED" and report.reasons == [f"turn 2: {reason}"]
    export = json.loads((folders[2] / "fl2/proof").read_text())
    (line,), number = export["lines"], head["number"]
    for change in -1, 1, -line["depths"][number]:  # The verifier exports another depth than the provider proved with.
        depths = [x + change * (i == number) for i, x in enumerate(line["depths"])]
        proof = json.dumps(export | {"lines": [line | {"depths": depths}]}).encode()
        (folders[2] / "fl2/proof").write_bytes(proof)
        (folders[2] / "bundle.json").write_text(json.dumps(head | {"files": head["files"] | {"fl2/proof": sha256_hex(proof)}}))
        report = judged()
        assert report.verdict == "REJECTED" and report.reasons == ["turn 2: digest_not_listed"]


async def test_a_key_that_does_not_nest(world, kept):
    """Without nested_program_key a chat is dealt, asked for and proved as so many requests of version 1."""
    w = await world(keys={"program_key": KEYS["program_key"]}, prove=RULES["prove"], batch_requests=3)
    req_ids, _ = await w.talk()
    audit_id = await w.use(lambda client: Audits(client).challenge(req_ids))
    assert await w.pool.round() and await w.states() == {"ready": 4}
    assert [len(x) for x in lines_of(w)] == [3, 1] and not any({"chat", "common"} & x.keys() for batch in lines_of(w) for x in batch)
    record = chat_turns(w.root / "client-a", "a")[3][1]
    folder = await w.use(lambda client: Audits(client).fetch(audit_id, record))
    assert json.loads((folder / "bundle.json").read_text())["v"] == 1


async def test_a_key_that_nests_without_the_second_program_key(world, monkeypatch):
    """FL2's key can nest, so its verifier exports depths. A provider whose profile has version 1 alone sends flat requests, and version 1 holds for them.
    They all begin with the same system prompt, which none may share."""
    w = await world(keys={"program_key": KEYS["program_key"]})
    req_ids, _ = await w.talk(None, QUESTIONS[:3])
    served = await w.served(req_ids)
    assert min(common(a.prompt, b.prompt) for a, b in zip(served, served[1:])) >= 64
    monkeypatch.setattr("test_chats.TOOLS", Tools(TOOLS.fl2, FromTheValues(TOOLS.hidden_zk.command, program=KEYS["program_key"])))
    audit_id = await w.use(lambda client: Audits(client).challenge(req_ids))
    assert await w.pool.round() and await w.states() == {"ready": 3}
    for record in [Record(path) for path in (w.root / "client-a").iterdir() if (path / "stage1.json").is_file()]:
        folder = await w.use(lambda client: Audits(client).fetch(audit_id, record))
        (line,), head = json.loads((folder / "fl2/proof").read_text())["lines"], json.loads((folder / "bundle.json").read_text())
        assert head["v"] == 1 and line["depths"][head["number"]] == 0
        report = await asyncio.to_thread(Audit(w.profile, record, folder, TOOLS).verify)
        assert report.verdict == "VERIFIED", json.dumps(report.as_dict())


async def test_version_1_has_no_turn_that_shares_rows(world):
    w = await world()
    req_ids, _ = await w.talk(questions=QUESTIONS[:2])
    prove, seen = w.pool.prove, []

    async def watched(private, public, members):
        lines, export = await prove(private, public, members)
        seen.append((export, [*zip(members, lines)]))
        return lines, export

    w.pool.prove = watched
    await w.judge(req_ids)
    ((export, members),) = seen
    build = lambda members, **more: witness.build([(export, members)], w.g.model.forbidden_sys, w.g.model.forbidden_think, **more)[0]
    first = [x for x in members if x[0].req_id == req_ids[0]]
    assert (build(members), build(first), build(first, nests=False)) == (2, 2, 1)
    with pytest.raises(ValueError, match="shares rows"):
        build(members, nests=False)


async def test_without_the_second_program(world):
    w = await world(hide_nested=[], attempts=1)
    req_ids, _ = await w.talk(questions=QUESTIONS[:2])
    async with await w.g.call("POST", "/v1/audits/challenge", json={"items": [{"req_id": x} for x in req_ids]}) as answer:
        audit_id = (await answer.json())["audit_id"]
    await w.pool.round()
    items = (await w.g.get(f"/v1/audits/{audit_id}"))[1]["items"]
    assert {(x["state"], x["error"]) for x in items} == {("failed", "hidden_zk_missing")}


def served(req_id, prompt, reply=8, client="a", chat=None, turn=0):
    return Served(req_id, client, json.dumps({"seed": "0" * 64, "temperature": 0}).encode(), prompt, [1] * reply, None, b"", chat, turn)


def test_how_requests_are_dealt():
    """Without chats, or under a key that does not nest, first fit as ever. A chat counts as one slot for each of its trees."""
    line = [*range(1000)]
    plain = [served(str(i), line[:50], client=str(i % 2)) for i in range(5)]
    names = lambda batches: [[x.req_id for x in batch] for batch in batches]
    assert names(deal(plain, 3, 1 << 20)) == names(deal(plain, 3, 1 << 20, 2)) == [["0", "1", "2"], ["3", "4"]]
    turns = [served(f"t{i}", line[: 100 * (i + 1)], chat="x", turn=i) for i in range(3)]
    mixed = [turns[2], plain[0], turns[0], plain[1], turns[1]]
    assert names(deal(mixed, 3, 1 << 20)) == [["t2", "0", "t0"], ["1", "t1"]]
    assert names(deal([*turns[::-1], served("own", line[:9]), served("other", line[:9], client="b")], 2, 1 << 20, 2)) == [["t0", "t1", "t2", "own"], ["other"]]
    assert trees(turns, 2, 1 << 30) == [32 * 5 + (32 * 8 - 96) + (32 * 11 - 192)]  # Turn 1 shares 98 // 32 spans, and turn 2 198 // 32.
    assert trees(turns, 2, 400) == [320, 352] and len(deal([*turns, served("own", line[:9])], 2, 1 << 20, 2, 400)) == 2
    assert deal(turns, 1, 10, 2, 400) == [turns]  # FL2 will refuse it, but it is not torn apart.


def test_request_lines():
    turn = served("0", [*range(40)], chat="x", turn=3)
    first, plain = fl2_line(turn, [1], 2), fl2_line(turn, [1])
    assert first == plain | {"chat": first["chat"], "common": 38} and set(plain) == {"prompt", "reply", "seed", "temperature", "stops"}
    assert first["chat"] == fl2_line(served("1", [5], chat="x"), [1], 2)["chat"] != fl2_line(served("0", [5], chat="x", client="b"), [1], 2)["chat"]
    alone = [fl2_line(served(name, [5]), [1], 2)["chat"] for name in ("0", "1")]  # A request of no chat is laid with no other.
    assert len({*alone, first["chat"]}) == 3


@pytest.mark.parametrize("fp, param", [
    ({"chat": "a"}, "fp"), ({"turn": 0}, "fp"), ({"chat": "", "turn": 0}, "fp.chat"), ({"chat": "a b", "turn": 0}, "fp.chat"),
    ({"chat": "a" * 65, "turn": 0}, "fp.chat"), ({"chat": 5, "turn": 0}, "fp.chat"), ({"chat": "a", "turn": -1}, "fp.turn"),
    ({"chat": "a", "turn": True}, "fp.turn"), ({"chat": "a", "turn": "0"}, "fp.turn"), ({"chats": "a"}, "fp"),
])  # fmt: skip
def test_malformed_places(fp, param):
    with pytest.raises(chat.ApiError) as why:
        chat.parse({"model": "m", "messages": [{"role": "user", "content": "x"}], "fp": fp}, {}, Settings(id="m"))
    assert why.value.status == 400 and why.value.body["error"]["param"] == param


def test_what_opens_a_reply(tmp_path):
    """The template of the tests writes <think> and a newline there, or nothing."""
    assert Model(Settings(id="r1", folder=tiny_model(tmp_path / "a"))).opening == 2
    assert Model(Settings(id="r1", folder=tiny_model(tmp_path / "b", opens=False))).opening == 0


@pytest.mark.skipif(not (DEEPSEEK / "tokenizer.json").exists(), reason="set FL2SERVE_MODEL to the folder of DeepSeek-R1-Distill-Llama-8B")
def test_what_opens_a_reply_of_r1():
    model = Model(Settings(id="r1", folder=DEEPSEEK))
    asked = [{"role": "user", "content": "x"}, {"role": "assistant", "content": "y"}, {"role": "user", "content": "z"}]
    first, later = model.prompt(asked[:1]), model.prompt(asked)
    assert model.opening == 2 and later[: len(first) - 2] == first[:-2] and first[-2] == model.opens
    # Four turns as the gateway renders them, laid by the rule that FL2's nest() has for "common".
    system, messages, turns = model.hidden_system(" ".join([SECRET] * 4)), [], []
    for turn, question in enumerate(QUESTIONS):
        messages.append({"role": "user", "content": question})
        public = model.prompt(messages)
        turns.append(served(str(turn), [public[0], *system, *public[1:]], chat="a", turn=turn))
        messages.append({"role": "assistant", "content": f"\n\nIt is number {turn}, and it arrives on Monday."})
    ((*laid,),) = nest([fl2_line(x, model.stops, model.opening) for x in turns])
    assert [shared for *_, shared in laid] == [0, *(len(x.prompt[:-2]) // 32 for x in turns[:3])] and laid[1][2] > 0
