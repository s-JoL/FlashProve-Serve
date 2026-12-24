"""Compare wall times on the same provider host. Disclose all unmatched pairs."""

import argparse
import json
import statistics
from datetime import datetime
from pathlib import Path


def summarize(root, case):
    spec = json.loads((root / "plan.json").read_text())
    rows = [
        json.loads(line) for line in (root / "latency.jsonl").read_text().splitlines()
    ]
    data = [r for r in rows if not r["warmup"]]
    failed = [r for r in rows if "failure" in r]
    if failed or len(data) != len(spec["questions"]) * 2:
        raise ValueError("Incomplete experiment. Retain data and report failure.")
    n = len(spec["questions"])
    diffs = []
    mismatch = []
    for i in range(n):
        pair = [r for r in data if r["pair"] == i]
        a, b = sorted(pair, key=lambda r: r["arm"])
        if a["arm"] != "direct" or b["arm"] != "signed" or a["prompt"] != b["prompt"]:
            raise ValueError("Mismatched prompts or arms")
        if a["reply"] != b["reply"]:
            mismatch.append(i)
        else:
            diffs.append(round(b["wall_s"] - a["wall_s"], 4))
    stats = {
        "pairs": n,
        "excluded_warmups": len(rows) - len(data),
        "failure_count": len(failed),
        "different_reply_lengths": mismatch,
        "matched_length_median_signed_minus_direct_s": statistics.median(diffs)
        if diffs
        else None,
        "temperature": spec["temperature"],
        "limit": spec["max_tokens"],
        "parallel": spec["parallel"],
        "sampler_loaded_both_arms": True,
        "fl2_sampling_requested": False,
    }
    for arm in ("direct", "signed"):
        group = [r for r in data if r["arm"] == arm]
        stats[arm] = {
            "median_s": statistics.median(r["wall_s"] for r in group),
            "sum_s": round(sum(r["wall_s"] for r in group), 4),
            "generation_tokens": sum(r["reply"] for r in group),
            "at_limit": sum(r["reply"] == spec["max_tokens"] for r in group),
        }
    stats["signed"]["no_visible_tokens"] = sum(r.get("visible") == 0 for r in data)
    if case:
        hz = json.loads(case.read_bytes())
        start = datetime.fromisoformat(hz["utc"]).timestamp()
        end = start + hz["total"]["proving_wall_s"]
        stats["signed_pairs_entirely_inside_hidden_zk"] = [
            r["pair"]
            for r in data
            if r["arm"] == "signed" and r["start"] >= start + 2 and r["end"] <= end - 1
        ]
    return stats


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("--hz", type=Path)
    a = p.parse_args()
    print(json.dumps(summarize(a.folder, a.hz), indent=2))
