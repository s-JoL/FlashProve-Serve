"""fl2serve: ask, check, challenge, verify, reconcile. Every command prints JSON.

Exit code 0: VERIFIED (or done). 1: REJECTED, a check ran and failed. 2: FAULT_OR_UNSETTLED, or a wrong command line.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx

from .audit import Audit, ChatAudit, Tools
from .billing import reconcile_file
from .challenge import choose
from .client import Client
from .profile import Profile, folder_digest
from .record import Record, chat_turns, records
from .stream import read_stream
from .tools import FL2Verifier, HiddenZKVerifier
from .verdict import Report, Unsettled, Verdict
from .wire import parse_json

EXIT = {Verdict.VERIFIED: 0, Verdict.REJECTED: 1, Verdict.FAULT_OR_UNSETTLED: 2}


def worst(verdicts: Sequence[str]) -> Verdict:
    order = Verdict.REJECTED, Verdict.FAULT_OR_UNSETTLED
    return next((x for x in order if x in verdicts), Verdict.VERIFIED if verdicts else Verdict.FAULT_OR_UNSETTLED)


def pin(args: argparse.Namespace) -> tuple[dict[str, Any], Verdict]:
    """Lays the provider's profile beside the client's own copies of the model's files. They must fit each other."""
    answer = httpx.get(args.url.rstrip("/") + "/v1/fp/profile", timeout=60)
    answer.raise_for_status()
    raw, data = answer.content, parse_json(answer.content)
    args.out.mkdir(parents=True)
    for name in {data["tokenizer"]["file"], data["template"]["file"], "tokenizer_config.json"}:
        if Path(name).name != name:
            raise ValueError(f"the profile names a file {name!r}")
        shutil.copy(args.model / name, args.out / name)
    if args.fl2_key:
        if Path(data["fl2"]["key"]).name != data["fl2"]["key"] or folder_digest(args.fl2_key) != data["fl2"]["key_digest"]:
            raise ValueError("the FL2 verifier key is not the one that the profile names")
        shutil.copytree(args.fl2_key, args.out / data["fl2"]["key"])
    (args.out / "profile.json").write_bytes(raw)
    profile = Profile.load(args.out, args.sha256)
    return {"profile": profile.id, "profile_sha256": profile.sha256, "fl2_key": bool(args.fl2_key)}, Verdict.VERIFIED


def digest(args: argparse.Namespace) -> tuple[dict[str, Any], Verdict]:
    return {"key_digest": folder_digest(args.folder)}, Verdict.VERIFIED


def _client(args: argparse.Namespace) -> Client:
    return Client(args.url, args.profile, args.records, os.environ.get("FL2SERVE_API_KEY"))


def _so_far(args: argparse.Namespace) -> tuple[list[dict[str, str]], dict[str, Any]]:
    """The messages of the chat that a question goes on with, from its last record, and the question's place in it."""
    if args.chat is None:
        return [], {}
    turns = chat_turns(args.records, args.chat) if args.records.is_dir() else []
    if not turns:
        return [], {"chat": args.chat, "turn": 0}
    number, last = turns[-1]
    said = {"role": "assistant", "content": read_stream(last.read("stream.sse")).text}
    return [*last.request["messages"], said], {"chat": args.chat, "turn": number + 1}


def chat(args: argparse.Namespace) -> tuple[dict[str, Any], Verdict]:
    with _client(args) as client:
        messages, place = _so_far(args)
        options = {"max_tokens": args.max_tokens, "temperature": args.temperature} | place
        stream = client.chat.completions.create(messages=[*messages, {"role": "user", "content": args.text}], stream=True, **options)
        for chunk in stream:
            for choice in chunk.choices:
                print(choice.delta.content or "", end="", file=sys.stderr, flush=True)
        print(file=sys.stderr)
    usage = stream.stage1.receipt["usage"] if stream.stage1 else None
    return {"record": str(stream.record.folder), "req_id": stream.record.req_id, "usage": usage} | stream.report.as_dict(), stream.report.verdict


def check(args: argparse.Namespace) -> tuple[dict[str, Any], Verdict]:
    reports = {str(path): Record(path).check_stage1(args.profile)[0] for path in args.record}
    return {"records": {path: report.as_dict() for path, report in reports.items()}}, worst([x.verdict for x in reports.values()])


def _checked(args: argparse.Namespace) -> tuple[dict[str, tuple[Record, dict[str, int]]], dict[str, str]]:
    """The records whose receipts pass, by request, and the verdicts of the others."""
    good, others = {}, {}
    for record in records(args.records):
        report, stage1 = record.check_stage1(args.profile)
        if report.verdict == Verdict.VERIFIED:
            good[stage1.receipt["req_id"]] = record, stage1.receipt["usage"]
        else:
            others[record.folder.name] = f"{report.verdict}: {', '.join(report.reasons)}"
    return good, others


def choose_(args: argparse.Namespace) -> tuple[dict[str, Any], Verdict]:
    """A chat is drawn as one, with the tokens of all its turns."""
    good, others = _checked(args)
    sizes: dict[str, int] = {}
    for req_id, (record, usage) in good.items():
        unit = f"chat:{record.turn[0]}" if record.turn else req_id
        sizes[unit] = sizes.get(unit, 0) + usage["total"]
    plan = choose(sizes, args.rate)
    return {
        "chosen": [x for x in plan.chosen if x in good], "chosen_chats": [x.removeprefix("chat:") for x in plan.chosen if x not in good],
        "requests": len(good), "tokens": sum(plan.tokens.values()), "rate": plan.rate,
        "expected_audited_tokens": round(plan.expected_tokens, 1),
        "chance_to_draw_a_bad_request": {f"{share:.1%} of tokens bad": round(plan.detection(share), 4) for share in args.cheated},
        "not_eligible": others,
    }, Verdict.VERIFIED


def _tools(args: argparse.Namespace) -> Tools:
    return Tools(FL2Verifier(tuple(shlex.split(args.fl2_verifier))), HiddenZKVerifier(tuple(shlex.split(args.fl2hz))))


def _verify(profile: Profile, record: Record, folder: Path, tools: Tools) -> Report:
    report = Audit(profile, record, folder, tools).verify()
    _write(folder, report)
    return report


def _write(folder: Path, report: Report) -> None:
    """Beside the bundle and never inside it, where a provider could have put one."""
    folder.with_name(folder.name + ".report.json").write_text(json.dumps(report.as_dict(), indent=1))


def verify(args: argparse.Namespace) -> tuple[dict[str, Any], Verdict]:
    report = _verify(args.profile, Record(args.record), args.bundle, _tools(args))
    return report.as_dict(), report.verdict


def audit(args: argparse.Namespace) -> tuple[dict[str, Any], Verdict]:
    """Challenge, wait, fetch and verify."""
    good, _ = _checked(args)
    if unknown := set(args.req_id) - good.keys():
        raise ValueError(f"no checked record of {', '.join(sorted(unknown))}")
    with _client(args) as client:
        audit_id = client.audits.challenge(args.req_id)
        client.audits.wait(audit_id, args.wait)
        folders = {req_id: client.audits.fetch(audit_id, good[req_id][0]) for req_id in args.req_id}
    reports = {req_id: _verify(args.profile, good[req_id][0], folder, _tools(args)) for req_id, folder in folders.items()}
    return {"audit_id": audit_id, "requests": {x: report.as_dict() for x, report in reports.items()}}, worst([x.verdict for x in reports.values()])


def audit_chat(args: argparse.Namespace) -> tuple[dict[str, Any], Verdict]:
    """Challenge all turns of a chat at once, wait, fetch and verify. A turn whose bundle does not come leaves the chat unsettled."""
    turns = chat_turns(args.records, args.chat)
    if not turns:
        raise ValueError(f"no record of the chat {args.chat!r}")
    audit_id, folders, trouble = None, {}, []
    with _client(args) as client:
        try:
            audit_id = client.audits.challenge([x for _, record in turns if (x := record.served_as)])
            client.audits.wait(audit_id, args.wait)
        except Unsettled as why:
            trouble.append(str(why))
        for number, record in turns if not trouble else ():
            try:
                folders[record.folder] = client.audits.fetch(audit_id, record)
            except Unsettled as why:
                trouble.append(f"turn {number}: {why}")
    whole = ChatAudit(args.profile, [(number, record, folders.get(record.folder)) for number, record in turns], _tools(args))
    report = whole.verify()
    for (_, record, folder), own in zip(whole.turns, whole.reports):
        if folder:
            _write(folder, own)
    return {"audit_id": audit_id, "chat": args.chat, "not_fetched": trouble} | report.as_dict(), report.verdict


def _proved(record: Record) -> bool:
    reports = [json.loads(path.read_text()) for path in record.folder.glob("audit/*.report.json")]
    return any(report["verdict"] == Verdict.VERIFIED for report in reports)


def bill(args: argparse.Namespace) -> tuple[dict[str, Any], Verdict]:
    good, others = _checked(args)
    columns = dict(pair.split("=", 1) for pair in args.column)
    proved = [req_id for req_id, (record, _) in good.items() if _proved(record)]
    result = reconcile_file(args.invoice, {req_id: usage for req_id, (_, usage) in good.items()}, proved, columns)
    if others:  # A row for one of these stands above as row_without_record.
        result["records_without_a_good_receipt"] = others
        result["verdict"] = str(worst([result["verdict"], Verdict.FAULT_OR_UNSETTLED]))
        result["match_status"] = result["verdict"]
    return result, Verdict(result["verdict"])


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="fl2serve", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = top.add_subparsers(required=True, metavar="COMMAND")

    def command(run: Any, name: str, about: str, *needs: str) -> argparse.ArgumentParser:
        made = commands.add_parser(name, help=about, description=about)
        made.set_defaults(run=run)
        if "profile" in needs:
            made.add_argument("--profile", type=Path, required=True, help="folder made by `fl2serve pin`")
            made.add_argument("--profile-sha256", help="refuse any other profile")
        if "url" in needs:
            made.add_argument("--url", required=True, help="the provider; the key is read from FL2SERVE_API_KEY")
        if "records" in needs:
            made.add_argument("--records", type=Path, required=True)
        if "tools" in needs:
            made.add_argument("--fl2-verifier", default=os.environ.get("FL2SERVE_VERIFIER", "verifier"), help="FL2's verifier with patch 0002")
            made.add_argument("--fl2hz", default=os.environ.get("FL2SERVE_FL2HZ", "fl2hz"), help="hidden-zk/verifier's program")
        return made

    p = command(pin, "pin", "fix a provider's profile together with your own copy of the model's files", "url")
    p.add_argument("--model", type=Path, required=True, help="your copy of the model's folder (tokenizer.json, tokenizer_config.json, template)")
    p.add_argument("--fl2-key", type=Path, help="folder with FL2's verifier key (proof.thin, proof.seal)")
    p.add_argument("--sha256", help="refuse any other profile")
    p.add_argument("out", type=Path)
    p = command(digest, "key-digest", "the key_digest of a folder with FL2's verifier key")
    p.add_argument("folder", type=Path)
    p = command(chat, "chat", "send one question, record the reply and check its receipt", "url", "profile", "records")
    p.add_argument("--max-tokens", type=int)
    p.add_argument("--temperature", type=float, default=1.0)
    p.add_argument("--chat", metavar="NAME", help="begin a chat of this name, or go on with the one that is in the records")
    p.add_argument("text")
    p = command(check, "check", "check the receipts of records again, offline", "profile")
    p.add_argument("record", type=Path, nargs="+")
    p = command(choose_, "choose", "draw requests and whole chats to audit, by tokens and with your own randomness", "profile", "records")
    p.add_argument("--rate", type=float, default=0.05, help="0.01 to 0.05 of all tokens")
    p.add_argument("--cheated", type=float, nargs="+", default=[0.01, 0.05, 0.2], help="shares of bad tokens to state the odds for")
    p = command(audit, "audit", "challenge requests, wait for the proofs, fetch and verify them", "url", "profile", "records", "tools")
    p.add_argument("--wait", type=float, default=7200, help="seconds")
    p.add_argument("req_id", nargs="+")
    p = command(audit_chat, "audit-chat", "the same for all turns of a chat, with one verdict on the whole", "url", "profile", "records", "tools")
    p.add_argument("--wait", type=float, default=7200, help="seconds")
    p.add_argument("chat")
    p = command(verify, "verify", "verify one bundle that is on disk", "profile", "tools")
    p.add_argument("record", type=Path)
    p.add_argument("bundle", type=Path)
    p = command(bill, "bill", "compare an invoice (CSV, JSON) with your records, field by field", "profile", "records")
    p.add_argument("--column", action="append", default=[], metavar="NAME=THEIRS", help="the invoice's name for one of our fields")
    p.add_argument("invoice", type=Path)
    return top


def main(words: Sequence[str] | None = None) -> int:
    args = parser().parse_args(words)
    try:
        if hasattr(args, "profile"):
            args.profile = Profile.load(args.profile, args.profile_sha256)
        result, verdict = args.run(args)
    except Unsettled as why:
        result, verdict = {"verdict": str(Verdict.FAULT_OR_UNSETTLED), "reasons": [why.reason], "detail": why.detail}, Verdict.FAULT_OR_UNSETTLED
    except (ValueError, KeyError, OSError, httpx.HTTPError) as why:  # Wrong files or options: nothing was judged.
        result, verdict = {"verdict": str(Verdict.FAULT_OR_UNSETTLED), "reasons": ["not_run"], "detail": f"{type(why).__name__}: {why}"}, Verdict.FAULT_OR_UNSETTLED
    print(json.dumps(result, indent=1))
    return EXIT[verdict]


if __name__ == "__main__":
    sys.exit(main())
