"""Optional bounded queue for single-turn challenges. Transactions run inside Store."""
from contextlib import contextmanager
import json
import time

from .chat import ApiError

SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_windows(
    req_id TEXT PRIMARY KEY, first_audit TEXT NOT NULL, first_at INTEGER NOT NULL,
    deadline INTEGER NOT NULL, expires INTEGER NOT NULL, allowance INTEGER NOT NULL,
    width INTEGER NOT NULL) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS audit_work(
    req_id TEXT NOT NULL, seq INTEGER NOT NULL, round_id TEXT NOT NULL,
    position INTEGER NOT NULL, started REAL NOT NULL, ended REAL, outcome TEXT,
    PRIMARY KEY(req_id,seq), UNIQUE(round_id,position)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS audit_work_round ON audit_work(round_id);
CREATE TABLE IF NOT EXISTS audit_stop(
    singleton INTEGER PRIMARY KEY CHECK(singleton=1), cause TEXT NOT NULL,
    round_id TEXT NOT NULL, stopped REAL NOT NULL);
"""

# Dedicated deployments only. The service clock bounds worker execution.
# The client separately times complete receipt from its own first send.
def check(rules):
    if type(rules.isolated_deadline_s) is not int or rules.isolated_deadline_s < 0:
        raise ValueError("isolated_deadline_s must be a nonnegative integer")
    if not rules.isolated_deadline_s:
        return
    if (rules.round_batches != 1 or rules.dispatch != "fifo" or
            type(rules.batch_requests) is not int or not 1 <= rules.batch_requests <= 16 or
            type(rules.attempts) is not int or not 1 <= rules.attempts <= 2 or
            rules.isolated_deadline_s > min(rules.bundle_s, rules.retention_s) or rules.linger_s != 0):
        raise ValueError("isolated audits require a single bounded batch, zero linger and a retained deadline")


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


@contextmanager
def atomic(db):
    # The store can combine multiple calls into one transaction.
    db.execute("SAVEPOINT isolated_work")
    try:
        yield
    except BaseException:
        db.execute("ROLLBACK TO isolated_work")
        raise
    finally:
        db.execute("RELEASE isolated_work")


def precheck(db, rules, names, now):
    """No grant, including a second idempotency key, starts a fresh attempt window."""
    check(rules)
    if db.execute("SELECT 1 FROM audit_stop").fetchone():
        raise ApiError(503, "Audit worker stopped for safety", "audit_safety_stop")
    expires = now + rules.bundle_s
    for name in names:
        row = db.execute(
            "SELECT w.*,p.state FROM audit_windows w LEFT JOIN proofs p USING(req_id) WHERE w.req_id=?", (name,)
        ).fetchone()
        if not rules.isolated_deadline_s:
            if row:
                raise ApiError(409, "This request has a bounded audit", "audit_policy_changed", "items")
            continue
        if db.execute("SELECT 1 FROM turns WHERE req_id=?", (name,)).fetchone():
            raise ApiError(422, "Only independent single turns are supported", "isolation_requires_single_turn", "items")
        if row:
            if row["state"] not in ("queued", "proving", "ready") or now >= row["deadline"]:
                raise ApiError(409, "Original audit cannot be reopened", "audit_window_closed", "items")
            validate(row, rules)
            expires = min(expires, row["expires"])
        elif db.execute("SELECT 1 FROM items WHERE req_id=?", (name,)).fetchone() or db.execute(
                "SELECT 1 FROM proofs WHERE req_id=?", (name,)).fetchone():
            raise ApiError(409, "Legacy work must finish under its original policy", "audit_policy_changed", "items")
    return expires


def validate(row, rules):
    require((row["allowance"], row["width"], row["deadline"] - row["first_at"]) ==
            (rules.attempts, rules.batch_requests, rules.isolated_deadline_s), "changed isolation policy")


def register(db, rules, names, audit_id, now, expires):
    db.executemany("INSERT OR IGNORE INTO audit_windows VALUES(?,?,?,?,?,?,?)",
                   [(name, audit_id, now, now+rules.isolated_deadline_s, expires,
                     rules.attempts, rules.batch_requests) for name in names])


def purge(db):
    db.execute("DELETE FROM audit_work WHERE req_id NOT IN (SELECT req_id FROM requests)")
    db.execute("DELETE FROM audit_windows WHERE req_id NOT IN (SELECT req_id FROM requests)")


def legacy(db):
    if (db.execute("SELECT 1 FROM audit_windows LIMIT 1").fetchone() or
            db.execute("SELECT 1 FROM audit_stop").fetchone()):
        raise RuntimeError("refusing to recover bounded work as an unbounded queue")


def recover(rules, now=None):
    def command(db):
        if not rules.isolated_deadline_s:
            from . import store
            return store.recover(db)
        clock = time.time() if now is None else now
        with atomic(db):
            require(not db.execute(
                "SELECT 1 FROM proofs p LEFT JOIN audit_windows w USING(req_id) WHERE w.req_id IS NULL LIMIT 1"
            ).fetchone(), "unbound legacy queue")
            rows = db.execute(
                "SELECT w.*,p.attempts,p.round FROM audit_windows w JOIN proofs p USING(req_id) WHERE p.state='proving'"
            ).fetchall()
            for r in rows:
                validate(r, rules)
                finish_one(db, r, None, "interrupted", clock)
            return len(rows)
    return command


def take(rules, round_id, now=None):
    """Prefer untouched work. On retry, split just that failed group in two."""
    from .store import find
    def command(db):
        clock = time.time() if now is None else now
        check(rules)
        require(rules.isolated_deadline_s, "isolation disabled")
        with atomic(db):
            if db.execute("SELECT 1 FROM audit_stop").fetchone():
                return [], None
            require(not db.execute("SELECT 1 FROM proofs WHERE state='proving' LIMIT 1").fetchone(),
                    "worker already has a lease")
            require(not db.execute("SELECT 1 FROM audit_work WHERE round_id=?", (round_id,)).fetchone(),
                    "reused round identity")
            db.execute("UPDATE proofs SET state='failed', error='deadline_elapsed' WHERE state='queued' AND "
                       "req_id IN (SELECT req_id FROM audit_windows WHERE deadline<=?)", (clock,))
            db.execute("UPDATE proofs SET state='failed',error='attempts_exhausted' WHERE state='queued' AND "
                       "attempts >= (SELECT allowance FROM audit_windows w WHERE w.req_id=proofs.req_id)")
            # One challenge at a time. Never mix owners or interrupted leases.
            query = ("SELECT w.*,p.attempts,p.round FROM proofs p JOIN audit_windows w USING(req_id) "
                     "JOIN items i ON i.audit_id=w.first_audit AND i.req_id=w.req_id WHERE p.state='queued' ")
            order = "ORDER BY p.attempts,w.first_at,w.first_audit,i.place "
            first = db.execute(query + order + "LIMIT 1").fetchone()
            if not first:
                return [], None
            validate(first, rules)
            same = "AND w.first_audit=? AND p.attempts=? AND p.round IS ? "
            rows = db.execute(query + same + order + "LIMIT ?",
                              (first["first_audit"], first["attempts"], first["round"], first["width"])).fetchall()
            if first["attempts"]:
                n = db.execute("SELECT count(*) FROM audit_work WHERE round_id=?", (first["round"],)).fetchone()[0]
                require(1 <= n <= first["width"], "missing prior lease")
                rows = rows[:(n+1)//2]
            served = []
            for i, row in enumerate(rows):
                name = row["req_id"]
                validate(row, rules)
                item = find(db, name)
                require(item and item.chat is None, "no independent request")
                require(row["attempts"] < row["allowance"], "attempt budget exhausted")
                db.execute("INSERT INTO audit_work VALUES(?,?,?,?,?,NULL,NULL)",
                           (name, row["attempts"]+1, round_id, i, clock))
                db.execute("UPDATE proofs SET state='proving',round=?,attempts=attempts+1,error=NULL,place=NULL "
                           "WHERE req_id=? AND state='queued'", (round_id, name))
                served.append(item)
            return served, min(x["deadline"] for x in rows)
    return command


def finish_one(db, row, place, error, clock):
    name = row["req_id"]
    if place is not None:
        state = "ready"
    else:
        terminal = error in ("resource_hold", "monitor_failed", "site_halted", "deadline_elapsed", "safety_stop")
        state = "queued" if not terminal and row["attempts"] < row["allowance"] and clock < row["deadline"] else "failed"
    changed = db.execute("UPDATE audit_work SET ended=?,outcome=? WHERE req_id=? AND round_id=? AND seq=? AND ended IS NULL",
                         (clock, error or "ready", name, row["round"], row["attempts"])).rowcount
    require(changed == 1, "lost or settled lease")
    db.execute("UPDATE proofs SET state=?, place=?, error=? WHERE req_id=? AND round=? AND state='proving'",
               (state, json.dumps(place) if state == "ready" else None, error, name, row["round"]))


def settle(round_id, places, errors, now=None):
    """A stale worker cannot publish old evidence into another worker's lease."""
    def command(db):
        clock = time.time() if now is None else now
        with atomic(db):
            rows = db.execute("SELECT w.*,p.attempts,p.round FROM proofs p JOIN audit_windows w USING(req_id) "
                              "WHERE p.state='proving' AND p.round=?", (round_id,)).fetchall()
            expected = {r["req_id"] for r in rows}
            require(expected and not places.keys() & errors.keys() and expected == places.keys() | errors.keys(),
                    "stale or incomplete round")
            require(all(isinstance(v, dict) for v in places.values()) and
                    all(isinstance(v, str) and v for v in errors.values()), "malformed decisions")
            for r in rows:
                name = r["req_id"]
                finish_one(db, r, places.get(name), errors.get(name), clock)
            stops = {"resource_hold", "monitor_failed", "site_halted", "safety_stop"} & set(errors.values())
            if stops:
                db.execute("INSERT OR IGNORE INTO audit_stop VALUES(1,?,?,?)", (min(stops), round_id, clock))
                db.execute("UPDATE proofs SET state='failed',error='safety_stop' WHERE state='queued'")
    return command
