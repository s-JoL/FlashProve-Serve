"""The client's own evidence. Every file is written once, and before anything in it is interpreted."""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .profile import Profile
from .receipt import CHECKS, Asked, Stage1, verify_stage1
from .stream import read_stream
from .verdict import Report, Unsettled
from .wire import canonical, parse_json


def fl2_temperature(value: float) -> int:
    """OpenAI's temperature in FL2's 256ths: 0.7 is 179, 1 is 256."""
    units = round(value * 256)
    if not 0 <= units <= 320:
        raise ValueError("FL2 takes temperatures from 0 to 1.25")
    return units


@dataclass(frozen=True)
class Record:
    folder: Path

    @classmethod
    def begin(cls, root: Path, body: bytes, asked: dict[str, Any]) -> Record:
        """Fixes the request, the hand and the nonce on disk before the request leaves."""
        name = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "-" + asked["client_nonce"][:12]
        folder = root / name
        folder.mkdir(parents=True)
        record = cls(folder)
        record.write("request.body", body)
        record.write("asked.json", canonical(asked))
        return record

    def write(self, name: str, content: bytes) -> Path:
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "xb") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        return path

    def read(self, name: str) -> bytes:
        try:
            return (self.folder / name).read_bytes()
        except FileNotFoundError:
            raise Unsettled("record_incomplete", f"the record lacks {name}") from None

    @property
    def asked(self) -> dict[str, Any]:
        return parse_json(self.read("asked.json"))

    @property
    def request(self) -> dict[str, Any]:
        return parse_json(self.read("request.body"))

    @property
    def req_id(self) -> str | None:
        try:
            return parse_json(self.read("stage1.json"))["req_id"]
        except Unsettled:
            return None

    @property
    def served_as(self) -> str | None:
        """The provider's name for the request, also where the stream broke ahead of its receipt."""
        path = self.folder / "response.json"
        return self.req_id or (parse_json(path.read_bytes())["req_id"] if path.is_file() else None)

    @property
    def turn(self) -> tuple[str, int] | None:
        """The chat that this request belongs to, and its place there, as this client named them."""
        fp = self.request.get("fp") or {}
        return (fp["chat"], fp["turn"]) if "chat" in fp else None

    def as_asked(self, profile: Profile) -> Asked:
        request, asked = self.request, self.asked
        limit = request.get("max_completion_tokens", request.get("max_tokens"))
        return Asked(
            body=self.read("request.body"), nonce=bytes.fromhex(asked["client_nonce"]),
            server_seed_commit=bytes.fromhex(asked["server_seed_commit"]), temperature=fl2_temperature(request["temperature"]),
            public_prompt=profile.renderer.public_tokens(request["messages"]), max_tokens=limit,
        )

    def check_stage1(self, profile: Profile) -> tuple[Report, Stage1 | None]:
        """Judges the recorded bytes. It can be repeated at any time, without the network."""
        report, stage1 = Report("stage1", ("stream", *CHECKS)), None
        with report.check("stream"):
            if self.asked["profile_sha256"] != profile.sha256:
                raise Unsettled("profile_unknown", "the request was sent under another profile")
            reply = read_stream(self.read("stream.sse"))
        if report.passed("stream"):
            stage1 = verify_stage1(profile, self.as_asked(profile), reply, report)
        return report, stage1


def records(root: Path) -> Iterator[Record]:
    for path in sorted(root.iterdir()):
        if (path / "asked.json").is_file():
            yield Record(path)


def chat_turns(root: Path, chat: str) -> list[tuple[int, Record]]:
    """The requests of a chat by their turns. One that the provider refused outright was never served, and is none."""
    found = [(record.turn[1], record) for record in records(root) if record.turn and record.turn[0] == chat]
    return sorted((x for x in found if not (x[1].folder / "error.body").exists()), key=lambda x: (x[0], x[1].folder.name))
