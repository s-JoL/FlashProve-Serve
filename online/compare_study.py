"""Recompute the two fixed experiments. Proofs are checked before joining labels.

With --upstream, run the pinned Rust per-reply function and compare to the
Python translation below. The cut flag is false, the reasoning delimiter and
the terminal marker are recognized controls, temperature is zero. This is
not a replay of the upstream website, group bars or alarm policy.
"""

import argparse
import hashlib
import json
import subprocess
from collections import Counter
from pathlib import Path
from statistics import median

import upstream_rule

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "demo/comparison"


def read(p):
    return json.loads(p.read_bytes())


def require(b, msg):
    if not b:
        raise ValueError(msg)


def per_reply(x):
    # client/src/road/rule.rs, revision in upstream_rule.py. Only branches
    # reachable for a verified greedy response with a recorded ending.
    n = x["tokens"]
    g, _, e = x["score"]
    end = x["finish"] == "stop"
    require(n > 0 and x["finish"] in ("stop", "length"), "unknown ending")
    cut = not end and n < x["budget"]
    near = e == 1 or g == 0
    a = next((k for k in range(1, 6) if g <= 4 * min(704 * n, (n + 128) << (k - 1))), 6)
    if g == 0:
        word = "exact, but it is cut short, or a token has no text" if cut else "exact"
    elif end and n == 1:
        word = (
            "not judged: empty"
            if a == 1 and near
            else "not judged: empty, and not the model's near choice, so it counts as no reply"
        )
    elif cut:
        word = (
            "not passed, which accuses nobody: it is cut short, or a token has no text"
        )
    elif g == 2816 * n:
        word = "not passed, which accuses nobody: its score is over the limit"
    elif n < 64 and (
        (end and not near) or x["prompt"] > 1024 or ((n + 128) << (a - 1)) > 24 * n
    ):
        word = "too short to tell"
    elif end and not near:
        word = "consistent, ending not confirmed"
    else:
        word = "consistent"
    return dict(passed=word in ("exact", "consistent"), word=word)


def wilson(k, n):
    if not n:
        return None
    z = 1.95996398454
    p = k / n
    a = p + z * z / (2 * n)
    b = z * (p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5
    return [
        round(max(0, (a - b) / (1 + z * z / n)), 5),
        round(min(1, (a + b) / (1 + z * z / n)), 5),
    ]


def counts(xs):
    def tally(k):
        return sum(k(x) for x in xs)

    n = len(xs)
    n_alert = tally(lambda x: x["alert"])
    return dict(
        n=n,
        visible=tally(lambda x: x["nonblank"]),
        whole_exact=tally(lambda x: x["score"][0] == 0),
        fl2_counts=dict(Counter(x["word"] for x in xs)),
        fl2_pass=tally(lambda x: x["passed"]),
        over_limit=tally(lambda x: "over the limit" in x["word"]),
        short=tally(lambda x: x["word"] == "too short to tell"),
        short_mismatch=tally(
            lambda x: x["word"] == "too short to tell" and x["verdict"] == "MISMATCH"
        ),
        short_alert=tally(lambda x: x["word"] == "too short to tell" and x["alert"]),
        over_limit_or_alert=tally(
            lambda x: "over the limit" in x["word"] or x["alert"]
        ),
        # Retrospective screens, not FL2 client decisions or lower bounds.
        whole_positive=tally(lambda x: x["score"][0] > 0),
        k_positive=tally(lambda x: x["score"][1] > 0),
        k_and_alert=tally(lambda x: x["score"][1] > 0 and x["alert"]),
        k_and_mismatch=tally(
            lambda x: x["score"][1] > 0 and x["verdict"] == "MISMATCH"
        ),
        k_zero_mismatch=tally(
            lambda x: x["score"][1] == 0 and x["verdict"] == "MISMATCH"
        ),
        body_positive=tally(lambda x: x.get("bodyG", 0) > 0),
        body_exact=tally(lambda x: x.get("bodyG") == 0),
        body_graded=tally(lambda x: "bodyG" in x),
        nominated=tally(lambda x: "index" in x),
        serve=dict(Counter(x["verdict"] for x in xs)),
        alerts=n_alert,
        alert_wilson_95=wilson(n_alert, n),
        pass_and_mismatch=tally(lambda x: x["passed"] and x["verdict"] == "MISMATCH"),
        pass_and_alert=tally(lambda x: x["passed"] and x["alert"]),
        nonpass_and_alert=tally(lambda x: not x["passed"] and x["alert"]),
        nonpass_but_exact_body=tally(lambda x: not x["passed"] and x.get("bodyG") == 0),
        conflict_among_full_nonzero=tally(
            lambda x: x["score"][0] > 0 and x["verdict"] == "MISMATCH"
        ),
        body_exact_full_positive=tally(
            lambda x: x["score"][0] > 0 and x.get("bodyG") == 0
        ),
        reviewed=tally(lambda x: x["verdict"] == "MISMATCH" and not x["alert"]),
    )


def summary(name, signed, native=None, upstream=None):
    matched = name == "matched"
    raw = read(
        ROOT / "online/measurements.json" if matched else PUBLIC / name / "routing.json"
    )
    labels = [x for x in raw["rows"] if not matched or "nominated" in x]
    meta = {x["req"]: x for x in labels if x["state"] == "ok"}
    require(len(labels) == (58 if matched else 80), "schedule incomplete")
    require(
        len(signed) == len(meta) and set(x["id"] for x in signed) == set(meta),
        "unmatched rows",
    )
    if native is not None:
        require(
            native == {x["id"]: x["claims"] for x in signed},
            "different native statements",
        )
    old = read(ROOT / "online/decisions.json") if matched else {}
    times = read(PUBLIC / name / "times.json")
    flat = []
    for x in signed:
        key = x["id"]
        r = meta[key]
        require(
            (r["prompt"], r["tokens"], r["reasoning"], r["finish"])
            == (x["prompt"], x["tokens"], x["hidden"], x["finish"]),
            "length or finish mismatch",
        )
        require(
            raw["plan"]["prompts"][r["i"]] == x["question"]
            and x["budget"] == raw["plan"]["budget"],
            "prompt or budget",
        )
        require(
            hashlib.sha256(x["text"].encode()).hexdigest() == r["output_sha256"]
            and bool(x["text"].strip()) == r["nonblank"],
            "different stream",
        )
        require(x["claims"][0][0] == "whole", "missing whole")
        require(
            r.get("nominated") is not None if "index" in x else not r.get("nominated"),
            "wrong search",
        )
        if "index" in x:
            require(x["index"] == r["nominated"][0], "candidate position")
            if not matched:
                require(x["claims"][2][0] == r["nominated"], "different candidate")
        if matched:
            d = old[key]
            require(
                (d["verdict"], d["alert"]) == (x["verdict"], x["alert"]),
                "different pilot result",
            )
            if x["verdict"] == "MISMATCH":
                require(
                    [d["index"], d["reference"]] == r["nominated"],
                    "different previous position",
                )
        else:
            require(
                r["role"] in ("8B", "3B") and r["selected_at"] >= r["signed_at"],
                "role or timing",
            )
            require(
                [r["i"], r["role"]] in raw["plan"]["schedule"][r["wave"]], "wrong route"
            )
        row = dict(
            id=key,
            i=r["i"],
            role=r["arm"] if matched else r["role"],
            prompt=x["prompt"],
            tokens=x["tokens"],
            budget=x["budget"],
            finish=x["finish"],
            nonblank=r["nonblank"],
            score=x["claims"][0][1],
            verdict=x["verdict"],
            alert=x["alert"],
        )
        for k in ("bodyG", "index", "candidateG", "deliveredG"):
            if k in x:
                row[k] = x[k]
        if "index" in x:
            row["delivered_id"] = x["delivered"]
            if "reference" in x:
                row["candidate_id"] = x["reference"]
                require(x["reference"] == r["nominated"][1], "wrong alternate")
        row.update(per_reply(row))
        require(row["word"] == x["word"], "browser rule disagreement")
        flat.append(row)
    if upstream:
        ref = upstream_rule.run(upstream, flat)
        require(ref == [per_reply(x) for x in flat], "FL2 rule disagreement")
    flat.sort(key=lambda x: (x["i"], x["role"], x["id"]))
    groups = {"all": counts(flat)}
    if matched:
        arms = {
            "untreated": [x for x in flat if x["role"] in ("sampled", "all")],
            "changed": [
                x for x in flat if meta[x["id"]].get("truth", {}).get("changed")
            ],
            "unchanged": [
                x
                for x in flat
                if x["role"] == "suffix" and not meta[x["id"]]["truth"]["changed"]
            ],
        }
        for a in ("suffix", "digit"):
            arms[a] = [x for x in arms["changed"] if x["role"] == a]
        for k, v in arms.items():
            groups[k] = counts(v)
    else:
        for a in ("8B", "3B"):
            xs = [x for x in flat if x["role"] == a]
            groups[a] = counts(xs)
            groups[a + "_visible"] = counts([x for x in xs if x["nonblank"]])
        pairs = {}
        for x in flat:
            pair = pairs.setdefault(x["i"], {})
            require(x["role"] not in pair, "duplicate route")
            pair[x["role"]] = x
        if len(meta) == len(labels):
            require(
                len(pairs) == 40 and all(len(p) == 2 for p in pairs.values()),
                "missing pair",
            )
        pairs = [
            x
            for x in pairs.values()
            if len(x) == 2 and x["3B"]["nonblank"] and x["8B"]["nonblank"]
        ]
        for same in [True, False]:
            g = [
                x["3B"]
                for x in pairs
                if (
                    meta[x["3B"]["id"]]["output_sha256"]
                    == meta[x["8B"]["id"]]["output_sha256"]
                )
                == same
            ]
            groups["paired_equal_text" if same else "paired_different_text"] = counts(g)
        pair_summary = dict(
            both_visible=len(pairs),
            discordant_3b_only=sum(
                x["3B"]["alert"] and not x["8B"]["alert"] for x in pairs
            ),
            discordant_8b_only=sum(
                x["8B"]["alert"] and not x["3B"]["alert"] for x in pairs
            ),
            both_alert=sum(x["3B"]["alert"] and x["8B"]["alert"] for x in pairs),
        )
    seconds = [
        t["model"]["seconds"]["prove"] + t["opening"]["total"]["proving_wall_s"]
        for t in times
    ]
    count = sum(t["model"]["requests"] for t in times)
    require(count == sum(len(x["claims"]) for x in signed), "proof count mismatch")
    groups["trial"] = dict(
        assignments=len(labels),
        failed=len(labels) - len(meta),
        new_statements=count,
        batches=len(times),
        stage_wall_s=round(sum(seconds), 3),
        median_stage_per_batch_s=round(median(seconds), 3),
        model_prove_s=round(sum(t["model"]["seconds"]["prove"] for t in times), 3),
        opening_s=round(sum(t["opening"]["total"]["proving_wall_s"] for t in times), 3),
        body_only=sum("bodyG" in x for x in signed),
        whole_only=len(signed),
        automatic=sum(
            0 if "bodyG" not in x else 2 if "index" in x else 1 for x in signed
        ),
    )
    if not matched:
        groups["trial"]["pairs"] = pair_summary
    return dict(summary=groups, rows=flat)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--upstream",
        type=Path,
        help="Local FlashProve repository containing the pinned commit",
    )
    p.add_argument("--native", type=Path, help="Output of study_native.py")
    args = p.parse_args()
    data = json.loads(subprocess.check_output(["node", str(PUBLIC / "offline.mjs")]))
    native = read(args.native) if args.native else None
    out = {
        k: summary(k, rows, native[k] if native else None, args.upstream)
        for k, rows in data.items()
    }
    print(json.dumps(out, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
