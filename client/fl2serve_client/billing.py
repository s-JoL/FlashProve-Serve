"""Compares an invoice from outside with the client's own signed receipts, row by row and field by field."""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from .receipt import USAGE
from .verdict import Verdict
from .wire import parse_json

NUMBER = re.compile(r"0|[1-9][0-9]{0,15}")


class MatchStatus(StrEnum):
    RECEIPT_MATCHED = "RECEIPT_MATCHED"
    PROOF_VERIFIED = "PROOF_VERIFIED"
    MIXED = "MIXED"


@dataclass(frozen=True)
class Row:
    req_id: str
    counts: dict[str, int]
    line: int


@dataclass
class Finding:
    req_id: str
    verdict: Verdict
    reason: str = ""
    differences: dict[str, Any] = field(default_factory=dict)
    evidence: str = "receipt"  # or "proof", if an audit of this request was verified

    @property
    def match_status(self) -> str:
        if self.verdict != Verdict.VERIFIED:
            return str(self.verdict)
        return str(MatchStatus.PROOF_VERIFIED if self.evidence == "proof" else MatchStatus.RECEIPT_MATCHED)

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {"req_id": self.req_id, "verdict": str(self.verdict), "evidence": self.evidence}
        result["match_status"] = self.match_status
        if self.reason:
            result["reason"] = self.reason
        if self.differences:
            result["differences"] = self.differences
        return result


def read_invoice(raw: bytes, columns: Mapping[str, str] | None = None) -> list[Row]:
    """CSV with a header, a JSON list of rows, or one JSON object a line. `columns` maps our names to the invoice's."""
    text, names = raw.decode("utf-8-sig"), {name: name for name in ("req_id", *USAGE)} | dict(columns or {})
    if text.lstrip()[:1] in ("[", "{"):
        rows = parse_json(text) if text.lstrip()[0] == "[" else [parse_json(line) for line in text.splitlines() if line.strip()]
    else:
        rows = list(csv.DictReader(io.StringIO(text), strict=True))
    return [_row(row, names, i) for i, row in enumerate(rows, 1)]


def _row(row: Any, names: Mapping[str, str], line: int) -> Row:
    if not isinstance(row, dict) or any(row.get(name) in (None, "") for name in names.values()):
        raise ValueError(f"row {line} lacks one of the columns {', '.join(names.values())}")
    counts = {}
    for name in USAGE:
        value = row[names[name]]
        if isinstance(value, bool) or not NUMBER.fullmatch(str(value).strip()):
            raise ValueError(f"row {line}: {names[name]} is no whole number")
        counts[name] = int(value)
    return Row(str(row[names["req_id"]]).strip().removeprefix("chatcmpl-"), counts, line)


def reconcile(rows: Sequence[Row], receipts: Mapping[str, Mapping[str, int]], proved: Sequence[str] = ()) -> dict[str, Any]:
    """`receipts` holds the usage of every request in the client's own record whose stage-1 check passed.

    A count that contradicts a signed receipt is REJECTED. No row for a request, several, or a row without a record is
    unsettled: a row may come late, one of two may be a correction, and the client may lack a record.
    """
    by_id: dict[str, list[Row]] = {}
    for row in rows:
        by_id.setdefault(row.req_id, []).append(row)
    findings = []
    for req_id, usage in receipts.items():
        evidence = "proof" if req_id in proved else "receipt"
        found = by_id.pop(req_id, [])
        if not found:
            findings.append(Finding(req_id, Verdict.FAULT_OR_UNSETTLED, "row_missing", evidence=evidence))
            continue
        if len(found) > 1:
            findings.append(Finding(req_id, Verdict.FAULT_OR_UNSETTLED, "row_repeated", {"rows": [row.line for row in found]}, evidence))
            continue
        wrong = {name: {"billed": found[0].counts[name], "signed": usage[name]} for name in USAGE if found[0].counts[name] != usage[name]}
        if not wrong:
            findings.append(Finding(req_id, Verdict.VERIFIED, evidence=evidence))
        elif wrong.keys() == {"cached"}:
            findings.append(Finding(req_id, Verdict.REJECTED, "cached_claim_differs", wrong, "receipt"))
        else:
            reason = "counts_differ" if "total" in wrong else "tokens_moved_between_fields"
            findings.append(Finding(req_id, Verdict.REJECTED, reason, wrong, evidence))
    findings += [Finding(req_id, Verdict.FAULT_OR_UNSETTLED, "row_without_record") for req_id in by_id]
    verdicts = {finding.verdict for finding in findings}
    overall = next((x for x in (Verdict.REJECTED, Verdict.FAULT_OR_UNSETTLED) if x in verdicts), Verdict.VERIFIED)
    if not findings:
        overall = Verdict.FAULT_OR_UNSETTLED
    status = str(overall)
    if overall == Verdict.VERIFIED:
        matches = {finding.match_status for finding in findings}
        status = matches.pop() if len(matches) == 1 else str(MatchStatus.MIXED)
    total = lambda source: {name: sum(counts[name] for counts in source) for name in USAGE}
    return {
        "verdict": str(overall), "match_status": status, "requests": len(receipts), "rows": len(rows),
        "billed": total([row.counts for row in rows]), "signed": total(receipts.values()),
        "claimed_only": ["cached"], "findings": [finding.as_dict() for finding in findings],
    }


def reconcile_file(path: Path, receipts: Mapping[str, Mapping[str, int]], proved: Sequence[str] = (), columns: Mapping[str, str] | None = None) -> dict[str, Any]:
    return reconcile(read_invoice(path.read_bytes(), columns), receipts, proved)
