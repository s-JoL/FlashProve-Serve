"""Verifies one audit bundle (PROTOCOL.md section 9) from the client's own record, and the bundles of a whole chat."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .profile import Profile
from .receipt import USAGE, Stage1
from .record import Record
from .scalar import CLIP, is_listed, scalar_public, scalar_public_turn
from .tools import BatchFacts, FL2Verifier, HiddenZKVerifier
from .verdict import CheckFailed, Report, Unsettled, Verdict
from .wire import (
    VERSION_1, VERSION_2, ZERO32, canonical, parse_json, public_values, request_block, request_block_2, request_digest, sha256_hex,
)

MOST_PYTHON_WORK = 1 << 26  # noises; some 3 s on an Apple M1
BUNDLE_KEYS = {"v", "audit_id", "req_id", "number", "count", "score", "lid", "digests", "index", "files"}


@dataclass(frozen=True)
class Tools:
    fl2: FL2Verifier
    hidden_zk: HiddenZKVerifier


@dataclass
class Audit:
    profile: Profile
    record: Record
    folder: Path
    tools: Tools
    state: dict[str, Any] = field(default_factory=dict)

    def verify(self) -> Report:
        stage1_report, stage1 = self.record.check_stage1(self.profile)
        hidden = stage1 is not None and stage1.tape.has_hidden
        last = ("public_blocks", "hidden_proof") if hidden else ()
        report = Report("audit", ("stage1", "bundle", "fl2_batch", "fl2_public_checks", *last))
        report.facts["stage1"] = [check.as_dict() for check in stage1_report.checks]
        with report.check("stage1"):
            failed = next((check for check in stage1_report.checks if check.status == "failed"), None)
            other = next((check for check in stage1_report.checks if check.status != "passed"), None)
            if failed:
                raise CheckFailed(failed.reason, failed.detail)
            if other:
                raise Unsettled(other.reason, other.detail)
        if stage1 is None:
            return report
        self.state["stage1"] = stage1 = self._in_the_keys_numbers(stage1)
        bundle = report.run("bundle", lambda: self._bundle(stage1, hidden))
        if bundle is None:
            return report
        facts = report.run("fl2_batch", lambda: self._batch(stage1, bundle, hidden))
        if facts is not None:
            report.run("fl2_public_checks", lambda: self._public_checks(stage1, bundle, facts))
            if hidden and report.passed("fl2_public_checks"):
                digests = report.run("public_blocks", lambda: self._blocks(stage1, bundle, facts))
                if digests is not None:
                    proof = self.folder / "hidden.plonk"
                    magic = VERSION_2 if bundle["v"] == 2 else VERSION_1
                    report.run("hidden_proof", lambda: self.tools.hidden_zk.verify(self.profile, proof, public_values(digests), magic))
                report.facts["blocks_by"] = self.state.get("blocks_by", [])
        report.facts |= {"req_id": stage1.receipt["req_id"], "usage": stage1.receipt["usage"], "claimed_only": ["cached"]}
        if report.passed("fl2_batch", "fl2_public_checks"):
            report.facts |= {"fl2": facts.said, "toy_key": facts.toy, "score": read_score(bundle["score"], stage1.tape.reply_len)}
            if facts.depths:
                report.facts["shared_tokens"] = facts.shared(bundle["number"])
        return report

    def _in_the_keys_numbers(self, stage1: Stage1) -> Stage1:
        """A key for a class of models names every model's start token by one number of its own, which the profile then pins."""
        start = self.profile["fl2"].get("start_token")
        if start is None:
            return stage1
        return replace(stage1, tape=replace(stage1.tape, public_tokens=(start, *stage1.tape.public_tokens[1:])))

    def _bundle(self, stage1: Stage1, hidden: bool) -> dict[str, Any]:
        """Whether the files arrived whole and are for this request. Damage on the way accuses nobody."""
        path = self.folder / "bundle.json"
        if not path.is_file():
            raise Unsettled("bundle_missing", "there is no bundle.json")
        try:
            bundle = parse_json(path.read_bytes())
            well_formed = bundle.keys() >= BUNDLE_KEYS and bundle["v"] in (1, 2) and all(
                type(bundle[key]) is int and bundle[key] >= 0 for key in ("number", "count", "index")
            )
            score = bundle["score"]
            well_formed &= len(score) == 3 and all(type(x) is int and 0 <= x < 2**53 for x in score)
            lid, digests = bytes.fromhex(bundle["lid"]), [bytes.fromhex(x) for x in bundle["digests"]]
            well_formed &= len(lid) == 32 and all(len(x) == 32 for x in digests)
        except (KeyError, TypeError, ValueError, AttributeError):
            well_formed = False
        if not well_formed:
            raise Unsettled("bundle_malformed", "bundle.json does not have the fields of a known version")
        if bundle["req_id"] != stage1.receipt["req_id"]:
            raise Unsettled("bundle_of_another_request", str(bundle["req_id"])[:80])
        needed = {"stage1.json", "fl2/proof", *(["hidden.plonk"] if hidden else ["fl2/receipt"])}
        if missing := needed - bundle["files"].keys():
            raise Unsettled("proof_missing", f"the bundle lacks {', '.join(sorted(missing))}")
        for name, digest in bundle["files"].items():
            file = self.folder / name
            if not file.resolve().is_relative_to(self.folder.resolve()) or not file.is_file():
                raise Unsettled("proof_missing", f"{name} did not arrive")
            if sha256_hex(file.read_bytes()) != digest:
                raise Unsettled("bundle_damaged", f"{name} is cut or damaged")
        if (self.folder / "stage1.json").read_bytes() not in (canonical(stage1.receipt), stage1.encoded):
            raise CheckFailed("second_receipt", "the bundle has another receipt for this request than the stream had")
        return bundle

    def _batch(self, stage1: Stage1, bundle: dict[str, Any], hidden: bool) -> BatchFacts:
        """The batch proof. A request without hidden spans is checked by FL2 itself, whole, through FL2's own receipt."""
        own = line = None
        if not hidden:
            tape = stage1.tape
            own = {
                "prompt": list(tape.public_tokens[:tape.prompt_len]), "reply": list(tape.visible_tokens()),
                "seed": tape.seed.hex(), "temperature": tape.temperature,
            }
            line = (self.folder / "fl2/receipt").read_bytes()
        facts = self.tools.fl2.verify(self.profile, self.folder / "fl2", bundle["number"], own, line)
        if facts.batch.count != bundle["count"]:
            raise CheckFailed("batch_count", f"the proof has {facts.batch.count} requests, the bundle says {bundle['count']}")
        return facts

    def _public_checks(self, stage1: Stage1, bundle: dict[str, Any], facts: BatchFacts) -> None:
        """What FL2's verifier checks of a request's public values, which it does not do for a request that it can't see."""
        tape, row0, shared = stage1.tape, facts.row0(bundle["number"]), facts.shared(bundle["number"])
        if facts.batch.vocabulary != self.profile["fl2"].get("vocabulary", self.profile["vocabulary"]):  # A class has room for the largest.
            raise CheckFailed("vocabulary", "the key is for another vocabulary than the profile")
        if shared > row0 or shared >= tape.prompt_len:
            raise CheckFailed("shares_too_much", f"{shared} shared rows at row {row0}, for a prompt of {tape.prompt_len} tokens")
        if shared and tape.has_hidden and bundle["v"] == 1:
            raise CheckFailed("version_without_shared_rows", "the batch lays this turn on earlier ones, and version 1 knows no such turn")
        ahead = row0 - shared
        if ahead + tape.length > facts.rows + 1 or ahead + tape.length - 2 + facts.closing_lag >= facts.rows:
            raise CheckFailed("request_too_long", f"{tape.length} tokens do not fit {facts.rows - ahead} rows")
        if facts.start is not None and tape.public_tokens[0] != facts.start:
            raise CheckFailed("start_token", f"the tape begins with {tape.public_tokens[0]}, not {facts.start}")
        if any(token >= facts.batch.vocabulary for token in tape.public_tokens):
            raise CheckFailed("token_outside_vocabulary", "a public token is outside the vocabulary")
        if not is_listed(bundle["score"], tape.reply_len, tape.temperature, facts.listed):
            raise CheckFailed("score_not_listed", f"score {bundle['score']} at temperature {tape.temperature}/256")
        if not facts.batch.guarded and bundle["lid"] != ZERO32.hex():
            raise CheckFailed("lid_without_safeguard", "the key has no safeguard")

    def _blocks(self, stage1: Stage1, bundle: dict[str, Any], facts: BatchFacts) -> list[bytes]:
        """Both blocks are built here from the client's own numbers. Of the bundle only claims enter, which the proof tests.

        fl2hz builds them, and up to MOST_PYTHON_WORK so does this package, from the same record by other code.
        """
        record = record_for_fl2hz(self.profile, stage1, bundle)
        told = self.tools.hidden_zk.blocks(record, facts.export)
        digest, self.state["blocks_by"] = bytes.fromhex(told["digest"]), ["fl2hz"]
        tape = stage1.tape
        if tape.temperature == 0 or tape.reply_len * facts.batch.vocabulary <= MOST_PYTHON_WORK:
            batch_block, block = own_blocks(stage1, bundle, facts)
            if (batch_block.hex(), block.hex(), request_digest(block)) != (told["batch_block"], told["request_block"], digest):
                raise Unsettled("own_tools_disagree", "fl2hz and this package build different blocks")
            self.state["blocks_by"].append("python")
        digests, index = [bytes.fromhex(x) for x in bundle["digests"]], bundle["index"]
        self.state |= {"record": record, "export": facts.export, "blocks": told}
        if index >= len(digests) or digests[index] != digest:
            raise CheckFailed("digest_not_listed", "the proof is not about the request that this client recorded")
        return digests


@dataclass
class ChatAudit:
    """All turns of one chat: its number, record and unpacked bundle for each, or no folder if none came.

    A turn is judged by itself, as any request is. FL2's verifier and the check of the PLONK proof run once for each
    file, however many turns it holds.
    """

    profile: Profile
    turns: list[tuple[int, Record, Path | None]]
    tools: Tools
    reports: list[Report] = field(default_factory=list, init=False)  # one a turn, in their order

    def verify(self) -> Report:
        tools = Tools(replace(self.tools.fl2, _done={}), replace(self.tools.hidden_zk, _done={}))
        numbers, names = [number for number, *_ in self.turns], []
        for i, number in enumerate(numbers):  # Two answers to one question have the same number.
            names.append(f"turn {number}" + (f", answer {numbers[:i].count(number)}" if numbers.count(number) > 1 else ""))
        chat, commits, rows = Report("chat", ("all_turns", *names, "system_prompt")), {}, {}
        with chat.check("all_turns"):
            missing = [f"turn {i}" for i in range(max(numbers, default=0) + 1) if i not in numbers]
            if missing:
                raise Unsettled("turn_missing", f"there is no record of {', '.join(missing)}")
        for name, (_, record, folder) in zip(names, self.turns):
            audit = Audit(self.profile, record, folder or record.folder / "audit" / "none", tools)
            self.reports.append(report := audit.verify())
            with chat.check(name):
                _as_outcome(name, report)
            if stage1 := audit.state.get("stage1"):
                commits[name] = stage1.receipt["sys_commit"]
            rows[name] = {"req_id": report.facts.get("req_id"), "verdict": str(report.verdict), "reasons": report.reasons}
            rows[name] |= {key: report.facts[key] for key in ("shared_tokens", "usage") if key in report.facts}
        version = chat.run("system_prompt", lambda: self._one_system_prompt(commits))
        chat.facts |= {"turns": rows, "system_prompt": version}
        if rows and all("usage" in row for row in rows.values()):
            chat.facts["usage"] = {key: sum(row["usage"][key] for row in rows.values()) for key in USAGE}
        return chat

    def _one_system_prompt(self, commits: dict[str, str]) -> str | None:
        """A commitment opens to one text, so turns under the same one had the same hidden system prompt. Gives its published name."""
        for name, commit in commits.items():
            if commit != ZERO32.hex() and self.profile.system_version(commit) is None:
                raise CheckFailed("system_commitment", f"{name} names a system prompt that the profile does not publish")
        first = next(iter(commits), None)
        if other := next((name for name in commits if commits[name] != commits[first]), None):  # Each receipt says so openly.
            raise Unsettled("system_prompt_changed", f"{other} ran under another published system prompt than {first}, or under none")
        return self.profile.system_version(commits[first]) if commits else None


def _as_outcome(name: str, report: Report) -> None:
    """A turn's verdict as the outcome of one check of the chat, which names the turn."""
    if report.verdict == Verdict.VERIFIED:
        return
    kind = CheckFailed if report.verdict == Verdict.REJECTED else Unsettled
    raise kind(f"{name}: {', '.join(report.reasons)}", "; ".join(check.detail for check in report.checks if check.detail))


def record_for_fl2hz(profile: Profile, stage1: Stage1, bundle: dict[str, Any]) -> dict[str, Any]:
    """A record of version 2 has the list `spans` in place of the places and commitments of the two spans."""
    receipt, tape = stage1.receipt, stage1.tape
    names = "prompt_len", "reply_len", "sys_start", "sys_len", "think_start", "think_len"
    if bundle["v"] == 2:
        spans = [{"kind": x.kind, "start": x.start, "len": x.length, "commit": x.commit.hex()} for x in stage1.turn.spans]
        hidden = {name: getattr(tape, name) for name in names[:2]} | {"spans": spans}
    else:
        hidden = {name: getattr(tape, name) for name in names} | {name: receipt[name] for name in ("sys_commit", "stream_commit")}
    return hidden | {
        "temperature": tape.temperature, "seed": tape.seed.hex(), "public_tokens": list(tape.public_tokens), "context": stage1.context.hex(),
        "forbidden_sys": list(profile.forbidden_sys), "forbidden_think": list(profile.forbidden_think),
        "number": bundle["number"], "score": bundle["score"], "lid": bundle["lid"],
    }


def own_blocks(stage1: Stage1, bundle: dict[str, Any], facts: BatchFacts) -> tuple[bytes, bytes]:
    number, batch_block = bundle["number"], facts.batch.block()
    row0, shared, lid = facts.row0(number), facts.shared(number), bytes.fromhex(bundle["lid"])
    if bundle.get("v") == 2:
        turn = stage1.turn
        scalar = scalar_public_turn(facts.batch, turn, bundle["score"], row0, shared, facts.closing_lag)
        return batch_block, request_block_2(facts.batch.digest(), number, row0, shared, lid, facts.value(number), scalar, turn, stage1.context)
    tape, receipt = stage1.tape, stage1.receipt
    scalar = scalar_public(facts.batch, tape, bundle["score"], row0, facts.closing_lag)
    return batch_block, request_block(
        facts.batch.digest(), number, row0, lid, facts.value(number), scalar, tape,
        bytes.fromhex(receipt["sys_commit"]), bytes.fromhex(receipt["stream_commit"]), stage1.context,
    )


def read_score(score: list[int], reply_len: int) -> dict[str, Any]:
    """What FL2's score says of the model that wrote the reply. The counts stand without it; the wording must not hide it."""
    total, over_clip, end = score
    says_nothing = total >= reply_len * CLIP
    # Round the clipped mean outwards at four decimal places.
    units = reply_len * 1024
    upper = (total * 10000 + units - 1) // units if units else 0
    return {
        "G": total, "K": over_clip, "E": end, "exact": total == 0, "says_nothing": says_nothing,
        "mean_gap_nats_at_most": None if says_nothing else upper / 10000,
    }
