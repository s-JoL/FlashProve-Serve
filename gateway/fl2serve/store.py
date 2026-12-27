"""What audits need, in one SQLite file that only the provider can read. All workers and the audit pool share it."""

import asyncio
import json
import os
import queue
import sqlite3
import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path

from . import admission, bounded
from .chat import ApiError
from .wire import pack, unpack

SCHEMA = """
CREATE TABLE IF NOT EXISTS requests(
    req_id TEXT PRIMARY KEY, client TEXT NOT NULL, created INTEGER NOT NULL, tokens INTEGER NOT NULL, receipt BLOB NOT NULL,
    prompt BLOB NOT NULL, reply BLOB NOT NULL, sys_salt BLOB, think_salt BLOB NOT NULL) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS served ON requests(client, created, tokens);
CREATE INDEX IF NOT EXISTS aged ON requests(created);
CREATE TABLE IF NOT EXISTS spent(hand TEXT PRIMARY KEY, expires INTEGER NOT NULL) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS audits(
    audit_id TEXT PRIMARY KEY, client TEXT NOT NULL, key TEXT NOT NULL, asked TEXT NOT NULL, created INTEGER NOT NULL,
    expires INTEGER NOT NULL, tokens INTEGER NOT NULL, UNIQUE(client, key)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS items(audit_id TEXT, place INTEGER, req_id TEXT, PRIMARY KEY(audit_id, place)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS named ON items(req_id);
CREATE TABLE IF NOT EXISTS proofs(
    req_id TEXT PRIMARY KEY, state TEXT NOT NULL, queued REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
    round TEXT, place TEXT, error TEXT) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS waiting ON proofs(state, queued);
CREATE TABLE IF NOT EXISTS turns(
    req_id TEXT PRIMARY KEY, client TEXT NOT NULL, chat TEXT NOT NULL, turn INTEGER NOT NULL) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS chats ON turns(client, chat, turn);
""" + admission.SCHEMA + bounded.SCHEMA


@dataclass(frozen=True)
class Served:
    """A request as it was served: the whole tape, its salts and its signed receipt."""

    req_id: str
    client: str
    receipt: bytes
    prompt: list
    reply: list
    sys_salt: bytes | None
    think_salt: bytes
    chat: str | None = None
    turn: int = 0

    @property
    def signed(self):
        return json.loads(self.receipt)

    @classmethod
    def of(cls, row):
        own = row["req_id"], row["client"], row["receipt"], unpack(row["prompt"]), unpack(row["reply"]), row["sys_salt"], row["think_salt"]
        return cls(*own, row["chat"], row["turn"] or 0)


class Store:
    """One thread owns the connection. Calls that wait together share a transaction, so a burst of receipts costs one commit."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self.folder / "private.db"
        os.close(os.open(path, os.O_RDWR | os.O_CREAT, 0o600))  # SQLite gives its -wal and -shm files the same mode.
        self.calls, ready = queue.SimpleQueue(), Future()
        self.thread = threading.Thread(target=self.serve, args=(path, ready), daemon=True)
        self.thread.start()
        ready.result()

    def serve(self, path, ready):
        try:
            db = sqlite3.connect(path, timeout=30, isolation_level=None)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
            db.executescript(SCHEMA)
        except BaseException as why:
            return ready.set_exception(why)
        ready.set_result(None)
        while True:
            calls = [self.calls.get()]
            while len(calls) < 256 and not self.calls.empty():
                calls.append(self.calls.get())
            going, told = [x for x in calls if x is not None], []
            try:
                db.execute("BEGIN IMMEDIATE")
                for call, future in going:
                    try:
                        told.append((future.set_result, call(db)))
                    except Exception as why:  # Calls check before they write, and one failed statement undoes itself.
                        told.append((future.set_exception, why))
                db.execute("COMMIT")
            except sqlite3.Error as why:
                db.in_transaction and db.execute("ROLLBACK")
                told = [(future.set_exception, why) for _, future in going]
            for tell, what in told:
                tell(what)
            if len(going) < len(calls):
                return db.close()

    def call(self, function):
        """Queue a transaction. A disconnected waiter cannot retract a submitted write."""
        future = Future()
        # wrap_future propagates asyncio cancellation to its source. Submission is
        # irrevocable here. Mark it before handing it to either the queue or the
        # caller so cancellation cannot kill the writer during commit notification.
        future.set_running_or_notify_cancel()
        self.calls.put((function, future))
        return future

    def ask(self, function):
        return asyncio.wrap_future(self.call(function))

    def close(self):
        self.calls.put(None)
        self.thread.join()


def claim_hand(hand, expires):
    """Whether this is the hand's first use."""
    return lambda db: db.execute("INSERT OR IGNORE INTO spent VALUES(?, ?)", (hand, expires)).rowcount == 1


def keep(served):
    row = (
        served.req_id, served.client, served.signed["created"], len(served.prompt) + len(served.reply), served.receipt,
        pack(served.prompt), pack(served.reply), served.sys_salt, served.think_salt,
    )  # fmt: skip

    def run(db):
        db.execute("INSERT INTO requests VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)", row)
        if served.chat is not None:
            db.execute("INSERT INTO turns VALUES(?, ?, ?, ?)", (served.req_id, served.client, served.chat, served.turn))

    return run


def find(db, req_id):
    row = db.execute("SELECT r.*, t.chat, t.turn FROM requests r LEFT JOIN turns t USING(req_id) WHERE r.req_id = ?", (req_id,)).fetchone()
    return row and Served.of(row)


def receipt(req_id, client):
    def run(db):
        row = db.execute("SELECT receipt FROM requests WHERE req_id = ? AND client = ?", (req_id, client)).fetchone()
        return row and row[0]

    return run


def challenge(client, key, wanted, rules, now=None):
    """Opens an audit, or finds the one that this key opened before. Gives its id and whether it is new."""
    asked = admission.selection(wanted)

    def run(db):
        clock = int(time.time() if now is None else now)
        old = db.execute("SELECT audit_id, asked FROM audits WHERE client = ? AND key = ?", (client, key)).fetchone()
        if old and old["asked"] != asked:
            raise ApiError(409, "this idempotency key opened an audit of other requests", "idempotency_conflict", "idempotency_key")
        if old:
            return old["audit_id"], False
        tokens, fresh = 0, {}
        if missing := unnamed_turns(db, client, wanted):
            raise ApiError(422, "a chat is audited whole, and some of its turns are not named", "chat_incomplete", "items", missing=missing)
        for req_id in wanted:
            row = db.execute("SELECT tokens, reply FROM requests WHERE req_id = ? AND client = ?", (req_id, client)).fetchone()
            if row is None:
                raise ApiError(404, f"no request {req_id} of this client is kept", "request_not_found", "items")
            if not row["reply"]:
                raise ApiError(422, f"request {req_id} has no reply token, so there is nothing to prove", "nothing_to_prove", "items")
            if rules.queue_tokens:
                proof = db.execute("SELECT state FROM proofs WHERE req_id = ?", (req_id,)).fetchone()
                if not proof or proof[0] == "failed":
                    fresh[req_id] = row["tokens"]
            charged = db.execute(
                "SELECT 1 FROM items JOIN audits USING(audit_id) WHERE req_id = ? AND client = ? AND expires > ?", (req_id, client, clock)
            )
            tokens += 0 if charged.fetchone() else row["tokens"]
        expires = bounded.precheck(db, rules, wanted, clock)
        used, budget = budget_of(db, client, rules, clock)
        if used + tokens > budget:
            raise ApiError(
                429, f"the audit takes {tokens} tokens, and {max(budget - used, 0)} of the window's {budget} are left", "audit_budget_exceeded",
                "items", budget={"tokens": budget, "used": used, "asked": tokens, "rate": rules.rate, "window_s": rules.window_s},
            )  # fmt: skip
        reserved = rules.queue_tokens and admission.check(db, rules, client, asked, wanted, fresh, clock)
        db.execute("SAVEPOINT open_audit")
        try:
            audit_id = "aud_" + os.urandom(16).hex()
            db.execute("INSERT INTO audits VALUES(?, ?, ?, ?, ?, ?, ?)", (audit_id, client, key, asked, clock, expires, tokens))
            if rules.isolated_deadline_s:
                bounded.register(db, rules, wanted, audit_id, clock, expires)
            db.executemany("INSERT INTO items VALUES(?, ?, ?)", [(audit_id, i, req_id) for i, req_id in enumerate(wanted)])
            db.executemany(
                "INSERT INTO proofs(req_id, state, queued) VALUES(?, 'queued', ?) ON CONFLICT(req_id) DO UPDATE"
                " SET state = 'queued', queued = excluded.queued, attempts = 0, error = NULL WHERE state = 'failed'",
                [(req_id, time.time()) for req_id in wanted],
            )
            if rules.queue_tokens:
                admission.commit(db, reserved, client, asked, fresh, clock)
        except Exception:
            db.execute("ROLLBACK TO open_audit")
            raise
        finally:
            db.execute("RELEASE open_audit")
        return audit_id, True

    return run


def unnamed_turns(db, client, wanted):
    """The other turns of the chats that these requests belong to, as far as they are kept and have a reply to prove."""
    chats = {row[0] for x in wanted for row in db.execute("SELECT chat FROM turns WHERE req_id = ? AND client = ?", (x, client))}
    kept = "SELECT req_id FROM turns JOIN requests USING(req_id) WHERE turns.client = ? AND chat = ? AND LENGTH(reply) > 0 ORDER BY turn, req_id"
    return [row[0] for chat in sorted(chats) for row in db.execute(kept, (client, chat)) if row[0] not in wanted]


def budget_of(db, client, rules, clock):
    """Tokens of the audits in the window, and how many it allows: a share of those served in it, and the constant."""
    since = clock - rules.window_s
    served = db.execute("SELECT COALESCE(SUM(tokens), 0) FROM requests WHERE client = ? AND created > ?", (client, since)).fetchone()[0]
    used = db.execute("SELECT COALESCE(SUM(tokens), 0) FROM audits WHERE client = ? AND created > ?", (client, since)).fetchone()[0]
    return used, rules.burst_tokens + int(rules.rate * served)


def audit(audit_id, client, now=None):
    """An audit's public state, or nothing."""

    def run(db):
        row = db.execute("SELECT * FROM audits WHERE audit_id = ? AND client = ?", (audit_id, client)).fetchone()
        if row is None:
            return None
        found = db.execute(
            "SELECT i.req_id, p.state, p.error FROM items i LEFT JOIN proofs p USING(req_id) WHERE audit_id = ? ORDER BY i.place", (audit_id,)
        ).fetchall()
        late = row["expires"] <= (time.time() if now is None else now)
        items = [{"req_id": x["req_id"], "state": "expired" if late else x["state"] or "expired", "error": x["error"]} for x in found]
        states = {x["state"] for x in items}
        order = "expired", "proving", "queued", "failed", "ready"  # An audit is ready only when all of it is.
        state = next(x for x in order if x in states)
        return {"audit_id": audit_id, "state": state, "items": items, "tokens": row["tokens"], "created": row["created"], "expires": row["expires"]}

    return run


def place(req_id):
    """Where the proof of a request lies, once it is ready."""

    def run(db):
        row = db.execute("SELECT round, place FROM proofs WHERE req_id = ? AND state = 'ready'", (req_id,)).fetchone()
        return row and (row["round"], json.loads(row["place"]))

    return run


def load(req_id):
    return lambda db: find(db, req_id)


def _rotate(db, round_id, most):
    """Lease one whole queued group per account visit. The caller holds BEGIN IMMEDIATE.

    Index the backlog lazily, including any new rows written by a FIFO-only version.
    This avoids scanning all requests for a minority account on every turn.
    """
    db.execute("SAVEPOINT dispatch")
    try:
        if not any(row[1] == "owner" for row in db.execute("PRAGMA table_info(proofs)")):
            db.execute("ALTER TABLE proofs ADD COLUMN owner TEXT")
            db.execute("CREATE INDEX lanes ON proofs(owner, queued, req_id) WHERE state = 'queued'")
            db.execute("CREATE TABLE rotation(singleton INTEGER PRIMARY KEY CHECK(singleton = 1), client TEXT NOT NULL)")
        db.execute(
            "UPDATE proofs INDEXED BY lanes SET owner = (SELECT client FROM requests WHERE requests.req_id = proofs.req_id)"
            " WHERE state = 'queued' AND owner IS NULL"
        )
        head = "SELECT owner, req_id FROM proofs INDEXED BY lanes WHERE state = 'queued'"
        order = " ORDER BY owner, queued, req_id LIMIT 1"
        previous = db.execute("SELECT client FROM rotation").fetchone()
        last = previous[0] if previous else None
        chosen = []
        while len(chosen) < most:
            row = None if last is None else db.execute(head + " AND owner > ?" + order, (last,)).fetchone()
            if row is None:
                row = db.execute(head + order).fetchone()
            if row is None:
                break
            client, name = row
            if client is None:
                raise ValueError("queued request missing")
            turn = db.execute("SELECT client, chat FROM turns WHERE req_id = ?", (name,)).fetchone()
            group = [name]
            if turn:
                if turn[0] != client:
                    raise ValueError("chat account mismatch")
                group = [x[0] for x in db.execute(
                    "SELECT req_id FROM turns JOIN proofs USING(req_id)"
                    " WHERE client = ? AND chat = ? AND state = 'queued' ORDER BY turn, req_id", tuple(turn)
                )]
            # Defer the entire group to the next round. A lone oversized chat may take
            # a round to itself, as in FIFO. The prover still enforces its actual limits.
            if chosen and len(chosen) + len(group) > most:
                break
            members = [find(db, x) for x in group]
            if not members or any(x is None or x.client != client for x in members):
                raise ValueError("queued account mismatch")
            db.executemany(
                "UPDATE proofs SET state = 'proving', round = ?, attempts = attempts + 1 WHERE req_id = ?",
                [(round_id, x) for x in group],
            )
            chosen.extend(members)
            last = client
        if chosen:
            db.execute("INSERT OR REPLACE INTO rotation VALUES(1, ?)", (last,))
    except Exception:
        db.execute("ROLLBACK TO dispatch")
        raise
    finally:
        db.execute("RELEASE dispatch")
    return chosen


def take(round_id, most, linger, now=None, *, dispatch="fifo"):
    """Moves the oldest waiting requests into a round, once it is full or the first has waited long enough. A chat's other turns come along."""

    def run(db):
        clock = time.time() if now is None else now
        bounded.legacy(db)
        rows = db.execute("SELECT req_id, queued FROM proofs WHERE state = 'queued' ORDER BY queued, req_id LIMIT ?", (most,)).fetchall()
        if not rows or len(rows) < most and rows[0]["queued"] + linger > clock:
            return []
        if dispatch == "round_robin":
            return _rotate(db, round_id, most)
        if dispatch != "fifo":
            raise ValueError("unknown dispatch policy")
        names = dict.fromkeys(x["req_id"] for x in rows)
        chats = {tuple(row) for name in names for row in db.execute("SELECT client, chat FROM turns WHERE req_id = ?", (name,))}
        for chat in sorted(chats):
            others = "SELECT req_id FROM turns JOIN proofs USING(req_id) WHERE client = ? AND chat = ? AND state = 'queued' ORDER BY turn, req_id"
            names |= dict.fromkeys(row[0] for row in db.execute(others, chat))
        db.executemany("UPDATE proofs SET state = 'proving', round = ?, attempts = attempts + 1 WHERE req_id = ?", [(round_id, x) for x in names])
        return [find(db, name) for name in names]

    return run


def settle(places, errors, attempts):
    """places: req_id to where its proof lies. errors: req_id to a fixed code; such a request waits again while it has attempts left."""

    def run(db):
        bounded.legacy(db)
        db.executemany("UPDATE proofs SET state = 'ready', place = ?, error = NULL WHERE req_id = ?", [(json.dumps(x), name) for name, x in places.items()])
        for name, code in errors.items():
            db.execute(
                "UPDATE proofs SET state = CASE WHEN attempts < ? THEN 'queued' ELSE 'failed' END, error = ? WHERE req_id = ?", (attempts, code, name)
            )

    return run


def recover(db):
    """After a crash: rounds that nobody works on any more wait again."""
    bounded.legacy(db)
    return db.execute("UPDATE proofs SET state = 'queued' WHERE state = 'proving'").rowcount


def purge(rules, now=None):
    """Forgets what is past its time. Gives the rounds and the audits whose files are still needed."""

    def run(db):
        clock = int(time.time() if now is None else now)
        live = "SELECT req_id FROM items JOIN audits USING(audit_id) WHERE expires > ?"
        db.execute("DELETE FROM spent WHERE expires < ?", (clock,))
        db.execute(f"DELETE FROM proofs WHERE state != 'proving' AND req_id NOT IN ({live})", (clock,))
        db.execute(
            f"DELETE FROM requests WHERE created < ? AND req_id NOT IN ({live})"
            " AND req_id NOT IN (SELECT req_id FROM proofs WHERE state='proving')", (clock - rules.retention_s, clock)
        )
        db.execute("DELETE FROM dispute_grants WHERE expires <= ?", (clock,))
        db.execute("DELETE FROM capacity_refusals WHERE first < ?", (clock - rules.retention_s,))
        db.execute("DELETE FROM turns WHERE req_id NOT IN (SELECT req_id FROM requests)")
        bounded.purge(db)
        if db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'rotation'").fetchone():
            db.execute("DELETE FROM rotation WHERE NOT EXISTS (SELECT 1 FROM requests WHERE client = rotation.client)")
        gone = clock - max(rules.window_s, rules.retention_s) - rules.bundle_s  # An audit's own row outlives it, to say that it expired.
        db.execute("DELETE FROM items WHERE audit_id IN (SELECT audit_id FROM audits WHERE created < ?)", (gone,))
        db.execute("DELETE FROM audits WHERE created < ?", (gone,))
        rounds = {row[0] for row in db.execute("SELECT DISTINCT round FROM proofs WHERE round IS NOT NULL")}
        return rounds, {row[0] for row in db.execute("SELECT audit_id FROM audits WHERE expires > ?", (clock,))}

    return run


def counts(db):
    return dict(db.execute("SELECT state, COUNT(*) FROM proofs GROUP BY state").fetchall())
