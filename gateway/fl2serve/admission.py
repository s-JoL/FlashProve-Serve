"""Provider-only proof backlog limits. Store calls hold BEGIN IMMEDIATE across check and admission."""

import json
import time

from .chat import ApiError
from .wire import sha256_hex

SCHEMA = """
CREATE TABLE IF NOT EXISTS dispute_grants(
    client TEXT, asked TEXT, expires INTEGER NOT NULL, PRIMARY KEY(client, asked)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS dispute_work(req_id TEXT PRIMARY KEY) WITHOUT ROWID;
CREATE TRIGGER IF NOT EXISTS free_dispute_after_settle AFTER UPDATE OF state ON proofs
WHEN NEW.state IN ('failed','ready') BEGIN
    DELETE FROM dispute_work WHERE req_id = NEW.req_id;
END;
CREATE TRIGGER IF NOT EXISTS free_dispute_after_purge AFTER DELETE ON proofs BEGIN
    DELETE FROM dispute_work WHERE req_id = OLD.req_id;
END;
CREATE TABLE IF NOT EXISTS capacity_refusals(
    client TEXT, asked TEXT, first INTEGER NOT NULL, attempts INTEGER NOT NULL,
    members INTEGER NOT NULL, admitted INTEGER, PRIMARY KEY(client, asked)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS capacity_age ON capacity_refusals(first);
"""


def selection(wanted):
    return sha256_hex(json.dumps(sorted(wanted)).encode())


def grant(client, wanted, rules, now=None):
    """One exact, authenticated selection for up to five minutes. No work or credit is issued."""
    if not rules.dispute_tokens or not isinstance(wanted, list) or not 1 <= len(wanted) <= 256:
        raise ValueError("invalid dispute selection or reserve disabled")
    if not all(isinstance(x, str) and x for x in wanted) or len(set(wanted)) != len(wanted):
        raise ValueError("invalid dispute request IDs")
    asked = selection(wanted)

    def run(db):
        clock = int(time.time() if now is None else now)
        expires = clock + 300
        for req in wanted:
            row = db.execute(
                "SELECT created FROM requests WHERE req_id=? AND client=? AND length(reply)>0", (req, client)
            ).fetchone()
            if not row or row[0] + rules.retention_s <= clock:
                raise ValueError("selection unavailable for this account")
            expires = min(expires, row[0] + rules.retention_s)
        db.execute("INSERT OR REPLACE INTO dispute_grants VALUES(?,?,?)", (client, asked, expires))
        return expires

    return run


def occupied(db, rules):
    # Missing request data must never make work disappear from the denominator.
    total, reserved, missing = db.execute(
        "SELECT COALESCE(SUM(MAX(r.tokens, ?)),0),"
        " COALESCE(SUM(CASE WHEN d.req_id IS NOT NULL THEN MAX(r.tokens, ?) ELSE 0 END),0),"
        " COUNT(*) - COUNT(r.req_id) FROM proofs p LEFT JOIN requests r USING(req_id)"
        " LEFT JOIN dispute_work d USING(req_id) WHERE p.state IN ('queued','proving')",
        (rules.queue_floor_tokens, rules.queue_floor_tokens),
    ).fetchone()
    if missing:
        raise ApiError(503, "cannot account for pending work", "audit_queue_unavailable")
    return total, reserved


def check(db, rules, client, asked, wanted, fresh, clock):
    """Return whether fresh work uses the reserve. Refusal is the only write on an unsuccessful check."""
    if not fresh:
        return False
    total, reserved = occupied(db, rules)
    added = sum(max(tokens, rules.queue_floor_tokens) for tokens in fresh.values())
    if total + added <= rules.queue_tokens:
        # Charge approved work to its own lane even if it arrives before normal traffic.
        if (
            rules.dispute_tokens
            and db.execute(
                "SELECT 1 FROM dispute_grants WHERE client=? AND asked=? AND expires>?", (client, asked, clock)
            ).fetchone()
        ):
            return True
        if total - reserved + added <= rules.queue_tokens - rules.dispute_tokens:
            return False
    db.execute(
        "INSERT INTO capacity_refusals VALUES(?,?,?,1,?,NULL) ON CONFLICT(client,asked)"
        " DO UPDATE SET attempts=attempts+1, admitted=NULL",
        (client, asked, clock, len(wanted)),
    )
    raise ApiError(429, "proof queue capacity exceeded", "audit_queue_full", "items")


def commit(db, reserved, client, asked, fresh, clock):
    if reserved:
        db.executemany("INSERT INTO dispute_work VALUES(?)", [(req,) for req in fresh])
    db.execute("DELETE FROM dispute_grants WHERE client=? AND asked=?", (client, asked))
    db.execute("UPDATE capacity_refusals SET admitted=? WHERE client=? AND asked=?", (clock, client, asked))


def metrics(rules):
    def run(db):
        total, reserved = occupied(db, rules)
        sets, attempts, members, open_sets = db.execute(
            "SELECT COUNT(*),COALESCE(SUM(attempts),0),COALESCE(SUM(members),0),COUNT(*)-COUNT(admitted)"
            " FROM capacity_refusals"
        ).fetchone()
        return {
            "limit": rules.queue_tokens,
            "reserve": rules.dispute_tokens,
            "occupied": total,
            "dispute_work": reserved,
            "refused_sets": sets,
            "refusal_attempts": attempts,
            "refused_set_members": members,
            "unadmitted_sets": open_sets,
        }

    return run
