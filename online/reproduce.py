"""Recheck all receipts and proofs before joining operator labels and timings.
Python 3.10+ and Node 22+. No model, account or GPU is needed.
"""

import argparse
import hashlib
import json
import math
import subprocess
from collections import Counter
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
LIVE = HERE.parent / "demo/live"


def load(name):
    return json.loads((HERE / (name + ".json")).read_bytes())


def require(value, reason):
    if not value:
        raise ValueError(reason)


def digest(ids):
    return hashlib.sha256(b"".join(i.to_bytes(4, "little") for i in ids)).hexdigest()


def percentile(values, q):
    v = sorted(values)
    pos = (len(v) - 1) * q
    lo = math.floor(pos)
    return v[lo] + (v[math.ceil(pos)] - v[lo]) * (pos - lo)


def distribution(values):
    a = [x for x in values if x is not None]
    return (
        dict(n=len(a), p50=median(a), p95=percentile(a, 0.95), maximum=max(a))
        if a
        else dict(n=0)
    )


def replay():
    return json.loads(subprocess.check_output(["node", str(LIVE / "offline.mjs")]))


def study(verified, native=None):
    v = {x["id"]: x for x in verified}
    data = load("measurements")
    rows = data["rows"]
    truth = {x["req"]: x for x in rows}
    dec = load("decisions")
    require(
        len(v) == len(verified) == len(rows) == 256 and set(v) == truth.keys(),
        "receipt roster",
    )
    selected = {r for r, x in truth.items() if x["selected"]}
    require(
        selected
        == set(dec)
        == {k for k, x in v.items() if x["verdict"] != "NOT_SAMPLED"},
        "selection",
    )
    eligible = {k for k in selected if "nominated" in truth[k]}
    require(len(selected) == 60 and len(eligible) == 58, "incomplete replay")
    labels = json.loads((LIVE / "records/labels.json").read_bytes())
    require(
        labels == {k: [x["arm"], x["i"], x["wave"]] for k, x in truth.items()}, "labels"
    )
    if native is not None:
        require(set(native) == eligible, "native verifier roster")
    for k, x in truth.items():
        y = v[k]
        require(
            x["state"] == "ok" and data["plan"]["prompts"][x["i"]] == y["prompt"],
            "question",
        )
        require(
            hashlib.sha256(y["text"].encode()).hexdigest() == x["output_sha256"]
            and bool(y["text"].strip()) == x["nonblank"],
            "returned content",
        )
        require(
            x["finish"] == y["finish"] and x["reasoning"] == y["hidden"],
            "receipt metadata",
        )
        if k in selected:
            require(x["selected_at"] >= x["signed_at"], "selection timestamp")
            d = {f: a for f, a in dec[k].items() if f not in {"batch", "verified"}}
            require(all(y.get(f) == a for f, a in d.items()), "decision " + k)
            if k in eligible:
                require(
                    y.get("probed_index") == (x["nominated"] or [None])[0],
                    "different search position",
                )
                if x["nominated"] and y["verdict"] == "MISMATCH":
                    require(y["reference"] == x["nominated"][1], "different reference")
                if native is not None:
                    require(d == native[k], "native result " + k)
        if "truth" in x:
            t = x["truth"]
            require(
                t["role"] == x["arm"]
                and t["id"] == k
                and t["changed"] == (t["original_digest"] != t["served_digest"]),
                "intervention log",
            )
            require(t["served_digest"] == digest(y.get("body", [])), "served token IDs")

    def coverage(group):
        ids = [x["req"] for x in group]
        return dict(
            calls=len(ids),
            visible=sum(x["nonblank"] for x in group),
            selected=len(set(ids) & selected),
            eligible=len(set(ids) & eligible),
            verdicts=dict(Counter(v[k]["verdict"] for k in ids)),
            alerts=sum(bool(v[k].get("alert")) for k in ids),
            nominations=sum(x.get("nominated") is not None for x in group),
        )

    def performance(group):
        ws = sorted({x["wave"] for x in group})
        waves = [data["waves"][j] for j in ws]
        require(
            len(ws) * 8 == len(group)
            and all(w["arm"] == group[0]["arm"] for w in waves),
            "incomplete waves",
        )
        elapsed = sum(w["serving"] for w in waves)
        return dict(
            **coverage(group),
            seconds=elapsed,
            with_drain=sum(w["drained"] for w in waves),
            rps=len(group) / elapsed,
            tokens=sum(x["tokens"] for x in group),
            latency_s=distribution(x["latency"] for x in group),
            first_text_s=distribution(x["first"] for x in group),
        )

    arms = {
        a: [x for x in rows if x["arm"] == a]
        for a in ("short", "signed", "sampled", "all", "digit", "suffix")
    }
    arms["long"] = arms["signed"][:40]

    def same(name):
        return [x["i"] for x in arms[name]]

    require(
        same("signed") == same("sampled") == list(range(40)) * 2
        and same("short") == same("long") == same("all") == list(range(40)),
        "unpaired inputs",
    )
    performance_by_arm = {a: performance(xs) for a, xs in arms.items()}
    native_draws = [x for x in arms["sampled"] + arms["all"] if x["selected"]]
    changed = [x for x in rows if x.get("truth", {}).get("changed")]

    def sensitivity(group):
        hits = [x for x in group if v[x["req"]]["verdict"] == "MISMATCH"]
        return dict(
            **coverage(group),
            first_position=sum(
                v[x["req"]]["index"] == x["truth"]["first"] for x in hits
            ),
            restored_original=sum(
                (v[x["req"]]["index"], v[x["req"]]["reference"])
                == (x["truth"]["first"], x["truth"]["original_at_split"])
                for x in hits
            ),
        )

    interventions = {
        a: sensitivity([x for x in changed if x["arm"] == a])
        for a in ("digit", "suffix")
    }
    search = load("search")
    require(
        {s["req"] for s in search} == eligible and len(search) == len(eligible),
        "search roster",
    )
    costs = {}
    for a in ("decode", "prefill"):
        t = [s[a]["seconds"] for s in search]
        costs[a] = dict(
            seconds=sum(t),
            nominated=sum(s[a]["choice"] is not None for s in search),
            **distribution(t),
        )
    costs["ratio"] = costs["decode"]["seconds"] / costs["prefill"]["seconds"]
    costs["different_between_searches"] = sum(
        s["decode"]["choice"] != s["prefill"]["choice"] for s in search
    )
    costs["different_from_live_prefill"] = sum(
        truth[s["req"]]["nominated"] != s["prefill"]["choice"] for s in search
    )
    retry = set(load("recovery")["receipts"])
    require(len(retry) == 51 and retry <= eligible, "recovery roster")
    times = load("timings")
    require(
        {x["id"]: x["verified"]["count"] for x in times}
        == dict(Counter(dec[k]["batch"] for k in eligible)),
        "proof membership",
    )
    delay = distribution(dec[k]["verified"] - truth[k]["signed_at"] for k in eligible)
    return dict(
        total=coverage(rows),
        serving=performance_by_arm,
        untreated_selected=coverage(native_draws),
        changed=sensitivity(changed),
        interventions=interventions,
        unchanged_intervention=coverage(
            [x for x in rows if "truth" in x and not x["truth"]["changed"]]
        ),
        search=costs,
        receipt_to_verification_s=delay,
        retried=len(retry),
        batches=len(times),
        statements=sum(x["model"]["requests"] for x in times),
        relative_rps=performance_by_arm["sampled"]["rps"]
        / performance_by_arm["signed"]["rps"]
        - 1,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--native", type=Path, help="Also compare a native verifier output file"
    )
    args = p.parse_args()
    print(
        json.dumps(
            study(
                replay(), json.loads(args.native.read_bytes()) if args.native else None
            ),
            indent=2,
            sort_keys=True,
            allow_nan=False,
        )
    )
