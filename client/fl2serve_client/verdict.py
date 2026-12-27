"""Three verdicts that never mix (PROTOCOL.md section 10), and the checks that lead to them."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class Verdict(StrEnum):
    VERIFIED = "VERIFIED"
    REJECTED = "REJECTED"
    FAULT_OR_UNSETTLED = "FAULT_OR_UNSETTLED"


class CheckFailed(Exception):
    """A check ran on authentic, complete material and failed."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason, self.detail = reason, detail


class Unsettled(Exception):
    """Something needed for a check is missing, late, damaged or unknown. This accuses nobody and passes nothing."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason, self.detail = reason, detail


@dataclass
class Check:
    name: str
    status: str  # passed | failed | unsettled
    ms: float
    reason: str = ""
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {"name": self.name, "status": self.status, "ms": round(self.ms, 3)}
        if self.reason:
            result |= {"reason": self.reason, "detail": self.detail}
        return result


@dataclass
class Report:
    """Runs named checks. A failed one wins over an unsettled one; with neither, and all expected ones run, it is a yes."""

    subject: str
    expected: tuple[str, ...]
    checks: list[Check] = field(default_factory=list)
    facts: dict[str, Any] = field(default_factory=dict)

    @contextmanager
    def check(self, name: str) -> Iterator[None]:
        """Swallows only the two outcomes of a check. Any other error is this program's own and must not read as a verdict."""
        start = time.perf_counter()
        outcome = ("passed", "", "")
        try:
            yield
        except CheckFailed as failure:
            outcome = ("failed", failure.reason, failure.detail)
        except Unsettled as fault:
            outcome = ("unsettled", fault.reason, fault.detail)
        self.checks.append(Check(name, outcome[0], (time.perf_counter() - start) * 1e3, *outcome[1:]))

    def run(self, name: str, step: Callable[[], Any]) -> Any:
        result = None
        with self.check(name):
            result = step()
        return result

    def passed(self, *names: str) -> bool:
        good = {check.name for check in self.checks if check.status == "passed"}
        return good.issuperset(names)

    @property
    def not_run(self) -> list[str]:
        ran = {check.name for check in self.checks}
        return [name for name in self.expected if name not in ran]

    @property
    def verdict(self) -> Verdict:
        if any(check.status == "failed" for check in self.checks):
            return Verdict.REJECTED
        if self.passed(*self.expected) and all(check.status == "passed" for check in self.checks):
            return Verdict.VERIFIED
        return Verdict.FAULT_OR_UNSETTLED

    @property
    def reasons(self) -> list[str]:
        return [check.reason for check in self.checks if check.status != "passed"] or (["not_run"] if self.not_run else [])

    def as_dict(self) -> dict[str, Any]:
        return {
            "subject": self.subject, "verdict": str(self.verdict), "reasons": self.reasons,
            "checks": [check.as_dict() for check in self.checks], "not_run": self.not_run, **self.facts,
        }
