"""Checks a chat again from the files of this folder alone, with no gateway, no GPU and no network, and then five changed copies of it.

    python replay.py REPO FL2_VERIFIER FL2HZ [FOLDER]

REPO is FlashProve-Serve (its client/ is imported). FL2_VERIFIER is FL2's native verifier with patches flashprove2/0002 and flashprove2-v2/nested/0001.
FOLDER has pinned/ or profile/, records/, and pins/fl2.json if the chat is older than the key. Ends with 0 only if the chat is VERIFIED and no copy is.
"""

import hashlib
import json
import shutil
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

repo, verifier, fl2hz, folder = Path(sys.argv[1]), sys.argv[2], sys.argv[3], Path(sys.argv[4] if len(sys.argv) > 4 else Path(__file__).resolve().parent)
sys.path.insert(0, str(repo / "client"))
from fl2serve_client import FL2Verifier, HiddenZKVerifier, Profile, Tools
from fl2serve_client.audit import ChatAudit
from fl2serve_client.record import chat_turns

pinned = next(x for x in (folder / "pinned", folder / "profile") if x.is_dir())
profile = Profile.load(pinned)
if not profile["fl2"]:
    print("this chat's profile pins no FL2 key: its pins come from pins/fl2.json, the client's own file")
    profile = replace(profile, data=profile.data | {"fl2": json.loads((folder / "pins/fl2.json").read_text())})
tools = Tools(FL2Verifier((verifier,)), HiddenZKVerifier((fl2hz,)))
name = next(chat for x in sorted((folder / "records").iterdir()) if (chat := json.loads((x / "request.body").read_text()).get("fp", {}).get("chat")))


def judged(records, drop=0):
    turns = [(n, r, max((x for x in (r.folder / "audit").glob("*") if x.is_dir()), default=None)) for n, r in chat_turns(records, name)]
    begun = time.perf_counter()
    report = ChatAudit(profile, turns[: len(turns) - drop], tools).verify().as_dict()
    return report, time.perf_counter() - begun


def flip(path, share=0.5):
    raw = bytearray(path.read_bytes())
    raw[int(share * len(raw))] ^= 1
    path.unlink()
    path.write_bytes(raw)


def other_words(records):
    """The last turn's public prompt says something else in an earlier question."""
    path = sorted(records.iterdir())[-1] / "request.body"
    body = json.loads(path.read_text())
    body["messages"][0]["content"] += "!"
    path.unlink()
    path.write_text(json.dumps(body, ensure_ascii=False, separators=(",", ":"), sort_keys=True))


def lie(name):
    """One bit in every turn's copy of the file, with the bundles' digests put right, so that the verifiers themselves have to say no."""

    def change(records):
        for bundle in (x for x in records.glob("*/audit/*") if x.is_dir()):
            flip(bundle / name)
            head = json.loads((bundle / "bundle.json").read_text())
            head["files"][name] = hashlib.sha256((bundle / name).read_bytes()).hexdigest()
            (bundle / "bundle.json").write_text(json.dumps(head, separators=(",", ":"), sort_keys=True))

    return change


def swapped(records):
    """Turns 1 and 2 bring each other's bundle."""
    a, b = [next(x for x in (r / "audit").glob("*") if x.is_dir()) for r in sorted(records.iterdir())[1:3]]
    for x in "bundle.json", "stage1.json":
        one, two = (a / x).read_bytes(), (b / x).read_bytes()
        [(p / x).unlink() for p in (a, b)]
        (a / x).write_bytes(two), (b / x).write_bytes(one)


CHANGES = {
    "one bit of the FL2 proof": lie("fl2/proof"), "one bit of the PLONK proof": lie("hidden.plonk"), "one bit of the slot layout": lie("fl2/layout"),
    "a word in an earlier question of the last turn": other_words, "two turns with each other's bundle": swapped,
}  # fmt: skip

report, seconds = judged(folder / "records")
print(f"{name}: {report['verdict']} {report['reasons']} in {seconds:.1f} s")
for turn, x in report["turns"].items():
    print(f"  {turn}: {x['verdict']}, shares {x['shared_tokens']} tokens, bill {x['usage']}")
good = report["verdict"] == "VERIFIED"
for what, change in CHANGES.items():
    with tempfile.TemporaryDirectory() as work:
        copy = Path(shutil.copytree(folder / "records", Path(work) / "records"))
        change(copy)
        try:
            told, _ = judged(copy)
            verdict, why = told["verdict"], told["reasons"]
        except (ValueError, KeyError) as error:
            verdict, why = "FAULT_OR_UNSETTLED", [f"{type(error).__name__}: {error}"[:100]]
    good &= verdict != "VERIFIED"
    print(f"changed, {what}: {verdict} {why}")
sys.exit(not good)
