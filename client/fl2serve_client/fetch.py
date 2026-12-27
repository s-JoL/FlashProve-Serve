"""Asks for audits and brings their bundles into the record. A late, refused or cut answer is never more than unsettled."""

from __future__ import annotations

import io
import re
import tarfile
import time
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

import httpx

from .record import Record
from .verdict import Unsettled
from .wire import canonical, sha256_hex

if TYPE_CHECKING:
    from .client import Client

NAME = re.compile(r"(?!.*\.\.)[A-Za-z0-9_][A-Za-z0-9_.-]*(/[A-Za-z0-9_][A-Za-z0-9_.-]*){0,3}")
MOST_FILES, MOST_BYTES, MOST_AUDITS = 256, 1 << 31, 32


class Audits:
    def __init__(self, client: Client) -> None:
        self._client = client

    def challenge(self, req_ids: Sequence[str]) -> str:
        """The key makes a repeated call open the same audit. After one that failed or expired, the next key names it, so that a new one opens."""
        body, dead = {"items": [{"req_id": x} for x in req_ids]}, []
        for _ in range(MOST_AUDITS):
            key = sha256_hex(canonical([*dead, *sorted(req_ids)]))
            answer = self._client._json("POST", "/v1/audits/challenge", json=body | {"idempotency_key": key})
            if not isinstance(answer.get("audit_id"), str):
                raise Unsettled("provider_error", "the challenge was answered without an audit_id")
            if answer.get("state") not in ("failed", "expired"):
                return answer["audit_id"]
            dead = [answer["audit_id"]]
        raise Unsettled("proof_missing", f"{MOST_AUDITS} audits of these requests are {answer['state']}")

    def wait(self, audit_id: str, seconds: float, pause: float = 5.0) -> None:
        """Returns once every proof of the audit is ready."""
        end = time.monotonic() + seconds
        while (state := self._client._json("GET", f"/v1/audits/{audit_id}").get("state")) != "ready":
            if state in ("failed", "expired"):
                raise Unsettled("proof_missing", f"the audit is {state}")
            if time.monotonic() + pause > end:
                raise Unsettled("proof_late", f"the audit is still {state} after {seconds:.0f} s")
            time.sleep(pause)

    def fetch(self, audit_id: str, record: Record) -> Path:
        """Lays the bundle into the record's folder audit/<audit_id>."""
        folder = record.folder / "audit" / re.sub(r"[^\w-]", "_", audit_id)
        if (folder / "bundle.json").is_file():
            return folder
        try:
            with self._client._http.stream("GET", f"/v1/audits/{audit_id}/bundle", params={"req_id": record.req_id}) as answer:
                if answer.status_code != 200:
                    raise Unsettled("proof_missing", f"the bundle was answered with {answer.status_code}")
                packed = bytearray()
                for piece in answer.iter_bytes():
                    packed += piece
                    if len(packed) > MOST_BYTES:
                        raise Unsettled("bundle_malformed", "the bundle is over 2 GiB")
        except httpx.HTTPError as why:
            raise Unsettled("network", type(why).__name__) from None
        unpack(bytes(packed), folder)
        return folder


def unpack(packed: bytes, folder: Path) -> None:
    """Writes plain files under plain names, bundle.json last, so that a folder that has it is whole."""
    try:
        with tarfile.open(fileobj=io.BytesIO(packed), mode="r:") as tar:
            entries = tar.getmembers()
            if len(entries) > MOST_FILES or not all(x.isreg() and not x.issparse() and NAME.fullmatch(x.name) for x in entries):
                raise Unsettled("bundle_malformed", "the archive holds more than plain files")
            files = {x.name: tar.extractfile(x).read() for x in entries}
    except (tarfile.TarError, EOFError, OSError):
        raise Unsettled("bundle_damaged", "the archive is cut or damaged") from None
    for name in sorted(files, key=lambda name: name == "bundle.json"):
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(files[name])
