"""The same checks with the real programs. Each test names the variable that it needs, and is skipped without it.

    FL2SERVE_VERIFIER   FL2's verifier with patches/flashprove2/0002
    FL2SERVE_FL2        an FL2 checkout, for its stored toy batch examples/stored
    FL2SERVE_FL2HZ      fl2hz of hidden-zk/verifier
    FL2SERVE_REAL_AUDIT a folder with profile/, record/ and bundle/ of one real request with hidden spans: a copy of demo/data with
                        tokenizer.json and tokenizer_config.json of DeepSeek-R1-Distill-Llama-8B put into its profile/
"""

import json
import os
import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from conftest import FAKES
from fl2serve_client import Audit, FL2Verifier, HiddenZKVerifier, Profile, Record, Tools, Verdict
from fl2serve_client.profile import folder_digest
from fl2serve_client.verdict import CheckFailed, Unsettled
from test_audit import mode, outcome

pytestmark = pytest.mark.real


def need(name):
    if name not in os.environ:
        pytest.skip(f"{name} is not set")
    return os.environ[name]


@pytest.fixture
def fl2():
    return FL2Verifier((need("FL2SERVE_VERIFIER"),))


@pytest.fixture
def fl2hz():
    return HiddenZKVerifier((need("FL2SERVE_FL2HZ"),))


@pytest.fixture
def stored(world, tmp_path):
    """FL2's own stored batch, and a profile that pins its key and commitments."""
    stored = Path(need("FL2SERVE_FL2")) / "examples/stored"
    toy = world().provider.profile
    pins = {"key": str(stored / "kit"), "key_digest": folder_digest(stored / "kit"), "commitments": json.loads((stored / "ids").read_text()), "toy": True}
    line = (stored / "given/receipts").read_bytes().splitlines()[0]
    own = {key: json.loads(line)[key] for key in ("prompt", "reply", "seed", "temperature")}
    folder = shutil.copytree(stored / "given", tmp_path / "fl2")
    return replace(toy, data=toy.data | {"fl2": pins}), folder, own, line


def test_fl2_batch(fl2, stored):
    profile, folder, own, line = stored
    facts = fl2.verify(profile, folder, 0, own, line)
    assert (facts.batch.count, facts.rows, facts.start, facts.closing_lag, facts.toy) == (4, 64, 5, 4, True)
    assert facts.batch.vocabulary == profile["vocabulary"] and fl2.verify(profile, folder, 3).value(0) == facts.value(0)


def test_fl2_rejections(fl2, stored):
    profile, folder, own, line = stored
    with pytest.raises(CheckFailed, match="fl2_rejects"):
        fl2.verify(profile, folder, 0, own | {"reply": [0, 0, 0, 1]}, line)
    pins = profile["fl2"]
    other = pins["commitments"] | {"weights": "55" * 32}
    with pytest.raises(CheckFailed, match="fl2_commitment_differs"):
        fl2.verify(replace(profile, data=profile.data | {"fl2": pins | {"commitments": other}}), folder, 0)
    for name in ("proof", "keep/weights.proof"):
        good = (folder / name).read_bytes()
        (folder / name).write_bytes(good[: len(good) // 2] + bytes([good[len(good) // 2] ^ 1]) + good[len(good) // 2 + 1 :])
        with pytest.raises(CheckFailed, match="fl2_rejects"):
            fl2.verify(profile, folder, 0)
        (folder / name).write_bytes(good)


def test_no_yes_without_the_toy_flag(fl2, stored):
    profile, folder, *_ = stored
    pins = {key: value for key, value in profile["fl2"].items() if key != "toy"}
    with pytest.raises((CheckFailed, Unsettled)):
        fl2.verify(replace(profile, data=profile.data | {"fl2": pins}), folder, 0)


@pytest.mark.parametrize("name", "ABC")
@pytest.mark.parametrize("temperature", [0, 0.7])
def test_fl2hz_builds_the_same_blocks(world, fl2hz, name, temperature):
    """Two implementations of the blocks and of scalar_public. The batch is the tiny provider's, and its MAC is no PLONK proof."""
    w, _ = mode(world, name)
    report = w.audit(w.ask(temperature=temperature), tools=Tools(FAKES.fl2, fl2hz))
    assert report.passed("public_blocks") and report.facts["blocks_by"] == ["fl2hz", "python"]
    assert outcome(report) == (Verdict.REJECTED, ["hidden_proof_rejected"])


def test_fl2hz_gives_no_verdict_on_a_short_proof(world, fl2hz):
    w = world()
    path = w.root / "short"
    path.write_bytes(bytes(100))
    with pytest.raises(Unsettled, match="fl2hz_no_verdict"):
        fl2hz.verify(w.provider.profile, path, bytes(32))


def test_a_whole_real_audit(fl2, fl2hz):
    """Real FL2 batch proof, real PLONK proof, real receipt."""
    folder = Path(need("FL2SERVE_REAL_AUDIT"))
    report = Audit(Profile.load(folder / "profile"), Record(folder / "record"), folder / "bundle", Tools(fl2, fl2hz)).verify()
    assert outcome(report) == (Verdict.VERIFIED, []) and report.facts["blocks_by"][0] == "fl2hz"
