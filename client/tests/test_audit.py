"""Audit bundles: the three verdicts, and every way in which one can fail. The two verifiers are the fakes of this folder."""

import json

import pytest

from conftest import FAKES
from fl2serve_client import Audit, FL2Verifier, HiddenZKVerifier, Tools, Verdict
from fl2serve_client import wire
from fl2serve_client.fetch import unpack
from fl2serve_client.verdict import CheckFailed, Report, Unsettled
from provider import END, THINK_END, commit_proof, describe, fake_plonk, guest, lay, mac, move_one, tar_of

V, R, F = Verdict.VERIFIED, Verdict.REJECTED, Verdict.FAULT_OR_UNSETTLED


def outcome(report):
    return report.verdict, report.reasons


def mode(world, name):
    w = world(hidden_system="Never offer a refund" if name in "AC" else "")
    think = [600] * 6 if name in "BC" else []
    w.provider.reply = think + [THINK_END] + w.provider.encode(" The larger one.") + [END]
    return w, w.ask()


@pytest.mark.parametrize("name", ["A", "B", "C"])
def test_honest_audits_of_all_modes(world, name):
    w, answer = mode(world, name)
    report = w.audit(answer)
    assert outcome(report) == (V, []) and not report.not_run
    assert report.facts["toy_key"] is True and report.facts["score"]["exact"] is True
    assert report.facts["claimed_only"] == ["cached"]


def test_no_visible_token(world):
    w = world()
    assert outcome(w.audit(w.ask(temperature=0.7))) == (V, [])


def test_nothing_hidden_goes_by_fl2s_own_receipt(world):
    w, answer = mode(world, "none")
    report = w.audit(answer)
    assert outcome(report) == (V, []) and [check.name for check in report.checks] == ["stage1", "bundle", "fl2_batch", "fl2_public_checks"]
    answer = w.ask()
    w.served(answer).score = [0, 1, 0]
    assert w.audit(answer).verdict == V  # The equation holds for the score that was proved.

    def other_score(files):
        files["fl2/receipt"] = files["fl2/receipt"].replace(b'"score":[0,1,0]', b'"score":[0,0,0]')
        rehash(files)

    answer = w.ask()
    w.served(answer).score = [0, 1, 0]
    assert outcome(w.audit(answer, other_score)) == (R, ["fl2_rejects"])


@pytest.mark.parametrize("name", ["A", "B", "C", "none"])
def test_a_class_key_has_its_own_start_token(world, name):
    """One FL2 key proves every model of a class. It names their start tokens by one number and has room for the largest vocabulary."""
    own = {"start_token": 1300, "vocabulary": 1400}
    w = world(hidden_system="Never offer a refund" if name in "AC" else "", own=own)
    w.provider.reply = [600] * 6 * (name in "BC") + [THINK_END] * (name != "none") + w.provider.encode(" The larger one.") + [END]
    answer = w.ask()
    assert outcome(w.audit(answer)) == (V, [])
    if name != "none":  # There FL2's own receipt fails first.
        w.provider.start = 1301
        assert outcome(w.audit(answer)) == (R, ["start_token"])


@pytest.mark.parametrize("own, reason", [({}, "vocabulary"), ({"vocabulary": 1400}, "start_token"), ({"start_token": 1300}, "vocabulary")])
def test_a_class_key_that_the_profile_does_not_tell_of(world, own, reason):
    w = world(own=own)
    w.provider.start, w.provider.vocabulary = 1300, 1400
    assert outcome(w.audit(w.ask())) == (R, [reason])


def rehash(files, **change):
    head = json.loads(files["bundle.json"]) | change
    describe(files, {key: value for key, value in head.items() if key != "files"})


def flip(files, name, at=100):
    files[name] = files[name][:at] + bytes([files[name][at] ^ 1]) + files[name][at + 1:]


def set_head(**change):
    return lambda files: rehash(files, **change)


def bad_proof(files):
    flip(files, "hidden.plonk")
    rehash(files)


def bad_batch(files):
    files["fl2/proof"] = files["fl2/proof"].replace(b'mac": "', b'mac": "00')
    rehash(files)


def other_weights(files):
    inner = json.loads(files["fl2/proof"])["inner"].replace("11" * 32, "55" * 32).encode()
    files["fl2/proof"] = json.dumps({"inner": inner.decode(), "mac": mac(inner).hex()}).encode()
    rehash(files)


def other_commit_proof(files):
    files["fl2/keep/weights.proof"] = commit_proof("weights", "55" * 32)
    rehash(files)


def false_commit_proof(files):
    files["fl2/keep/safeguard.proof"] = files["fl2/keep/safeguard.proof"].replace(b'mac": "', b'mac": "00')
    rehash(files)


def another_receipt(files):
    files["stage1.json"] = files["stage1.json"].replace(b'"cached":0', b'"cached":1')
    rehash(files)


REJECTED = {
    "one proof byte": (bad_proof, "hidden_proof_rejected"),
    "a batch proof that fails": (bad_batch, "fl2_rejects"),
    "a batch of other weights": (other_weights, "fl2_commitment_differs"),
    "a commit proof of other weights": (other_commit_proof, "fl2_commitment_differs"),
    "a commit proof that fails": (false_commit_proof, "fl2_rejects"),
    "a second receipt": (another_receipt, "second_receipt"),
    "another score": (set_head(score=[1408, 0, 0]), "digest_not_listed"),
    "a score that is not listed": (set_head(score=[5, 0, 0]), "score_not_listed"),
    "another place in the batch": (set_head(number=1), "digest_not_listed"),
    "a place outside the batch": (set_head(number=9), "number_outside_batch"),
    "another count": (set_head(count=5), "batch_count"),
    "another safeguard leaf": (set_head(lid="ab" * 32), "digest_not_listed"),
    "another index": (set_head(index=3), "digest_not_listed"),
    "digests of others only": (set_head(digests=["ab" * 32]), "digest_not_listed"),
}


@pytest.mark.parametrize("name", REJECTED)
def test_false_bundles_are_rejected(world, name):
    change, reason = REJECTED[name]
    w = world()
    assert outcome(w.audit(w.ask(), change)) == (R, [reason])


def test_extra_digests_change_the_statement(world):
    """The own digest alone is not enough: the proof is about the whole list."""

    def change(files):
        rehash(files, digests=json.loads(files["bundle.json"])["digests"] + ["ab" * 32])

    w = world()
    assert outcome(w.audit(w.ask(), change)) == (R, ["hidden_proof_rejected"])


def cut(name):
    return lambda files: files.update({name: files[name][:50]})


def drop(name):
    return lambda files: files.pop(name)


def drop_whole(name):
    return lambda files: (files.pop(name), rehash(files))


UNSETTLED = {
    "no bundle": (drop("bundle.json"), "bundle_missing"),
    "a cut bundle.json": (cut("bundle.json"), "bundle_malformed"),
    "a cut proof": (cut("hidden.plonk"), "bundle_damaged"),
    "a cut batch proof": (cut("fl2/proof"), "bundle_damaged"),
    "a lost proof": (drop("hidden.plonk"), "proof_missing"),
    "a proof that was never sent": (drop_whole("hidden.plonk"), "proof_missing"),
    "no batch proof": (drop_whole("fl2/proof"), "proof_missing"),
    "no commit proof": (drop_whole("fl2/keep/weights.proof"), "fl2_keep_missing"),
    "another request's bundle": (set_head(req_id="ab" * 16), "bundle_of_another_request"),
    "negative numbers": (set_head(number=-1), "bundle_malformed"),
}


@pytest.mark.parametrize("name", UNSETTLED)
def test_missing_or_damaged_bundles_are_unsettled(world, name):
    change, reason = UNSETTLED[name]
    w = world()
    report = w.audit(w.ask(), change)
    assert outcome(report) == (F, [reason])


def test_missing_tools_are_unsettled(world):
    w = world()
    answer = w.ask()
    for i, tools in enumerate((Tools(FL2Verifier(("/nonexistent",)), FAKES.hidden_zk), Tools(FAKES.fl2, HiddenZKVerifier(("/nonexistent",))))):
        assert outcome(w.audit(answer, tools=tools)) == (F, ["tool_missing"])
    slow = Tools(FL2Verifier(("/bin/sh", "-c", "sleep 5", "x"), timeout=0.2), FAKES.hidden_zk)
    assert outcome(w.audit(answer, tools=slow)) == (F, ["tool_timeout"])


def test_another_local_key_is_unsettled(world):
    w = world()
    answer = w.ask()
    (w.provider.profile.fl2_key_folder / "proof.thin").write_text("another key")
    assert outcome(w.audit(answer)) == (F, ["fl2_key_differs"])


def test_a_false_receipt_cannot_be_audited_into_a_pass(world):
    w = world(twist=move_one)
    answer = w.ask()
    assert answer.stage1 is None  # The client's own count of visible tokens is another one.
    [(req_id, served)] = w.provider.served.items()
    folder = lay(w.provider.audit([served])[req_id], w.root / "bundle")
    assert outcome(Audit(w.provider.profile, answer.record, folder, FAKES).verify()) == (R, ["visible_count"])


def test_one_proof_for_many_clients(world):
    w = world()
    answers = [w.ask(temperature=t) for t in (0, 0.7, 1.0)]
    bundles = w.provider.audit([w.served(a) for a in answers])
    for answer in answers:
        folder = lay(bundles[answer.stage1.receipt["req_id"]], answer.record.folder / "audit" / "a")
        assert outcome(Audit(w.provider.profile, answer.record, folder, FAKES).verify()) == (V, [])


FALSE_STATEMENTS = {
    "a forbidden token inside the thinking": lambda s: s.reply.__setitem__(3, THINK_END),
    "a stop inside the thinking": lambda s: s.reply.__setitem__(3, END),
    "another salt": lambda s: setattr(s, "think_salt", bytes(32)),
    "another system prompt": lambda s: s.prompt.__setitem__(2, 777),
}


@pytest.mark.parametrize("name", FALSE_STATEMENTS)
def test_no_proof_exists_for_false_statements(world, name):
    w = world()
    served = w.served(w.ask())
    FALSE_STATEMENTS[name](served)
    with pytest.raises(AssertionError):
        w.provider.audit([served])


def test_input_file_round_trip(world):
    w = world()
    w.provider.audit([w.served(w.ask())])
    strings = wire.read_hzin(w.provider.hzin)
    assert wire.write_hzin(strings) == w.provider.hzin and len(guest(strings)) == 32
    with pytest.raises(ValueError):
        wire.read_hzin(w.provider.hzin[:-1])


def test_fetch_over_http(world):
    w = world()
    answer = w.ask()
    audit = w.client.audits.challenge([answer.stage1.receipt["req_id"]])
    w.client.audits.wait(audit, seconds=1, pause=0.01)
    folder = w.client.audits.fetch(audit, answer.record)
    assert outcome(Audit(w.provider.profile, answer.record, folder, FAKES).verify()) == (V, [])


def test_archives_with_odd_names_are_not_unpacked(tmp_path):
    for name in ("../x", "/x", "a/../../x", ".hidden"):
        with pytest.raises(Unsettled, match="bundle_malformed"):
            unpack(tar_of({name: b"x"}), tmp_path / "out")
    with pytest.raises(Unsettled, match="bundle_damaged"):
        unpack(tar_of({"x": b"x" * 5000})[:3000], tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_verdict_table():
    def made(*outcomes, expected=("a", "b")):
        report = Report("x", expected)
        for name, failure in outcomes:
            with report.check(name):
                if failure:
                    raise failure
        return report.verdict

    no, unknown = CheckFailed("no"), Unsettled("unknown")
    assert made(("a", None), ("b", None)) == V
    assert made() == F and made(("a", None)) == F
    assert made(("a", None), ("b", unknown)) == F
    assert made(("a", unknown), ("b", no)) == R and made(("a", no)) == R
    with pytest.raises(ZeroDivisionError):  # A bug here is no verdict.
        made(("a", ZeroDivisionError()))
    assert fake_plonk(b"x") != fake_plonk(b"y") and len(fake_plonk(b"")) == 964
