"""Export one customer's private record, rechecking local files before writing a portable zip."""

import argparse
import hashlib
import json
import os
import sqlite3
import zipfile
from pathlib import Path

from fl2serve_client import (
    Audit,
    FL2Verifier,
    HiddenZKVerifier,
    Profile,
    Record,
    Tools,
    Verdict,
)
from .ledger import fingerprint


def export(args):
    db = sqlite3.connect((args.state / "ledger.db").resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    req = args.request.removeprefix("chatcmpl-")
    row = db.execute("SELECT * FROM calls WHERE receipt='SIGNED' AND req=?", (req,)).fetchone()
    if not row:
        raise ValueError("No such signed call")
    pin = db.execute("SELECT pin FROM policy").fetchone()[0]
    profile = Profile.load(args.profile, pin)
    record = Record(args.state / "records" / row["folder"])
    report, stage = record.check_stage1(profile)
    if (
        report.verdict != Verdict.VERIFIED
        or not stage
        or stage.receipt["req_id"] != req
        or fingerprint(record) != row["evidence"]
    ):
        raise ValueError("Original receipt verification failed")
    files = {
        f"record/{name}": record.folder / name
        for name in ("asked.json", "request.body", "stage1.json", "stream.sse")
    }
    for name in ("profile.json", profile["template"]["file"], profile["tokenizer"]["file"]):
        files["profile/" + name] = profile.folder / name
    for f in profile.fl2_key_folder.iterdir():
        if f.is_file():
            files["profile/" + profile["fl2"]["key"] + "/" + f.name] = f
    if args.receipt_only:
        kind = "signature"
    else:
        job = db.execute(
            """SELECT j.audit_id,j.kind FROM jobs j LEFT JOIN requested m ON m.job=j.id
            WHERE (j.id=? AND ?='VERIFIED') OR (m.req=? AND m.outcome='VERIFIED')
            ORDER BY j.id LIMIT 1""",
            (row["cohort"], row["outcome"], req),
        ).fetchone()
        if not job:
            raise ValueError("No verified proof available. For a signed receipt alone pass --receipt-only.")
        kind = job["kind"]
        folder = record.folder / "audit" / job["audit_id"]
        if folder.resolve().parent != (record.folder / "audit").resolve():
            raise ValueError("Unexpected bundle location")
        tools = Tools(FL2Verifier((args.fl2,)), HiddenZKVerifier((args.fl2hz,)))
        audited = Audit(profile, record, folder, tools).verify()
        if audited.verdict != Verdict.VERIFIED or audited.facts.get("toy_key") is not False:
            raise ValueError("Offline check failed")
        for f in folder.rglob("*"):
            if f.is_file():
                files["bundle/" + f.relative_to(folder).as_posix()] = f
    manifest = {"req_id": req, "profile_sha256": pin, "evidence": kind, "sha256": {}}
    with zipfile.ZipFile(args.output, "x") as z:
        for name, f in files.items():
            if f.is_symlink() or ".." in Path(name).parts or "\\" in name or ":" in name:
                raise ValueError("Unexpected entry")
            content = f.read_bytes()
            z.writestr(name, content)
            manifest["sha256"][name] = hashlib.sha256(content).hexdigest()
        z.writestr("manifest.json", json.dumps(manifest, indent=2) + "\n")
    print(
        json.dumps(
            {"req_id": req, "profile_sha256": pin, "evidence": kind, "bytes": args.output.stat().st_size}
        )
    )


if __name__ == "__main__":
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--state", type=Path, required=True)
    p.add_argument("--profile", type=Path, required=True)
    p.add_argument("--fl2", default="verifier")
    p.add_argument("--fl2hz", default="fl2hz")
    p.add_argument("--receipt-only", action="store_true")
    p.add_argument("request")
    p.add_argument("output", type=Path)
    export(p.parse_args())
