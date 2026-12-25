"""Customer-side verification. No provider state or network required."""

import argparse
import json
import re
from pathlib import Path
from types import SimpleNamespace

from decision import GUEST, read, recorded, statement
from decision import ensure as require
from fl2serve_client import (
    FL2Verifier,
    HiddenZKVerifier,
    Profile,
    Record,
    Tools,
)
from fl2serve_client.audit import Audit, record_for_fl2hz
from fl2serve_client.scalar import scalar_public_turn
from fl2serve_client.wire import (
    public_values,
    request_block_2,
    request_digest,
)


def check_slot(folder, tools, source, entry, make=statement):
    audit, stage = source
    turn = make(stage.tape, stage.receipt, entry["choice"])
    n = entry["number"]
    f = tools.fl2.verify(audit.profile, folder / "fl2", n)
    require(
        not f.toy
        and f.batch.count == 512
        and f.depths is not None
        and f.shared(n) == 0,
        "unexpected batch",
    )
    claim = dict(entry, v=2)
    # The public checks use only the length, prompt, tokens, temperature, and flags for shared slots.
    audit._public_checks(SimpleNamespace(tape=turn), claim, f)
    record = record_for_fl2hz(audit.profile, stage, claim)
    record.update(
        prompt_len=turn.prompt_len,
        reply_len=turn.reply_len,
        public_tokens=list(turn.public_tokens),
        spans=[
            dict(kind=s.kind, start=s.start, len=s.length, commit=s.commit.hex())
            for s in turn.spans
        ],
    )
    rust = tools.hidden_zk.blocks(record, f.export)
    row = f.row0(n)
    scalar = scalar_public_turn(f.batch, turn, entry["score"], row, 0, f.closing_lag)
    block = request_block_2(
        f.batch.digest(),
        n,
        row,
        0,
        bytes.fromhex(entry["lid"]),
        f.value(n),
        scalar,
        turn,
        stage.context,
    )
    digest = request_digest(block)
    require(
        (f.batch.block().hex(), block.hex(), digest.hex())
        == (rust["batch_block"], rust["request_block"], rust["digest"]),
        "independent statements disagree",
    )
    return digest


def verify(profile, folder, records, tools):
    entries = read(folder / "views.json")
    require(
        0 < len(entries) <= 512 and len(records) <= len(entries) <= 2 * len(records),
        "wrong count",
    )
    require(len({e["number"] for e in entries}) == len(entries), "duplicate slot")
    require({e["id"] for e in entries} == set(records), "selection mismatch")
    inputs = {}
    digests = []
    for entry in entries:
        req = entry["id"]
        require(
            type(entry["number"]) is int and 0 <= entry["number"] < 512, "wrong slot"
        )
        require(
            re.fullmatch("[a-f0-9]{64}", entry["lid"])
            and len(entry["score"]) == 3
            and all(type(x) is int and x >= 0 for x in entry["score"]),
            "bad claim",
        )
        record = Record(records[req])
        stage = recorded(profile, record.folder)
        require(stage.receipt["req_id"] == req, "wrong response")
        audit = Audit(profile, record, folder, tools)
        stage = audit._in_the_keys_numbers(stage)
        inputs[req] = stage
        digests.append(check_slot(folder, tools, (audit, stage), entry))
    tools.hidden_zk._verify(folder / "hidden.plonk", public_values(digests), GUEST)
    from decision import policy

    return policy(entries, inputs)


def native(fl2, hz):
    return Tools(
        FL2Verifier((str(fl2),), _done={}), HiddenZKVerifier((str(hz),), _done={})
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--pin", required=True)
    parser.add_argument("--fl2", default="verifier")
    parser.add_argument("--fl2hz", default="fl2hz")
    args = parser.parse_args()
    home = args.archive
    profile = Profile.load(home / "profile", args.pin)
    answers = {}
    for proof in sorted((home / "batches").iterdir()):
        reqs = read(proof / "ids.json")
        require(
            len(set(reqs)) == len(reqs)
            and all(re.fullmatch("[a-f0-9]{32}", r) and r not in answers for r in reqs),
            "invalid membership",
        )
        results = verify(
            profile,
            proof / "public",
            {r: home / "records" / r for r in reqs},
            native(args.fl2, args.fl2hz),
        )
        answers.update(results)
    require(
        answers and set(answers) == {r.name for r in (home / "records").iterdir()},
        "incomplete batch set",
    )
    print(json.dumps(answers, indent=2, sort_keys=True))
