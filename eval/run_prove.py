"""Challenge collected request IDs in clean batches, download proof bundles, and verify every bundle locally."""

import argparse
import json
import time
from pathlib import Path

from fl2serve_client import Client, Profile, Verdict, records
from fl2serve_client.audit import Audit, Tools
from fl2serve_client.tools import FL2Verifier, HiddenZKVerifier


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm-dir", required=True)
    ap.add_argument("--url", required=True)
    ap.add_argument("--profile-dir", required=True)
    ap.add_argument("--token-file", required=True)
    ap.add_argument("--verifier", required=True)
    ap.add_argument("--fl2hz", required=True)
    ap.add_argument("--batch-size", type=int, default=10)
    ap.add_argument("--tasks", default="", help="Optional comma-separated task IDs subset to audit")
    ap.add_argument("--reuse-audit", default="", help="Reuse an already-completed audit_id for batch 0")
    args = ap.parse_args()

    arm_dir = Path(args.arm_dir)
    summary = json.loads((arm_dir / "summary.json").read_text())
    profile = Profile.load(Path(args.profile_dir))
    token = Path(args.token_file).read_text().strip()
    tools = Tools(FL2Verifier([args.verifier]), HiddenZKVerifier([args.fl2hz]))

    wanted = set(args.tasks.split(",")) if args.tasks else None
    rows = [r for r in summary["rows"] if wanted is None or r["task_id"] in wanted]

    recs = []
    for r in rows:
        item_dir = arm_dir / "items" / r["task_id"]
        rec, = records(item_dir / "records")
        assert rec.req_id == r["req_id"]
        recs.append((r, item_dir, rec))

    audit_results = []
    batches = [recs[i : i + args.batch_size] for i in range(0, len(recs), args.batch_size)]

    with Client(args.url, profile, arm_dir / "records", api_key=token, timeout=1800) as client:
        for b_idx, batch in enumerate(batches):
            if all((item_dir / "audit.json").exists() for _, item_dir, _ in batch):
                for _, item_dir, _ in batch:
                    audit_results.append(json.loads((item_dir / "audit.json").read_text()))
                print(f"[prove] batch {b_idx+1}/{len(batches)} already verified, skipping", flush=True)
                continue
            ids = [rec.req_id for _, _, rec in batch]
            aid_file = arm_dir / f"batch_{b_idx}_audit_id.txt"
            t0 = time.perf_counter()
            if args.reuse_audit and b_idx == 0:
                aid = args.reuse_audit
                print(f"[prove] reusing audit_id={aid}", flush=True)
            elif aid_file.exists():
                aid = aid_file.read_text().strip()
                print(f"[prove] batch {b_idx+1}/{len(batches)} reusing saved audit_id={aid}", flush=True)
            else:
                aid = client.audits.challenge(ids)
                aid_file.write_text(aid + "\n")
                print(f"[prove] batch {b_idx+1}/{len(batches)} ({len(ids)} reqs) audit_id={aid} waiting...", flush=True)
            client.audits.wait(aid, 21600, 5)
            prove_s = time.perf_counter() - t0
            print(f"[prove] batch {b_idx+1}/{len(batches)} finished in {prove_s:.1f}s", flush=True)

            for r, item_dir, rec in batch:
                folder = client.audits.fetch(aid, rec)
                t_v0 = time.perf_counter()
                rep = Audit(profile, rec, folder, tools).verify()
                ver_s = time.perf_counter() - t_v0
                d = rep.as_dict()
                score = d.get("score") or d.get("facts", {}).get("score")
                verdict = rep.verdict.name if hasattr(rep.verdict, "name") else str(rep.verdict)
                out_row = {
                    "arm": summary["arm"],
                    "task_id": r["task_id"],
                    "name": r["name"],
                    "req_id": r["req_id"],
                    "audit_id": aid,
                    "batch_idx": b_idx,
                    "batch_prove_s": round(prove_s, 2),
                    "verify_s": round(ver_s, 3),
                    "crypto_verdict": verdict,
                    "score": score,
                    "finish": r["finish"],
                    "passed": r["passed"],
                    "usage": r["usage"],
                    "report": d,
                }
                (item_dir / "audit.json").write_text(json.dumps(out_row, ensure_ascii=False, indent=2) + "\n")
                audit_results.append(out_row)
                print(
                    f"  {r['task_id']} {r['name']:20s} crypto={verdict:8s} "
                    f"score={score} ver={ver_s:.2f}s pass={r['passed']}",
                    flush=True,
                )

    out_path = arm_dir / "audit_summary.json"
    out_path.write_text(json.dumps({
        "arm": summary["arm"],
        "audited": len(audit_results),
        "crypto_verified": sum(x["crypto_verdict"] == "VERIFIED" for x in audit_results),
        "rows": audit_results,
    }, ensure_ascii=False, indent=2) + "\n")
    print(f"=== AUDIT COMPLETE: {out_path} ({len(audit_results)} items) ===", flush=True)


if __name__ == "__main__":
    main()
