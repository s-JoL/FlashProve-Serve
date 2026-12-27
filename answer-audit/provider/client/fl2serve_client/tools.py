"""The two native verifiers behind plain command lines: FL2's own, with patch 0002, and fl2hz."""

from __future__ import annotations

import json
import subprocess
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .profile import Profile, folder_digest
from .verdict import CheckFailed, Unsettled
from .wire import P, SPAN, VERSION_1, Batch, canonical, parse_json, sha256_hex

COMMIT_PROGRAMS = {"weights": "ranges", "safeguard": "guard"}  # FL2's names in client/src/road/proofs.rs


def run(command: Sequence[str | Path], timeout: float) -> tuple[int, str, str]:
    try:
        done = subprocess.run([str(word) for word in command], capture_output=True, text=True, errors="replace", timeout=timeout)
    except (FileNotFoundError, PermissionError):
        raise Unsettled("tool_missing", str(command[0])) from None
    except subprocess.TimeoutExpired:
        raise Unsettled("tool_timeout", f"{command[0]} took over {timeout:.0f} s") from None
    return done.returncode, done.stdout, done.stderr


def once(done: dict[Any, Any] | None, named: Any, step: Callable[[], Any]) -> Any:
    """Runs the step, or gives what it gave for the same name before. A failed check and a fault are outcomes too."""
    if done is None:
        return step()
    if named not in done:
        try:
            done[named] = step(), None
        except (CheckFailed, Unsettled) as why:
            done[named] = None, why
    result, why = done[named]
    if why:
        raise why
    return result


@dataclass(frozen=True)
class BatchFacts:
    """One input line of the export: the coins, and what FL2's public checks of a request need."""

    batch: Batch
    first: int
    values: tuple[int, ...]
    rows: int
    spans: int
    start: int | None
    closing_lag: int
    listed: tuple[int, int]
    toy: bool
    export: dict[str, Any]
    said: str = ""  # the verifier's last line
    depths: tuple[int, ...] | None = None  # of each number's first span, in a batch that nests chats

    def value(self, number: int) -> int:
        return self.values[number - self.first]

    def row0(self, number: int) -> int:
        return SPAN * (number % self.spans)

    def shared(self, number: int) -> int:
        """How many rows of earlier turns this turn reads as the beginning of its own text."""
        return SPAN * self.depths[number - self.first] if self.depths else 0


def read_export(document: Any, number: int, profile: Profile, toy: bool) -> BatchFacts:
    """Takes the input line that serves this request, and refuses numbers that are no field elements."""

    def elements(values: Sequence[str]) -> tuple[int, ...]:
        numbers = tuple(int.from_bytes(bytes.fromhex(value), "little") for value in values)
        if any(len(value) != 32 for value in values) or any(x >= P for x in numbers):
            raise ValueError("a field element is malformed")
        return numbers

    try:
        line = next((line for line in document["lines"] if line["first"] <= number < line["first"] + line["count"]), None)
        if line is None:
            raise CheckFailed("number_outside_batch", f"the batch has no request {number}")
        batch = Batch(
            count=document["count"], root=bytes.fromhex(document["batch_root"]), k=elements(line["k"]), vocabulary=line["vocabulary"],
            **{name: elements(line[name]) for name in ("rh", "rl", "wh", "wl")},
            forbidden_sys=profile.forbidden_sys, forbidden_think=profile.forbidden_think,
        )
        depths = line.get("depths")
        if depths is not None and (len(depths) != line["count"] or any(type(x) is not int or x < 0 for x in depths)):
            raise ValueError("the depths are malformed")
        return BatchFacts(
            batch, line["first"], elements(line["values"]), line["rows"], line["spans"], line["start"],
            line["closing_lag"] or 0, tuple(line["listed"]), toy, document, depths=depths and tuple(depths),
        )
    except (KeyError, TypeError, ValueError, OverflowError) as why:
        raise Unsettled("export_malformed", f"{type(why).__name__}: {why}") from None


@dataclass(frozen=True)
class FL2Verifier:
    """`command` is the verifier's path, or a longer command that ends with it."""

    command: tuple[str, ...]
    timeout: float = 3600.0
    _committed: dict[tuple[str, ...], str] = field(default_factory=dict, repr=False, compare=False)
    _done: dict[Any, Any] | None = field(default=None, repr=False, compare=False)  # outcomes by the files' hashes, if they are to be kept

    def verify(self, profile: Profile, folder: Path, number: int, own: dict[str, Any] | None = None, line: bytes | None = None) -> BatchFacts:
        """Checks the batch proof under the pinned key. `own` and `line` are the client's request and FL2's receipt of it."""
        pins, key = profile["fl2"], profile.fl2_key_folder
        if not key.is_dir():
            raise Unsettled("fl2_key_missing", "the pinned verifier key is not on this machine")
        if folder_digest(key) != pins["key_digest"]:
            raise Unsettled("fl2_key_differs", "the local verifier key is not the pinned one")
        proof, keep = folder / "proof", folder / "keep"
        if not proof.is_file():
            raise Unsettled("fl2_proof_missing", "the bundle has no FL2 proof")
        words = [*self.command, key / "proof.thin", proof, "--seal", key / "proof.seal"]
        for stack in pins["commitments"]:
            for option, name in ("--head", f"{stack}.proof"), ("--names", f"{stack}.names"):
                if not (keep / name).is_file():
                    raise Unsettled("fl2_keep_missing", f"the bundle lacks keep/{name}")
                words += [option, f"{stack}={keep / name}"]
        if (folder / "layout").is_file():
            words += ["--layout", folder / "layout"]
        if pins.get("toy"):
            words.append("--toy")
        files = [path for path in (proof, folder / "layout", *sorted(keep.glob("*"))) if path.is_file()]
        named = pins["key_digest"], canonical(own), line, *((path.name, sha256_hex(path.read_bytes())) for path in files)
        document, toy, last = once(self._done, named, lambda: self._batch(pins, key, keep, words, own, line))
        return replace(read_export(document, number, profile, toy), said=last)

    def _batch(
        self, pins: dict[str, Any], key: Path, keep: Path, words: list[str | Path], own: dict[str, Any] | None, line: bytes | None,
    ) -> tuple[Any, bool, str]:
        """The verifier's export, whether its key is a toy, and its last line."""
        with tempfile.TemporaryDirectory(prefix="fl2serve-") as work:
            export = Path(work) / "client-inputs.json"
            words = [*words, "--export-client-inputs", export]
            if own is not None:
                (Path(work) / "requests").write_bytes(canonical(own) + b"\n")
                (Path(work) / "receipts").write_bytes(line or b"")
                words += ["--requests", Path(work) / "requests", "--receipts", Path(work) / "receipts"]
            said = self._yes(words)
            try:
                document = parse_json(export.read_bytes())
            except (FileNotFoundError, ValueError):
                raise Unsettled("export_missing", "the verifier exported nothing: it lacks patch 0002") from None
        toy = said.splitlines()[-1].startswith(("YES TOY", "YES UNCERTIFIED"))
        if toy and not pins.get("toy"):
            raise CheckFailed("fl2_toy_key", "the key is a toy but the profile does not say so")
        for stack, commitment in pins["commitments"].items():
            self._check_commitment(said, stack, commitment, pins, key, keep)
        return document, toy, said.splitlines()[-1]

    def _yes(self, words: Sequence[str | Path]) -> str:
        code, said, errors = run(words, self.timeout)
        last = (said.strip().splitlines() or errors.strip().splitlines() or [""])[-1]
        if code == 1 and last.startswith("NO") and not last.startswith("NO VERDICT"):
            raise CheckFailed("fl2_rejects", last[:300])
        if code or not last.startswith("YES"):
            raise Unsettled("fl2_no_verdict", f"exit code {code}: {last[:300]}")
        return said.strip()

    def _check_commitment(self, said: str, stack: str, pinned: str, pins: dict[str, Any], key: Path, keep: Path) -> None:
        """A YES is about whatever weights the proof names. Only the pinned ID makes it a YES about this model.

        FL2 counts it only beside the YES of the commit proof that names the same commitment, which holds for all batches.
        """
        named = _named(said, stack)
        if named.split()[1] != pinned:
            raise CheckFailed("fl2_commitment_differs", f"the batch was proved for other {stack}")
        program, proof = COMMIT_PROGRAMS.get(stack), keep / f"{stack}.proof"
        if program is None or not (key / f"{program}.thin").is_file():
            raise Unsettled("fl2_commit_program_missing", f"the key has no program for the commit proof of {stack}")
        known = pins["key_digest"], stack, sha256_hex(proof.read_bytes()), sha256_hex((keep / f"{stack}.names").read_bytes())
        if known not in self._committed:
            words = [*self.command, key / f"{program}.thin", proof, "--seal", key / f"{program}.seal", "--names", f"{stack}={keep / stack}.names"]
            self._committed[known] = _named(self._yes(words + ["--toy"] * bool(pins.get("toy"))), stack)
        if self._committed[known] != named:
            raise CheckFailed("fl2_commitment_differs", f"the commit proof of {stack} is about another commitment than the batch")


def _named(said: str, stack: str) -> str:
    """The verifier's line on a commitment: its name, its ID and the hash of its head."""
    line = next((line for line in said.splitlines() if line.startswith(stack + " ") and len(line.split()) == 3), None)
    if line is None:
        raise Unsettled("fl2_commitment_missing", f"the verifier named no commitment of {stack}")
    return line


@dataclass(frozen=True)
class HiddenZKVerifier:
    """fl2hz (hidden-zk/verifier): rebuilds the public blocks in Rust, and checks a PLONK proof of the pinned program."""

    command: tuple[str, ...]
    timeout: float = 600.0
    _done: dict[Any, Any] | None = field(default=None, repr=False, compare=False)

    def _ask(self, *words: str | Path) -> tuple[str, dict[str, Any]]:
        code, said, errors = run([*self.command, *words], self.timeout)
        try:
            answer = json.loads(said.strip().splitlines()[-1])
            verdict = answer["verdict"]
        except (IndexError, KeyError, TypeError, ValueError):
            raise Unsettled("fl2hz_no_verdict", f"exit code {code}: {(errors or said).strip()[-300:]}") from None
        if {0: "ACCEPT", 1: "REJECT", 2: "FAULT"}.get(code) != verdict or verdict == "FAULT":
            raise Unsettled("fl2hz_no_verdict", f"exit code {code}: {str(answer.get('reason', ''))[:300]}")
        return verdict, answer

    def blocks(self, record: dict[str, Any], export: dict[str, Any]) -> dict[str, Any]:
        """The batch block, the request block and its digest, from the client's record and the export alone."""
        with tempfile.TemporaryDirectory(prefix="fl2serve-") as work:
            paths = [Path(work) / name for name in ("record.json", "export.json")]
            for path, value in zip(paths, (record, export)):
                path.write_bytes(canonical(value))
            verdict, answer = self._ask("block", "--record", paths[0], "--export", paths[1])
        if verdict != "ACCEPT":  # Our own checks of the same record passed before this call.
            raise Unsettled("own_tools_disagree", str(answer.get("reason", ""))[:300])
        return answer

    def verify(self, profile: Profile, proof: Path, public_values: bytes, magic: bytes = VERSION_1) -> None:
        """`magic` begins the request's block, and says which of the two pinned programs must have made the proof."""
        key = profile.program_key(magic)
        named = key, public_values, sha256_hex(proof.read_bytes())
        once(self._done, named, lambda: self._verify(proof, public_values, key))

    def _verify(self, proof: Path, public_values: bytes, key: str) -> None:
        verdict, answer = self._ask("verify", proof, "--public-values", public_values.hex(), "--program-key", key)
        if verdict != "ACCEPT":
            raise CheckFailed("hidden_proof_rejected", str(answer.get("reason", ""))[:300])
