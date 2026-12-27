"""Reconcile request intervals with the prover clock. Queue membership does not imply active compute."""

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path


def iso(seconds):
    return datetime.fromtimestamp(seconds, UTC).isoformat(timespec="milliseconds")


def intervals(rows, start, length):
    # The prover records start to whole seconds. Allow another second on each boundary for clock skew.
    stop = start + length
    full = []
    partial = []
    for r in rows:
        if r["kind"] != "receipt" or not r["index"]:
            continue
        if r["start"] >= start + 2 and r["at"] <= stop - 1:
            full.append(r["index"])
        elif r["start"] < stop - 1 and r["at"] > start + 2:
            partial.append(r["index"])
    return {
        "start_utc_floor": iso(start),
        "wall_s": length,
        "inside": full,
        "also_overlaps": partial,
    }


def report(trace, fl, hz=None, folder=None):
    rows = [json.loads(line) for line in trace.read_text().splitlines()]
    start = next(r for r in rows if r["kind"] == "challenge")
    requests = [r for r in rows if r["kind"] == "receipt"]
    assert requests[0]["req"] == start["req"]
    assert len({r["req"] for r in requests}) == len(requests)
    v = next((r for r in rows if r["kind"] == "verdict"), None)
    facts = json.loads(fl.read_bytes())
    assert (
        facts["toy"] is False
        and facts["requests"] == 1
        and facts["tokens"] == requests[0]["counts"]["total"]
        and facts["verifier"].startswith("YES")
    )
    f = facts["measure"]
    assert f["exit code"] == 0
    window = intervals(rows, datetime.fromisoformat(f["utc"]).timestamp(), f["wall_s"])
    details = {
        "pin": rows[0]["profile"],
        "request_id": start["req"],
        "issued_utc": iso(start["start"]),
        "counts": requests[0]["counts"],
        "initial_receipt_s": requests[0]["duration"],
        "audit_outcome": v["outcome"] if v else "pending",
        "challenge_to_observed_result_s": round(v["at"] - start["start"], 3)
        if v
        else None,
        "fl2": dict(
            window,
            proof_bytes=facts["proof_bytes"],
            gpu_wh=f["energy_wh"],
            lock_wait_s=facts["seconds"]["waited"],
        ),
        "probes_signed": len(requests) - 1,
        "probes_failed": [r["index"] for r in rows if r["kind"] == "failed"],
        "probes": [
            {
                "index": r["index"],
                "sent": iso(r["start"]),
                "signed_checked": iso(r["at"]),
                "text": r["nonempty"],
                "tokens": r["counts"]["total"],
            }
            for r in requests[1:]
        ],
    }
    if hz:
        h = json.loads(hz.read_bytes())
        assert (
            h["measured"] and h["ok"] and h["statistical_zero_knowledge_log_lines"] >= 1
        )
        assert (
            hashlib.sha256((folder / "hidden.plonk").read_bytes()).hexdigest()
            == h["proof_sha256"]
        )
        assert (folder / "fl2/proof").stat().st_size == facts["proof_bytes"]
        b = json.loads((folder / "bundle.json").read_text())
        assert b["req_id"] == start["req"]
        assert (
            hashlib.sha256((folder / "fl2/proof").read_bytes()).hexdigest()
            == b["files"]["fl2/proof"]
        )
        details["score"] = b["score"]
        total = h["total"]
        details["hidden_zk"] = dict(
            intervals(
                rows,
                datetime.fromisoformat(h["utc"]).timestamp(),
                total["proving_wall_s"],
            ),
            gpu_wh=total["gpu_energy_wh"],
            proof_bytes=h["proof_bytes"],
        )
        details["measured_gpu_wh"] = round(total["gpu_energy_wh"] + f["energy_wh"], 4)
        if v:
            details["other_elapsed_s"] = round(
                v["at"] - start["start"] - f["wall_s"] - total["proving_wall_s"], 3
            )
    return details


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("trace", type=Path)
    p.add_argument("fl", type=Path)
    p.add_argument("--hz", type=Path)
    p.add_argument("--bundle", type=Path)
    a = p.parse_args()
    if bool(a.hz) != bool(a.bundle):
        p.error("Provide both HiddenZK measurement and bundle")
    print(json.dumps(report(a.trace, a.fl, a.hz, a.bundle), indent=2))
