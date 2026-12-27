"""Export the benchmark's public test records only. Never use with customer traffic."""

import argparse
import hashlib
import os
from pathlib import Path

from decision import ensure, read, recorded, save
from fl2serve_client import Profile
from fl2serve_client.stream import read_stream
from load_trial import EXTRA, QUESTIONS, schedule


def capture(home, out):
    plan = read(home / "load/plan.json")
    ensure(
        plan["prompts"] == QUESTIONS + EXTRA and len(QUESTIONS) == 40,
        "unexpected prompts",
    )
    profile = Profile.load(
        home / "profile", (home / "trusted.sha256").read_text().strip()
    )
    docs = {}
    rows = []
    waves = []
    for w, (arm, indices) in enumerate(schedule()):
        block = read(home / "load" / f"wave-{w:02}.json")
        group = block.pop("rows")
        ensure(
            block["arm"] == arm and [r["i"] for r in group] == indices,
            "unexpected wave",
        )
        waves.append(block)
        for row in group:
            row["wave"] = w
            rows.append(row)
            ensure(row["arm"] == arm, "arm mismatch")
            if row["state"] != "ok":
                continue
            req = row["req"]
            name = req + ".json"
            a = read(home / "accepted" / name)
            ensure(
                req not in docs and a["id"] == req and a["selected"] == row["selected"],
                "selection mismatch",
            )
            folder = home / "records" / a["folder"]
            stage = recorded(profile, folder)
            r = stage.receipt
            body = (folder / "request.body").read_text()
            stream = (folder / "stream.sse").read_bytes()
            messages = read(folder / "request.body")["messages"]
            ensure(
                messages == [{"role": "user", "content": plan["prompts"][row["i"]]}],
                "unexpected query",
            )
            ensure(
                r["req_id"] == req
                and r["reply_len"] == row["tokens"]
                and r["prompt_len"] == row["prompt"]
                and r["finish_reason"] == row["finish"],
                "wrong receipt",
            )
            text = read_stream(stream).text
            ensure(
                hashlib.sha256(text.encode()).hexdigest() == row["output_sha256"]
                and bool(text.strip()) == row["nonblank"],
                "different SDK text",
            )
            docs[req] = dict(
                id=req,
                asked=read(folder / "asked.json"),
                body=body,
                stream=stream.decode(),
            )
            row["reasoning"] = r["think_len"]
            if arm in ("digit", "suffix"):
                t = read(home / "truth" / name)
                ensure(t["id"] == req and t["role"] == arm, "wrong intervention")
                row["truth"] = t
            if not row["selected"]:
                continue
            sel = read(home / "selected" / name)
            ensure(
                sel["id"] == req and sel["selected"] >= row["signed_at"],
                "early selection",
            )
            row["selected_at"] = sel["selected"]
            if (home / "pending" / name).exists():
                ref = read(home / "pending" / name)
                ensure(ref["id"] == req and ref["mode"] == "prefill", "wrong search")
                row["prefill_s"] = ref["ready"] - ref["started"]
                row["nominated"] = ref["choice"]
            else:
                row["declined"] = read(home / "declined" / name)["reason"]
    ensure(len(rows) == 256, "incomplete trial")
    series = dict(plan=plan, waves=waves, rows=rows)
    save(out / "measurements.json", series)
    save(out / "records.json", docs)
    save(out / "selection.json", [r["req"] for r in rows if r.get("selected")])
    (out / "profile.json").write_bytes((home / "profile/profile.json").read_bytes())
    for f in out.glob("*.json"):
        b = f.read_bytes()
        for k in ["adapter.key", "provider.key"]:
            ensure((home / k).read_bytes() not in b, "private key in export")
    print(len(docs), "signed responses", len(rows), "calls")


def timing(folder):
    f = read(folder / "out/times.json")
    (proof,) = (folder / "hz/run").glob("*/round/receipt.json")
    h = read(proof)
    ensure(not f["toy"] and h["ok"], "bad batch")
    return dict(
        id=folder.name,
        verified=read(folder / "verified.json"),
        model={
            k: f[k]
            for k in ("utc", "tokens", "requests", "proof_bytes", "seconds", "ecc")
        },
        iterations=f["prover"]["batches"],
        model_wh=f["measure"]["energy_wh"],
        opening={
            k: h[k]
            for k in (
                "utc",
                "proof_bytes",
                "verify_ms",
                "total",
                "statistical_zero_knowledge_log_lines",
            )
        },
    )


def settle(home, out):
    rows = read(out / "measurements.json")["rows"]
    answers = {
        r["req"]: read(home / "verdicts" / (r["req"] + ".json"))
        for r in rows
        if r.get("selected")
    }
    batches = [
        timing(p)
        for p in sorted((home / "batches").iterdir())
        if not (p / "split.json").is_file()
    ]
    save(out / "decisions.json", answers)
    save(out / "timings.json", batches)
    save(out / "search.json", read(home / "load/search.json"))
    print(len(batches), "batches", len(answers), "outcomes")


if __name__ == "__main__":
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("home", type=Path)
    p.add_argument("target", type=Path)
    p.add_argument("--results", action="store_true")
    args = p.parse_args()
    (settle if args.results else capture)(args.home, args.target)
