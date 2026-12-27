"""Local single-account receipt ledger. SQLite transactions fix the draw before the first challenge."""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import time
from pathlib import Path

from fl2serve_client import Audit, Record, Unsettled, Verdict


class Ledger:
    def __init__(self, path: Path, profile: str, window: int, draws: int):
        if not 0.01 <= draws / max(1, window) <= 0.05 or window < 20 or not 1 <= draws <= 8:
            raise ValueError("Use 1–5% of requests, with 1–8 samples per complete window")
        self.window, self.draws, self.profile = window, draws, profile
        self.db = db = sqlite3.connect(path, timeout=15)
        db.row_factory = sqlite3.Row
        db.executescript("""
          PRAGMA journal_mode=WAL;
          PRAGMA synchronous=FULL;
          CREATE TABLE IF NOT EXISTS policy(id INTEGER PRIMARY KEY, pin TEXT, size INTEGER, draws INTEGER);
          CREATE TABLE IF NOT EXISTS calls(
            seq INTEGER PRIMARY KEY, started REAL NOT NULL, ended REAL, folder TEXT UNIQUE,
            req TEXT UNIQUE, receipt TEXT NOT NULL, usage TEXT, finish TEXT,
            evidence TEXT, cohort INTEGER, outcome TEXT, report TEXT);
          CREATE TABLE IF NOT EXISTS jobs(
            id INTEGER PRIMARY KEY, made REAL, roster_hash TEXT, chosen TEXT, state TEXT,
            audit_id TEXT, tries INTEGER DEFAULT 0, due REAL, error TEXT, ended REAL,
            kind TEXT NOT NULL DEFAULT 'random');
          CREATE TABLE IF NOT EXISTS requested(
            req TEXT PRIMARY KEY, job INTEGER UNIQUE, outcome TEXT NOT NULL, report TEXT);
          CREATE TABLE IF NOT EXISTS observations(
            job INTEGER, audit_id TEXT, state TEXT, observed REAL,
            PRIMARY KEY(job,audit_id,state));
        """)
        with db:
            db.execute("INSERT OR IGNORE INTO policy VALUES(1,?,?,?)", (profile, window, draws))
            if tuple(db.execute("SELECT pin,size,draws FROM policy").fetchone()) != (profile, window, draws):
                raise ValueError("Use a new state directory for a different pin or sampling policy")
            db.execute(
                "UPDATE calls SET receipt='INTERRUPTED',ended=? WHERE receipt='RECEIVING'", (time.time(),)
            )

    def begin(self):
        with self.db as db:
            return db.execute(
                "INSERT INTO calls(started,receipt) VALUES(?,'RECEIVING')", (time.time(),)
            ).lastrowid

    def fail(self, seq, reason):
        with self.db as db:
            db.execute(
                "UPDATE calls SET receipt=?,ended=? WHERE seq=? AND receipt='RECEIVING'",
                (reason, time.time(), seq),
            )

    def accept(self, seq, record, receipt):
        """Only called after local stage-one verification. No request text in the ledger."""
        req = receipt["req_id"]
        digest = fingerprint(record)
        with self.db as db:
            try:
                n = db.execute(
                    """UPDATE calls SET ended=?,folder=?,req=?,receipt='SIGNED',usage=?,finish=?,evidence=?
                    WHERE seq=? AND receipt='RECEIVING'""",
                    (
                        time.time(),
                        record.folder.name,
                        req,
                        json.dumps(receipt["usage"]),
                        receipt["finish_reason"],
                        digest,
                        seq,
                    ),
                )
            except sqlite3.IntegrityError:
                self.fail(seq, "DUPLICATE")
                return False
            if n.rowcount != 1:
                raise ValueError("Attempt already sealed")
            rows = db.execute(
                """SELECT seq,req,evidence FROM calls WHERE receipt='SIGNED'
                                 AND cohort IS NULL ORDER BY ended,seq LIMIT ?""",
                (self.window,),
            ).fetchall()
            if len(rows) == self.window:
                roster = json.dumps([tuple(r) for r in rows], separators=(",", ":")).encode()
                chosen = secrets.SystemRandom().sample([r["req"] for r in rows], self.draws)
                now = time.time()
                job = db.execute(
                    """INSERT INTO jobs(made,roster_hash,chosen,state,due)
                                    VALUES(?,?,?,'QUEUED',?)""",
                    (now, hashlib.sha256(roster).hexdigest(), json.dumps(chosen), now),
                ).lastrowid
                db.executemany(
                    "UPDATE calls SET cohort=?,outcome=? WHERE seq=?",
                    [
                        (job, "PENDING" if row["req"] in chosen else "NOT_SELECTED", row["seq"])
                        for row in rows
                    ],
                )
        return True

    def request_audit(self, req):
        """A targeted audit never changes the random draw or its population."""
        with self.db as db:
            row = db.execute("SELECT evidence FROM calls WHERE receipt='SIGNED' AND req=?", (req,)).fetchone()
            if not row:
                raise KeyError(req)
            previous = db.execute("SELECT job FROM requested WHERE req=?", (req,)).fetchone()
            if previous:
                return previous["job"]
            if db.execute("SELECT 1 FROM requested WHERE outcome='PENDING'").fetchone():
                raise ValueError("One requested audit at a time")
            now = time.time()
            job = db.execute(
                """INSERT INTO jobs(made,roster_hash,chosen,state,due,kind)
                                VALUES(?,?,?,'QUEUED',?,'requested')""",
                (now, row["evidence"], json.dumps([req]), now),
            ).lastrowid
            db.execute("INSERT INTO requested VALUES(?,?,'PENDING',NULL)", (req, job))
            return job

    def usage_rows(self, cohort=None):
        return [
            dict(
                req_id=r["req"],
                **json.loads(r["usage"]),
                sample=r["outcome"] or "WAITING_WINDOW",
                requested=r["manual"],
                cohort=r["cohort"],
            )
            for r in self.db.execute(
                """
            SELECT c.req,c.usage,c.outcome,c.cohort,m.outcome AS manual
            FROM calls c LEFT JOIN requested m ON c.req=m.req
            WHERE c.receipt='SIGNED' AND (? IS NULL OR c.cohort=?) ORDER BY c.seq""",
                (cohort, cohort),
            )
        ]

    def status(self):
        counts = dict(self.db.execute("SELECT receipt,count(*) FROM calls GROUP BY receipt"))
        outcomes = dict(
            self.db.execute("""SELECT coalesce(outcome,'WAITING_WINDOW'),count(*)
                                          FROM calls WHERE receipt='SIGNED' GROUP BY outcome""")
        )
        tokens = dict(
            self.db.execute("""SELECT coalesce(outcome,'WAITING_WINDOW'),sum(json_extract(usage,'$.total'))
                                        FROM calls WHERE receipt='SIGNED' GROUP BY outcome""")
        )
        jobs = [dict(r) for r in self.db.execute("SELECT * FROM jobs ORDER BY id DESC LIMIT 100")]
        for job in jobs:
            job["chosen"] = json.loads(job["chosen"])
            job["provider"] = [
                dict(r)
                for r in self.db.execute(
                    "SELECT audit_id,state,observed FROM observations WHERE job=? ORDER BY observed",
                    (job["id"],),
                )
            ]
        return {
            "profile_sha256": self.profile,
            "window_requests": self.window,
            "sample_requests": self.draws,
            "receipts": counts,
            "audits": outcomes,
            "tokens": tokens,
            "recent_jobs": jobs,
            "requested": dict(self.db.execute("SELECT outcome,count(*) FROM requested GROUP BY outcome")),
        }

    def lookup(self, req):
        row = self.db.execute(
            """SELECT req,receipt,started,ended,usage,finish,cohort,outcome,report,evidence
                                 FROM calls WHERE req=?""",
            (req,),
        ).fetchone()
        if row:
            manual = self.db.execute(
                "SELECT job,outcome,report FROM requested WHERE req=?", (req,)
            ).fetchone()
            return dict(row) | {
                "usage": json.loads(row["usage"]),
                "report": json.loads(row["report"] or "null"),
                "requested": dict(manual) | {"report": json.loads(manual["report"] or "null")}
                if manual
                else None,
                "outcome": row["outcome"] or "WAITING_WINDOW",
            }

    def next_job(self):
        return self.db.execute(
            """SELECT * FROM jobs WHERE state IN ('QUEUED','POLLING','RETRY')
                                  AND due <= ? ORDER BY due,id LIMIT 1""",
            (time.time(),),
        ).fetchone()

    def update(self, job, **changes):
        with self.db as db:
            db.execute(
                "UPDATE jobs SET " + ",".join(k + "=?" for k in changes) + " WHERE id=?",
                [*changes.values(), job["id"]],
            )

    def finish(self, job, reports):
        if set(reports) != set(json.loads(job["chosen"])):
            raise ValueError("A verdict is needed for every selected receipt")
        with self.db as db:
            for req, report in reports.items():
                sql = (
                    "UPDATE requested SET outcome=?,report=? WHERE req=? AND job=?"
                    if job["kind"] == "requested"
                    else "UPDATE calls SET outcome=?,report=? WHERE req=? AND cohort=?"
                )
                if db.execute(sql, (report["verdict"], json.dumps(report), req, job["id"])).rowcount != 1:
                    raise ValueError("Unknown job member")
            db.execute("UPDATE jobs SET state='FINISHED',ended=? WHERE id=?", (time.time(), job["id"]))

    def retry(self, job, why):
        tries = job["tries"] + 1
        if tries >= 3 or time.time() - job["made"] > 7200:
            results = {req: unresolved(why) for req in json.loads(job["chosen"])}
            self.finish(job, results)
            return
        self.update(job, state="RETRY", error=why, tries=tries, audit_id=None, due=time.time() + 5 * tries)


def fingerprint(record):
    return hashlib.sha256(
        b"".join(
            hashlib.sha256(record.read(k)).digest()
            for k in ("asked.json", "request.body", "stream.sse", "stage1.json")
        )
    ).hexdigest()


def unresolved(why):
    return {"verdict": Verdict.FAULT_OR_UNSETTLED, "reasons": [why]}


def verify_selected(profile, record, digest, folder, tools):
    """Rebind the verifier to the customer's original recording, even after a restart."""
    if fingerprint(record) != digest:
        return unresolved("record_changed")
    result = Audit(profile, record, folder, tools).verify().as_dict()
    if result["verdict"] == Verdict.VERIFIED and result.get("toy_key") is not False:
        return unresolved("not_real_key")
    return {k: result[k] for k in ("verdict", "reasons", "score", "claimed_only", "blocks_by") if k in result}


async def step(ledger, client, tools, poll_seconds=5):
    """One loop drives the job queue. Slow network and proof work stays outside the HTTP loop."""
    import asyncio

    job = ledger.next_job()
    if job is None:
        return False
    selected = json.loads(job["chosen"])
    try:
        if time.time() - job["made"] > 7200:
            raise Unsettled("deadline")
        if not job["audit_id"]:
            audit_id = await asyncio.to_thread(client.audits.challenge, selected)
            ledger.update(job, state="POLLING", audit_id=audit_id, error=None, due=time.time() + poll_seconds)
            return True
        audit_id = job["audit_id"]
        status = await asyncio.to_thread(client._json, "GET", f"/v1/audits/{audit_id}")
        if status.get("audit_id") != audit_id or status.get("state") not in (
            "expired",
            "proving",
            "queued",
            "failed",
            "ready",
        ):
            raise Unsettled("unexpected_audit_status")
        with ledger.db as db:
            db.execute(
                "INSERT OR IGNORE INTO observations VALUES(?,?,?,?)",
                (job["id"], audit_id, status["state"], time.time()),
            )
        if status.get("state") in ("expired", "failed"):
            raise Unsettled(status["state"])
        if status.get("state") != "ready":
            ledger.update(job, due=time.time() + poll_seconds)
            return True
        reports = {}
        for req in selected:
            row = ledger.db.execute("SELECT folder,evidence FROM calls WHERE req=?", (req,)).fetchone()
            record = Record(client.records / row["folder"])
            try:
                folder = await asyncio.to_thread(client.audits.fetch, audit_id, record)
                reports[req] = await asyncio.to_thread(
                    verify_selected, client.profile, record, row["evidence"], folder, tools
                )
            except Unsettled:
                raise
            except Exception as exc:
                reports[req] = unresolved(getattr(exc, "reason", type(exc).__name__))
        ledger.finish(job, reports)
    except Exception as exc:
        ledger.retry(job, getattr(exc, "reason", type(exc).__name__))
    return True
