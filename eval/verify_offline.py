"""Independent offline verification of all 50 H800 8K proofs + deterministic negative controls on local CPU."""

import argparse
import hashlib
import json
import math
import shutil
import sys
import tempfile
import time
from pathlib import Path

# Support running directly from repo root
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "client"))
sys.path.insert(0, str(REPO / "eval"))

from fl2serve_client import Profile, Verdict, records
from fl2serve_client.audit import Audit, Tools
from fl2serve_client.tools import FL2Verifier, HiddenZKVerifier

CLIP = 704
SLACK = 128


def fl2_grade_bucket(g: int, reply_len: int) -> int:
    """Compute FL2's exact grade bucket a in {1..6} from raw score G and reply token count n."""
    for a in range(1, 6):
        price = min(CLIP * reply_len, (reply_len + SLACK) << (a - 1))
        if g <= 4 * price:
            return a
    return 6


def fl2_reply_word(g: int, k: int, e: int, reply_len: int, finish: str) -> str:
    """Mirror Anthropic FlashProve 2 rule::reply for greedy (T=0) natural-stop replies."""
    a = fl2_grade_bucket(g, reply_len)
    if g == 0:
        return "exact"
    if g == 4 * CLIP * reply_len or a == 6:
        return "not passed (over limit)"
    if finish == "stop" and e == 0:
        return "consistent (ending not confirmed)"
    return "consistent"


def verify_one(profile, tools, rec, bundle_dir: Path) -> tuple[str, dict, float]:
    t0 = time.perf_counter()
    rep = Audit(profile, rec, bundle_dir, tools).verify()
    dt = time.perf_counter() - t0
    verdict = rep.verdict.name if hasattr(rep.verdict, "name") else str(rep.verdict)
    return verdict, rep.as_dict(), round(dt, 3)


def run_negative_controls(profile, profile_dir: Path, tools, honest_dir: Path, task_ids: list[str]) -> dict:
    """Run 4 deterministic cryptographic negative controls on the real H800 8K honest bundles."""
    out = {
        "cross_order_proof_swap": {"tested": 0, "blocked": 0, "details": []},
        "hidden_count_inflation": {"tested": 0, "blocked": 0, "details": []},
        "visible_byte_tamper": {"tested": 0, "blocked": 0, "details": []},
        "unpinned_sys_commit": {"tested": 0, "blocked": 0, "details": []},
    }

    items = []
    for tid in task_ids:
        item_dir = honest_dir / "items" / tid
        rec, = records(item_dir / "records")
        bundle_dir = next((item_dir / "records").rglob("bundle.json")).parent
        items.append((tid, item_dir, rec, bundle_dir))

    # 1. Cross-order proof swap: pair record i with bundle (i+1)
    for idx, (tid, _, rec, _) in enumerate(items):
        other_tid, _, _, other_bundle = items[(idx + 1) % len(items)]
        v, d, _ = verify_one(profile, tools, rec, other_bundle)
        blocked = v != "VERIFIED"
        out["cross_order_proof_swap"]["tested"] += 1
        out["cross_order_proof_swap"]["blocked"] += int(blocked)
        out["cross_order_proof_swap"]["details"].append(
            {"record": tid, "bundle": other_tid, "verdict": v, "reasons": d.get("reasons", [])}
        )

    # 2, 3, 4: Tamper copies of the real records in a temp dir
    with tempfile.TemporaryDirectory() as tmp:
        tmp_p = Path(tmp)
        for tid, item_dir, _, bundle_dir in items:
            # 2. Hidden reasoning count +1 in receipt (breaks signature & count conservation)
            c2 = tmp_p / f"count_{tid}"
            shutil.copytree(item_dir / "records", c2)
            r2, = records(c2)
            stream_p = next(c2.rglob("stream.sse"))
            raw = stream_p.read_text()
            idx_hr = raw.rfind('"hidden_reasoning":')
            assert idx_hr > 0
            # Increment hidden_reasoning integer in the trailing receipt event
            pre, post = raw[:idx_hr], raw[idx_hr:]
            num_start = post.index(":") + 1
            num_end = num_start
            while post[num_end] in " 0123456789":
                num_end += 1
            old_val = int(post[num_start:num_end].strip())
            mutated = pre + post[:num_start] + str(old_val + 1) + post[num_end:]
            stream_p.write_text(mutated)
            v2, d2, _ = verify_one(profile, tools, r2, bundle_dir)
            out["hidden_count_inflation"]["tested"] += 1
            out["hidden_count_inflation"]["blocked"] += int(v2 != "VERIFIED")
            out["hidden_count_inflation"]["details"].append({"task": tid, "verdict": v2, "reasons": d2.get("reasons", [])})

            # 3. Visible byte tamper (flip 1 char in visible content SSE chunk)
            c3 = tmp_p / f"vis_{tid}"
            shutil.copytree(item_dir / "records", c3)
            r3, = records(c3)
            stream_p3 = next(c3.rglob("stream.sse"))
            lines = stream_p3.read_text().splitlines(keepends=True)
            flipped = False
            for li, ln in enumerate(lines):
                if '"content":"' in ln and '"fl2serve_receipt"' not in ln:
                    pos = ln.index('"content":"') + len('"content":"')
                    if pos < len(ln) and ln[pos] not in ('"', "\\"):
                        ch = "X" if ln[pos] != "X" else "Y"
                        lines[li] = ln[:pos] + ch + ln[pos + 1 :]
                        flipped = True
                        break
            assert flipped, f"no content chunk found for {tid}"
            stream_p3.write_text("".join(lines))
            v3, d3, _ = verify_one(profile, tools, r3, bundle_dir)
            out["visible_byte_tamper"]["tested"] += 1
            out["visible_byte_tamper"]["blocked"] += int(v3 != "VERIFIED")
            out["visible_byte_tamper"]["details"].append({"task": tid, "verdict": v3, "reasons": d3.get("reasons", [])})

            # 4. Unpinned sys_commit check: verify real record against a profile pinning a different system commitment
            alt_prof_dir = tmp_p / f"altprof_{tid}"
            shutil.copytree(profile_dir, alt_prof_dir)
            pj = json.loads((alt_prof_dir / "profile.json").read_text())
            pj["system_prompts"]["v1"] = hashlib.sha256(b"other-system-prompt").hexdigest()
            (alt_prof_dir / "profile.json").write_text(json.dumps(pj, separators=(",", ":"), sort_keys=True))
            alt_profile = Profile.load(alt_prof_dir)
            r4, = records(item_dir / "records")
            rep4, _ = r4.check_stage1(alt_profile)
            v4 = rep4.verdict.name if hasattr(rep4.verdict, "name") else str(rep4.verdict)
            out["unpinned_sys_commit"]["tested"] += 1
            out["unpinned_sys_commit"]["blocked"] += int(v4 != "VERIFIED")
            out["unpinned_sys_commit"]["details"].append({"task": tid, "verdict": v4, "reasons": rep4.as_dict().get("reasons", [])})

    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backup-dir", required=True)
    ap.add_argument("--verifier", required=True)
    ap.add_argument("--fl2hz", required=True)
    ap.add_argument("--out-dir", required=True)
    args = ap.parse_args()

    backup = Path(args.backup_dir)
    runs = backup / "clean8k-runs"
    profile_dir = backup / "customer-profile"
    profile = Profile.load(profile_dir)
    tools = Tools(FL2Verifier([args.verifier]), HiddenZKVerifier([args.fl2hz]))
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    proved_arms = ["honest_8b", "quant_w4a16", "swap_r1_1.5b", "sys_tamper", "think_cut"]
    audited_tasks = [f"T{i:02d}" for i in range(1, 11)]

    all_arms = {}
    # First ingest inference summaries for all 7 arms
    for arm_name in ["native_8b", "honest_8b", "quant_w4a16", "quant_fp8", "swap_r1_1.5b", "sys_tamper", "user_tamper", "think_cut"]:
        sp = runs / arm_name / "summary.json"
        if not sp.exists():
            continue
        s = json.loads(sp.read_text())
        all_arms[arm_name] = {
            "inference": {
                "tasks": s["tasks"],
                "stopped_nonempty": s["stopped_nonempty"],
                "passed": s["passed"],
                "pass_rate": round(s["passed"] / max(1, s["tasks"]), 4),
                "avg_reply_tokens": s.get("avg_reply_tokens", s.get("avg_completion_tokens")),
                "avg_think_tokens": s.get("avg_think_tokens"),
                "avg_visible_tokens": s.get("avg_visible_tokens"),
                "wall_s": s.get("wall_s"),
                "tok_per_s": s.get("tok_per_s"),
                "stage1_rejected_tasks": s.get("stage1_rejected_tasks", []),
            }
        }

    # Independently re-verify all 50 real H800 8K proofs locally on Apple Silicon CPU!
    total_verified = 0
    total_checked = 0
    mac_verify_times = []

    for arm_name in proved_arms:
        arm_dir = runs / arm_name
        h800_audit = json.loads((arm_dir / "audit_summary.json").read_text())
        h800_by_tid = {r["task_id"]: r for r in h800_audit["rows"]}
        inf_by_tid = {r["task_id"]: r for r in json.loads((arm_dir / "summary.json").read_text())["rows"]}

        verified_rows = []
        for tid in audited_tasks:
            item_dir = arm_dir / "items" / tid
            rec, = records(item_dir / "records")
            bundle_dir = next((item_dir / "records").rglob("bundle.json")).parent
            verdict, rep_dict, dt = verify_one(profile, tools, rec, bundle_dir)
            total_checked += 1
            if verdict == "VERIFIED":
                total_verified += 1
            mac_verify_times.append(dt)

            sc = rep_dict.get("score") or rep_dict.get("facts", {}).get("score")
            h800_sc = h800_by_tid[tid]["score"] or h800_by_tid[tid]["report"].get("score")
            assert sc == h800_sc, f"Score mismatch {arm_name}/{tid}: Mac {sc} vs H800 {h800_sc}"

            usage = inf_by_tid[tid]["usage"]
            reply_len = usage["hidden_reasoning"] + usage["visible"]
            grade_a = fl2_grade_bucket(sc["G"], reply_len)
            fl2_word = fl2_reply_word(sc["G"], sc["K"], sc["E"], reply_len, inf_by_tid[tid]["finish"])

            row = {
                "task_id": tid,
                "name": inf_by_tid[tid]["name"],
                "req_id": rec.req_id,
                "finish": inf_by_tid[tid]["finish"],
                "unit_test_passed": inf_by_tid[tid]["passed"],
                "think_tokens": usage["hidden_reasoning"],
                "visible_tokens": usage["visible"],
                "reply_tokens": reply_len,
                "mac_crypto_verdict": verdict,
                "mac_verify_s": dt,
                "h800_batch_prove_s": h800_by_tid[tid]["batch_prove_s"],
                "G": sc["G"],
                "K": sc["K"],
                "E": sc["E"],
                "grade_a": grade_a,
                "mean_gap_nats_at_most": sc["mean_gap_nats_at_most"],
                "unbounded": sc["says_nothing"],
                "fl2_reply_word": fl2_word,
            }
            verified_rows.append(row)
            print(
                f"[Mac-Offline] {arm_name:12s} {tid} {row['name']:18s} "
                f"{verdict:8s} a={grade_a} K={sc['K']:4d} gap={str(sc['mean_gap_nats_at_most']):>6s} "
                f"pass={str(row['unit_test_passed']):5s} ({dt:.2f}s)",
                flush=True,
            )

        all_arms[arm_name]["audited"] = {
            "count": len(verified_rows),
            "crypto_verified": sum(r["mac_crypto_verdict"] == "VERIFIED" for r in verified_rows),
            "unit_test_passed": sum(r["unit_test_passed"] for r in verified_rows),
            "grade_a_1": sum(r["grade_a"] == 1 for r in verified_rows),
            "grade_a_gt_1": sum(r["grade_a"] > 1 for r in verified_rows),
            "unbounded_a6": sum(r["grade_a"] == 6 for r in verified_rows),
            "K_positive": sum(r["K"] > 0 for r in verified_rows),
            "max_K": max(r["K"] for r in verified_rows),
            "min_grade_a": min(r["grade_a"] for r in verified_rows),
            "max_grade_a": max(r["grade_a"] for r in verified_rows),
            "h800_round_prove_s": verified_rows[0]["h800_batch_prove_s"],
            "h800_per_req_prove_s": round(verified_rows[0]["h800_batch_prove_s"] / len(verified_rows), 2),
            "mac_avg_verify_s": round(sum(r["mac_verify_s"] for r in verified_rows) / len(verified_rows), 3),
            "rows": verified_rows,
        }

    print("\n=== Running 40 deterministic cryptographic negative controls on real H800 8K bundles ===", flush=True)
    neg = run_negative_controls(profile, profile_dir, tools, runs / "honest_8b", audited_tasks)
    for k, v in neg.items():
        print(f"  {k:26s}: {v['blocked']}/{v['tested']} blocked", flush=True)

    # Assemble clean single-source-of-truth benchmark receipt
    prof_raw = json.loads((profile_dir / "profile.json").read_text())
    master = {
        "schema": "flashprove-serve.h800_8k_5arm.v1",
        "model": "deepseek-ai/DeepSeek-R1-Distill-Llama-8B",
        "context_tokens": prof_raw["max_context"],
        "temperature": 0,
        "hidden_system_tokens": prof_raw["system_lengths"][prof_raw["system_active"]],
        "profile_sha256": hashlib.sha256((profile_dir / "profile.json").read_bytes()).hexdigest(),
        "weights_commitment": prof_raw["fl2"]["commitments"]["weights"],
        "safeguard_commitment": prof_raw["fl2"]["commitments"]["safeguard"],
        "system_commitment": prof_raw["system_prompts"][prof_raw["system_active"]],
        "hardware": {
            "prover_gpu": "1x NVIDIA H800 PCIe 80GB (sm_90, driver 620.70.10, ECC off)",
            "key_status": "single-card nested to8K research key (--unkept, ~99.90 bits post-PoW)",
            "offline_verifier_host": "Apple Silicon Mac (independent CPU replay, zero network)",
        },
        "totals": {
            "proved_and_mac_verified": total_verified,
            "proved_checked": total_checked,
            "mac_avg_verify_s": round(sum(mac_verify_times) / max(1, len(mac_verify_times)), 3),
            "negative_controls_tested": sum(v["tested"] for v in neg.values()),
            "negative_controls_blocked": sum(v["blocked"] for v in neg.values()),
        },
        "arms": all_arms,
        "negative_controls": neg,
    }
    (out_dir / "results.json").write_text(json.dumps(master, ensure_ascii=False, indent=2) + "\n")

    # Export clean blind-test samples for T01, T02, T04, T07 (for interactive demo & blog examples)
    from tasks import TASKS
    task_map = {t["id"]: t for t in TASKS}
    demo_samples = {}
    for tid in ["T01", "T02", "T04", "T07", "T10"]:
        demo_samples[tid] = {
            "task_id": tid,
            "name": task_map[tid]["name"],
            "prompt": task_map[tid]["prompt"],
            "arms": {},
        }
        for arm_name in proved_arms:
            inf_row = next(r for r in json.loads((runs / arm_name / "summary.json").read_text())["rows"] if r["task_id"] == tid)
            aud_row = next(r for r in all_arms[arm_name]["audited"]["rows"] if r["task_id"] == tid)
            demo_samples[tid]["arms"][arm_name] = {
                "req_id": aud_row["req_id"],
                "finish": inf_row["finish"],
                "unit_test_passed": inf_row["passed"],
                "think_tokens": aud_row["think_tokens"],
                "visible_tokens": aud_row["visible_tokens"],
                "visible": inf_row["visible"],
                "grade_a": aud_row["grade_a"],
                "G": aud_row["G"],
                "K": aud_row["K"],
                "E": aud_row["E"],
                "mean_gap_nats_at_most": aud_row["mean_gap_nats_at_most"],
                "unbounded": aud_row["unbounded"],
                "fl2_reply_word": aud_row["fl2_reply_word"],
                "mac_verify_s": aud_row["mac_verify_s"],
            }
    (out_dir / "demo_samples.json").write_text(json.dumps(demo_samples, ensure_ascii=False, indent=2) + "\n")
    print(f"\n=== ALL DONE: {total_verified}/{total_checked} Mac-verified, "
          f"{master['totals']['negative_controls_blocked']}/{master['totals']['negative_controls_tested']} negative controls blocked ===")


if __name__ == "__main__":
    main()
