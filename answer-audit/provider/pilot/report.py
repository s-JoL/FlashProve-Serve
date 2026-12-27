"""Summarize a completed canary without publishing prompts, output text, paths or private keys."""

import argparse
from collections import Counter
from datetime import UTC, datetime
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
import sqlite3


def utc(value):
    return datetime.fromtimestamp(value, UTC).isoformat(timespec="milliseconds") if value else None


def quantiles(xs):
    values = sorted(x for x in xs if x is not None)
    return {
        "n": len(values),
        **{f"p{p}": values[ceil(len(values) * p / 100) - 1] if values else None for p in (50, 95, 99)},
    }


def rows(path):
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def report(state, run):
    db = sqlite3.connect((state / "ledger.db").resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    digest = sha256((run / "plan.json").read_bytes()).hexdigest()
    plan = json.loads((run / "plan.json").read_text())
    policy = db.execute("SELECT * FROM policy").fetchone()
    if (
        digest != (run / "plan.sha256").read_text().strip()
        or policy["pin"] != plan["pin"]
        or policy["size"] != plan["window"]
        or policy["draws"] != plan["draws"]
    ):
        raise ValueError("Wrong run or policy")
    calls = {r["req"]: dict(r) for r in db.execute("SELECT * FROM calls WHERE receipt='SIGNED'")}
    window = rows(run / "window.jsonl")
    attempts = window + rows(run / "overlap.jsonl")
    main = [r for r in window if r["kind"] in ("workload", "replacement")]
    good = [r for r in main if not r.get("error")]
    selected = []
    proofs = {}
    jobs = []
    for j in db.execute("SELECT * FROM jobs ORDER BY id"):
        chosen = json.loads(j["chosen"])
        if j["kind"] == "random":
            members = db.execute(
                "SELECT seq,req,evidence FROM calls WHERE cohort=? ORDER BY ended,seq", (j["id"],)
            ).fetchall()
            roster = json.dumps([tuple(m) for m in members], separators=(",", ":")).encode()
            if (
                sha256(roster).hexdigest() != j["roster_hash"]
                or len(members) != policy["size"]
                or len(set(chosen)) != policy["draws"]
                or not set(chosen) <= {r["req"] for r in members}
            ):
                raise ValueError("Invalid stored draw")
            selected += chosen
        job = {
            "kind": j["kind"],
            "chosen": chosen,
            "roster_sha256": j["roster_hash"],
            "state": j["state"],
            "retries": j["tries"],
            "opened_utc": utc(j["made"]),
            "ended_utc": utc(j["ended"]),
            "elapsed_s": round(j["ended"] - j["made"], 3) if j["ended"] else None,
            "observations": [
                [r["state"], utc(r["observed"])]
                for r in db.execute("SELECT * FROM observations WHERE job=? ORDER BY observed", (j["id"],))
            ],
        }
        jobs.append(job)
        for req in chosen:
            item = calls[req]
            row = (
                item
                if j["kind"] == "random"
                else db.execute("SELECT * FROM requested WHERE req=?", (req,)).fetchone()
            )
            proof = {
                "kind": j["kind"],
                "verdict": row["outcome"],
                "checks": json.loads(row["report"] or "null"),
            }
            if j["audit_id"]:
                folder = state / "records" / item["folder"] / "audit" / j["audit_id"]
                if folder.resolve().parent != (state / "records" / item["folder"] / "audit").resolve():
                    raise ValueError("Unexpected path")
                for name, path in [("fl2", "fl2/proof"), ("hidden", "hidden.plonk")]:
                    f = folder / path
                    if f.is_file():
                        proof[name] = {
                            "bytes": f.stat().st_size,
                            "sha256": sha256(f.read_bytes()).hexdigest(),
                        }
                proof["unpacked_bytes"] = sum(f.stat().st_size for f in folder.rglob("*") if f.is_file())
            proofs[req] = proof
    detail = []
    for r in attempts:
        req = r.get("id", "").removeprefix("chatcmpl-")
        record = calls.get(req)
        public = {k: r[k] for k in ("kind", "index", "error", "seconds", "first_s", "finish") if k in r}
        public.update(
            started_utc=utc(r["started"]),
            ended_utc=utc(r["ended"]),
            req_id=req,
            visible_characters=len(r["answer"].strip()),
            proof=proofs.get(req),
        )
        if record:
            usage = json.loads(record["usage"])
            if not r.get("error") and r["total"] != usage["total"]:
                raise ValueError("SDK and receipt disagree")
            public.update(
                usage=usage, receipt=record["receipt"], sample=record["outcome"] or "WAITING_WINDOW"
            )
        detail.append(public)
    token_totals = Counter()
    sampled_tokens = 0
    for req, r in calls.items():
        if r["cohort"] is not None:
            token_totals.update(json.loads(r["usage"]))
            if req in selected:
                sampled_tokens += json.loads(r["usage"])["total"]
    duration = max(r["ended"] for r in main) - min(r["started"] for r in main)
    summary = {
        "attempts": len(main),
        "sdk_completed": len(good),
        "received": dict(db.execute("SELECT receipt,count(*) FROM calls GROUP BY receipt")),
        "signed_in_windows": sum(x["cohort"] is not None for x in calls.values()),
        "window_tokens": dict(token_totals),
        "selected_tokens": sampled_tokens,
        "sample_token_share": round(sampled_tokens / token_totals["total"], 6)
        if token_totals["total"]
        else None,
        "selected": len(selected),
        "sample_results": dict(Counter(proofs[q]["verdict"] for q in selected)),
        "visible_answers": sum(bool(r["answer"].strip()) for r in good),
        "finished_by": dict(Counter(r["finish"] for r in good)),
        "duration_s": round(duration, 3),
        "sdk_completions_per_s": round(len(good) / duration, 4),
        "complete_s": quantiles(r["seconds"] for r in good),
        "first_nonblank_text_s": quantiles(r["first_s"] for r in good),
        "distinct_sample_proofs": {
            k: len({proofs[q][k]["sha256"] for q in selected if k in proofs[q]}) for k in ("fl2", "hidden")
        },
        "sample_bundle_bytes_unpacked": sum(proofs[q].get("unpacked_bytes", 0) for q in selected),
    }
    return {
        "plan_sha256": digest,
        "profile_sha256": policy["pin"],
        "model": plan["model"],
        "openai_sdk": main[0]["openai"],
        "wave_size": plan["parallel"],
        "window_size": policy["size"],
        "draws": policy["draws"],
        "summary": summary,
        "jobs": jobs,
        "requests": detail,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("state", type=Path)
    p.add_argument("run", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    result = report(args.state, args.run)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result["summary"], indent=2))
