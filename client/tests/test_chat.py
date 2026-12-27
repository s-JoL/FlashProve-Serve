"""A whole chat under one audit: what makes it VERIFIED, and for each thing gone wrong which verdict it ends with. Never VERIFIED."""

import csv
import json
import os
import sys
from types import SimpleNamespace

import httpx
import pytest

from conftest import FAKES, HERE, World
from fl2serve_client import ChatAudit, Client, FL2Verifier, HiddenZKVerifier, Tools, Verdict, chat_turns, choose, cli
from fl2serve_client.receipt import USAGE
from nested_provider import SPAN, NestedProvider
from provider import END, THINK_END, TOY, lay
from test_audit import flip, rehash, set_head

V, R, F = Verdict.VERIFIED, Verdict.REJECTED, Verdict.FAULT_OR_UNSETTLED
QUESTIONS = "Where is my refund, please? I have asked for it twice.", "And the smaller one? When does it come?", "Which is larger? " * 8, "Why?"


class Chats(World):
    def __init__(self, root, **options):
        self.root, self.provider = root, NestedProvider(root / "profile", **options)
        self.client = Client("http://provider.test", self.provider.profile, root / "records", transport=self.provider.transport())

    def talk(self, chat="a", questions=QUESTIONS, before=lambda turn: None, **options):
        """`before` is called with each turn's number, ahead of its question."""
        messages, answers = [], []
        for turn, question in enumerate(questions):
            before(turn)
            messages.append({"role": "user", "content": question})
            answers.append(self.client.chat.completions.create(messages=messages, chat=chat, turn=turn, **{"max_tokens": 99} | options))
            messages.append({"role": "assistant", "content": answers[-1].choices[0].message.content})
        return [self.provider.served.get(x.stage1 and x.stage1.receipt["req_id"]) for x in answers]

    def audit(self, chat="a", change=None, tools=FAKES):
        """All chats go into one batch, and one of them is checked. `change` bends a turn's files, or gives False for a bundle that is lost."""
        bundles, turns = self.provider.audit([*self.provider.served.values()]), []
        for number, record in chat_turns(self.root / "records", chat):
            files = bundles.get(record.req_id)
            lost = files is None or change is not None and change(number, files) is False
            turns.append((number, record, None if lost else lay(files, record.folder / "audit" / "aud_test")))
        return ChatAudit(self.provider.profile, turns, tools).verify()


@pytest.fixture
def chats(tmp_path):
    made = []

    def make(**options):
        made.append(Chats(tmp_path / f"world{len(made)}", **options))
        return made[-1]

    return make


def turns_of(report):
    """Each turn's verdict, as V, R or F."""
    return "".join(row["verdict"][0] for row in report.facts["turns"].values())


@pytest.mark.parametrize("temperature", [0, 0.7])
def test_a_chat_of_four_turns(chats, temperature):
    w = chats()
    served = w.talk(temperature=temperature)
    report = w.audit()
    assert (report.verdict, report.reasons, turns_of(report)) == (V, [], "VVVV")
    shared = [row["shared_tokens"] for row in report.facts["turns"].values()]
    assert shared[0] == 0 and shared == sorted(shared) and shared[1] > 0 and shared[3] > shared[1]
    for before, after, common in zip(served, served[1:], shared[1:]):  # They end ahead of the earlier thought.
        assert common <= len(before.prompt) - 1 and before.prompt[:common] == after.prompt[:common]
    # Nesting changes no count: each turn is billed for its whole history, and the chat for the sum.
    usage = [x.receipt["usage"] for x in served]
    assert [x["total"] for x in usage] == [len(x.tokens) for x in served]
    assert report.facts["usage"] == {key: sum(x[key] for x in usage) for key in USAGE} and report.facts["system_prompt"] == "v1"


def test_two_chats_in_one_batch_and_two_answers_to_one_question(chats):
    w = chats()
    w.talk("a", QUESTIONS[:2])
    w.talk("b", QUESTIONS[1:3])
    messages = [{"role": "user", "content": QUESTIONS[1]}]
    for _ in range(2):
        w.client.chat.completions.create(messages=messages, chat="c", turn=0, max_tokens=99)
    assert [turns_of(w.audit(x)) for x in "abc"] == ["VV"] * 3
    assert [*w.audit("c").facts["turns"]] == ["turn 0, answer 0", "turn 0, answer 1"]


def test_each_file_is_checked_once(chats):
    w = chats()
    w.talk()
    log = w.root / "log"
    noted = lambda name: ("/bin/sh", "-c", f'echo {name} $1 >> {log}; exec {sys.executable} -B {HERE / name} "$@"', "x")
    tools = Tools(FL2Verifier(noted("fake_fl2_verifier.py")), HiddenZKVerifier(noted("fake_fl2hz.py")))
    assert w.audit(tools=tools).verdict == V
    ran = log.read_text().split("\n")
    assert sum("proof.thin" in x for x in ran) == 1 and ran.count("fake_fl2hz.py verify") == 1 and ran.count("fake_fl2hz.py block") == 4
    assert sum("fake_fl2_verifier" in x for x in ran) == 3  # the batch, and one commit proof for each stack
    log.unlink()
    assert w.audit(change=lambda number, files: bad_proof(files), tools=tools).verdict == R
    assert log.read_text().split("\n").count("fake_fl2hz.py verify") == 1  # A failure is not tried again either.


def test_turns_that_hide_nothing(chats):
    """FL2's own verifier checks those, under its own layout."""
    w = chats(hidden_system="")

    def think(turn):
        w.provider.reply = [600] * (9 if turn == 1 else 0) + [THINK_END] + w.provider.encode(" The larger one, of course.") + [END]

    w.talk(questions=[x + " " + QUESTIONS[0] for x in QUESTIONS[:3]], before=think)
    report = w.audit()
    assert (report.verdict, turns_of(report)) == (V, "VVV") and [x.passed("hidden_proof") for x in report_turns(w)] == [False, True, False]
    assert [row["shared_tokens"] > 0 for row in report.facts["turns"].values()] == [False, True, True]


def report_turns(w):
    turns = [(number, record, record.folder / "audit" / "aud_test") for number, record in chat_turns(w.root / "records", "a")]
    chat = ChatAudit(w.provider.profile, turns, FAKES)
    chat.verify()
    return chat.reports


# What is false in the material. The provider has no proof of a false statement, so it sends one of another statement: REJECTED.


def bad_proof(files):
    flip(files, "hidden.plonk")
    rehash(files)


def only(turn, change):
    return lambda number, files: change(files) if number == turn else None


def forged_shared(by):
    def cheat(w, served):
        laid = dict(zip((x.receipt["req_id"] for x in served), (s for _, s in w.provider.nest(served))))
        req_id = served[2].receipt["req_id"]
        assert laid[req_id] >= 2
        w.provider.said_shared[req_id] = 0 if by is None else laid[req_id] + by

    return cheat


def misquoted(*turns, still_laid=False):
    """The provider answered to another history than its client sent: one token of the first question differs."""

    def cheat(w, served):
        at, shared = served[0].receipt["sys_len"] + 4, w.provider.nest(served)[2][1]
        assert at < SPAN * shared  # under the shared rows of turn 2
        for turn in turns:
            served[turn].prompt[at] ^= 1
        if still_laid:
            w.provider.laid_shared[served[2].receipt["req_id"]] = shared

    return cheat


def other_reply(w, served):
    served[3].reply[-3] ^= 1


def other_system_prompt(w, served):
    served[1].prompt[5] ^= 1


def laid_on_another_chat(w, served):
    """Turn 0 of this chat is laid on another chat's turn, behind the place where their questions part."""
    w.talk("0", QUESTIONS[2:3])
    w.provider.laid_shared[served[0].receipt["req_id"]] = (served[0].receipt["sys_len"] + 8) // SPAN + 1


REJECTED = {  # what the provider did, the turn that shows it, its reason, why the guest refused, and all turns' verdicts
    "a shared part one span shorter": (forged_shared(-1), 2, "digest_not_listed", "equation", "RRRR"),
    "a shared part one span longer": (forged_shared(1), 2, "digest_not_listed", "equation", "RRRR"),
    "a shared part of nothing": (forged_shared(None), 2, "digest_not_listed", "equation", "RRRR"),
    "an altered token in one turn's history": (misquoted(2), 2, "digest_not_listed", "", "VVRV"),
    "the same, laid on the rows with the true one": (misquoted(2, still_laid=True), 2, "digest_not_listed", "equation", "RRRR"),
    "an altered token in all turns' history": (misquoted(0, 1, 2, 3), 2, "digest_not_listed", "", "RRRR"),
    "a later turn's reply": (other_reply, 3, "digest_not_listed", "", "VVVR"),
    "another system prompt under the published commitment": (other_system_prompt, 1, "hidden_proof_rejected", "commitment", "RRRR"),
    "the history of another chat": (laid_on_another_chat, 0, "hidden_proof_rejected", "equation", "RRRR"),
}


@pytest.mark.parametrize("name", REJECTED)
def test_false_turns_are_rejected(chats, name):
    cheat, turn, reason, refused, verdicts = REJECTED[name]
    w = chats()
    cheat(w, w.talk())
    report = w.audit()
    assert (report.verdict, w.provider.refused, turns_of(report)) == (R, refused, verdicts)
    assert f"turn {turn}: {reason}" in report.reasons


@pytest.mark.parametrize("name", [name for name in REJECTED if REJECTED[name][3]])
def test_a_false_statement_without_any_proof_is_unsettled(chats, name):
    w = chats(withholds=True)
    REJECTED[name][0](w, w.talk())
    report = w.audit()
    assert w.provider.refused and (report.verdict, turns_of(report)) == (F, "FFFF") and "turn 1: proof_missing" in report.reasons


BENT = {  # a change of one turn's bundle, and the reason that names it
    "another score": (set_head(score=[0, 1, 0]), "digest_not_listed"),
    "another index": (set_head(index=0), "digest_not_listed"),
    "one byte of the proof": (bad_proof, "hidden_proof_rejected"),
    "version 1 for a turn on shared rows": (set_head(v=1), "version_without_shared_rows"),
    "a layout with other depths": (lambda files: (files.update({"fl2/proof": files["fl2/proof"].replace(b"[0, 0", b"[0, 1")}), rehash(files)), "fl2_rejects"),
}


@pytest.mark.parametrize("name", BENT)
def test_one_bad_bundle_rejects_the_chat_and_is_named(chats, name):
    change, reason = BENT[name]
    w = chats()
    w.talk()
    report = w.audit(change=only(2, change))
    assert (report.verdict, report.reasons, turns_of(report)) == (R, [f"turn 2: {reason}"], "VVRV")


def test_the_place_of_another_turn(chats):
    w, places = chats(), {}
    w.talk()

    def change(number, files):
        places[number] = json.loads(files["bundle.json"])["number"]
        if number == 2:
            rehash(files, number=places[1])

    report = w.audit(change=change)
    assert (report.verdict, report.reasons) == (R, ["turn 2: digest_not_listed"])


def test_a_layout_that_shares_the_whole_prompt(chats):
    """FL2's verifier refuses that for a request that it sees, and the client must for one that it does not."""
    w = chats()
    req_id, prompt = (served := w.talk())[1].receipt["req_id"], served[1].prompt
    w.provider.laid_shared[req_id], w.provider.said_shared[req_id] = -(-len(prompt) // SPAN), 1
    report = w.audit()
    assert report.verdict == R and "turn 1: shares_too_much" in report.reasons


def test_system_commitments(chats):
    w, other = chats(), "ab" * 32  # not published: the turn's own receipt already shows it
    w.talk(before=lambda turn: setattr(w.provider, "twist", (lambda receipt: receipt.update(sys_commit=other)) if turn == 1 else None))
    report = w.audit()
    assert report.verdict == R and report.reasons[0].startswith("turn 1: system_commitment") and report.reasons[-1] == "system_commitment"

    w = chats()  # another published version: every turn is right by itself, but the chat had two prompts
    w.talk(before=lambda turn: turn == 2 and setattr(w.provider, "sys_salt", w.provider.other_salt))
    report = w.audit()
    assert (report.verdict, report.reasons, turns_of(report)) == (F, ["system_prompt_changed"], "VVVV")
    assert "turn 2" in report.checks[-1].detail


def test_missing_turns_are_unsettled(chats):
    w = chats()
    w.talk()
    report = w.audit(change=lambda number, files: number != 1)
    assert (report.verdict, report.reasons, turns_of(report)) == (F, ["turn 1: bundle_missing"], "VFVV")

    _, record = chat_turns(w.root / "records", "a")[1]
    record.folder.rename(w.root / "elsewhere")
    report = w.audit()
    assert (report.verdict, report.reasons, turns_of(report)) == (F, ["turn_missing"], "VVV") and "turn 1" in report.checks[0].detail

    w = chats()
    w.talk(before=lambda turn: setattr(w.provider, "twist_stream", (lambda raw: raw[:-20]) if turn == 3 else None))
    report = w.audit()
    assert (report.verdict, report.reasons, turns_of(report)) == (F, ["turn 3: stream_truncated"], "VVVF") and "usage" not in report.facts

    assert ChatAudit(w.provider.profile, [], FAKES).verify().verdict == F


def test_a_rejected_turn_wins_over_a_missing_one(chats):
    w = chats()
    w.talk()
    report = w.audit(change=lambda number, files: False if number == 1 else bad_proof(files) if number == 2 else None)
    assert (report.verdict, turns_of(report)) == (R, "VFRV")


def test_an_altered_record_of_the_client(chats):
    w = chats()
    w.talk()
    _, record = chat_turns(w.root / "records", "a")[2]
    path = record.folder / "request.body"
    path.write_bytes(path.read_bytes().replace(b"twice", b"thrice"))
    report = w.audit()
    assert report.verdict == R and turns_of(report) == "VVRV" and "turn 2: request_differs" in report.reasons[0]


def test_a_profile_without_the_nested_program(chats):
    w = chats()
    w.talk()
    keys = w.provider.profile.data["hidden_zk"]
    del keys["nested_program_key"]
    report = w.audit()
    assert (report.verdict, turns_of(report)) == (F, "FFFF") and "turn 0: program_unknown" in report.reasons


class BlocksByRust(HiddenZKVerifier):
    """The real fl2hz builds the blocks. The stand-ins' proofs are no PLONK proofs, so the stand-in checks them."""

    def _verify(self, proof, public_values, key):
        FAKES.hidden_zk._verify(proof, public_values, key)


@pytest.mark.real
@pytest.mark.skipif("FL2SERVE_FL2HZ" not in os.environ, reason="FL2SERVE_FL2HZ is not set")
def test_fl2hz_builds_the_same_blocks_of_turns(chats):
    """A turn is only VERIFIED if both build the same bytes."""
    w = chats()
    w.talk(temperature=0.7)
    w.talk("b", QUESTIONS[2:])
    for chat in "a", "b":
        report = w.audit(chat, tools=Tools(FAKES.fl2, BlocksByRust((os.environ["FL2SERVE_FL2HZ"],))))
        assert report.verdict == V and max(row["shared_tokens"] for row in report.facts["turns"].values()) >= 2 * SPAN


def test_a_chat_needs_its_turn(chats):
    with pytest.raises(ValueError, match="go together"):
        chats().client.chat.completions.create(messages=[{"role": "user", "content": "x"}], chat="a")
    with pytest.raises(ValueError, match="a chat's name"):
        chats().client.chat.completions.create(messages=[{"role": "user", "content": "x"}], chat="my refund", turn=0)


def test_the_command_line(chats, capsys, monkeypatch):
    w, plain = chats(), httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **options: plain(**options | {"transport": w.provider.transport()}))
    profile = w.provider.profile.folder  # with the model's files, as `pin` lays them
    common = ["--profile", profile, "--records", w.root / "cli"]
    tools = [x for name, file in (("--fl2-verifier", "fake_fl2_verifier.py"), ("--fl2hz", "fake_fl2hz.py")) for x in (name, f"{sys.executable} -B {HERE / file}")]
    assert (TOY / "tokenizer.json").read_bytes() == (profile / "tokenizer.json").read_bytes()

    def run(*words):
        code = cli.main([str(word) for word in words])
        return code, json.loads(capsys.readouterr().out)

    usages = {}
    for question in QUESTIONS[:3]:
        code, said = run("chat", "--url", "http://p.test", *common, "--max-tokens", 99, "--chat", "refund", question)
        assert code == 0
        usages[said["req_id"]] = said["usage"]
    messages = chat_turns(w.root / "cli", "refund")[-1][1].request["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant"] * 2 + ["user"] and messages[1]["content"] == " The larger one, of course."
    code, said = run("choose", *common, "--rate", 0.05)
    assert code == 0 and said["requests"] == 3 and said["tokens"] == sum(x["total"] for x in usages.values()) and said["chosen"] == []

    code, said = run("audit-chat", "--url", "http://p.test", *common, *tools, "--wait", 1, "refund")
    assert (code, said["verdict"], said["not_fetched"]) == (0, "VERIFIED", []) and len(said["turns"]) == 3
    assert said["usage"] == {key: sum(x[key] for x in usages.values()) for key in USAGE}
    with open(w.root / "bill.csv", "w", newline="") as file:
        csv.writer(file).writerows([["req_id", *USAGE], *([req_id, *(usage[key] for key in USAGE)] for req_id, usage in usages.items())])
    code, said = run("bill", *common, w.root / "bill.csv")
    assert code == 0 and {x["evidence"] for x in said["findings"]} == {"proof"}

    monkeypatch.setattr(cli, "choose", lambda sizes, rate: choose(sizes, rate, SimpleNamespace(random=lambda: 0.0)))
    assert run("choose", *common)[1]["chosen_chats"] == ["refund"]
    code, said = run("audit-chat", "--url", "http://p.test", *common, *tools, "unknown")
    assert (code, said["verdict"], said["reasons"]) == (2, "FAULT_OR_UNSETTLED", ["not_run"])

    for question in QUESTIONS[:2]:
        assert run("chat", "--url", "http://p.test", *common, "--max-tokens", 99, "--chat", "late", question)[0] == 0
    late, answer = chat_turns(w.root / "cli", "late")[1][1].req_id, w.provider.handle
    monkeypatch.setattr(w.provider, "handle", lambda http: httpx.Response(409) if http.url.params.get("req_id") == late else answer(http))
    code, said = run("audit-chat", "--url", "http://p.test", *common, *tools, "--wait", 1, "late")
    assert (code, said["verdict"], said["reasons"]) == (2, "FAULT_OR_UNSETTLED", ["turn 1: bundle_missing"])
    assert said["not_fetched"] == ["turn 1: proof_missing: the bundle was answered with 409"]
