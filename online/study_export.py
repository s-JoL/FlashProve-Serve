"""Export only the prepared synthetic comparison fixtures. Never for customer data."""

import os
import shutil
import argparse
import hashlib
from pathlib import Path
from collect import timing
from decision import read, save, ensure, Profile, recorded
from fl2serve_client.stream import read_stream
from routing_trial import PROMPTS, schedule, BUDGET


def capture(home, dest):
    pro = Profile.load(home / "profile", (home / "trusted.sha256").read_text().strip())
    ledger = {}
    rows = []
    plan = read(home / "load/plan.json")
    ensure(
        plan["prompts"] == PROMPTS
        and plan["budget"] == BUDGET
        and plan["sample_rate"] == 1,
        "unexpected trial",
    )
    for w, plan_rows in enumerate(schedule()):
        wave = read(home / "load" / f"wave-{w:02}.json")
        ensure(len(plan_rows) == len(wave), "missing wave rows")
        for r, (i, role) in zip(wave, plan_rows):
            ensure(r["wave"] == w and r["i"] == i, "schedule")
            r["role"] = role
            rows.append(r)
            if r["state"] != "ok":
                continue
            req = r["req"]
            file = req + ".json"
            a = read(home / "accepted" / file)
            label = read(home / "route" / file)
            ensure(
                (label["role"], label["id"], label["wave"], label["i"])
                == (role, req, w, i),
                "assigned route",
            )
            ensure(a["id"] == req and a["selected"] and req not in ledger, "sampling")
            r["selected_at"] = read(home / "selected" / file)["selected"]
            ensure(r["selected_at"] >= a["received"] == r["signed_at"], "order")
            f = home / "records" / a["folder"]
            stage = recorded(pro, f)
            receipt = stage.receipt
            body = read(f / "request.body")
            ensure(
                body["messages"] == [dict(role="user", content=PROMPTS[i])]
                and body["temperature"] == 0
                and body["max_tokens"] == BUDGET,
                "prompt",
            )
            stream = (f / "stream.sse").read_bytes()
            text = read_stream(stream).text
            ensure(
                hashlib.sha256(text.encode()).hexdigest() == r["output_sha256"]
                and bool(text.strip()) == r["nonblank"],
                "SDK output",
            )
            ensure(
                receipt["req_id"] == req
                and receipt["reply_len"] == r["tokens"]
                and receipt["prompt_len"] == r["prompt"],
                "signed record",
            )
            r["reasoning"] = receipt["think_len"]
            r["finish"] = receipt["finish_reason"]
            if role == "3B":
                ensure(label["normalized_tokens"] == r["tokens"], "normalization")
                r["raw_tokens"] = label["raw_tokens"]
                r["has_separator"] = label["has_separator"]
            if (home / "pending" / file).exists():
                job = read(home / "pending" / file)
                ensure(job["mode"] == "prefill" and job["id"] == req, "search")
                r["nominated"] = job["choice"]
                r["prefill_s"] = job["ready"] - job["started"]
            else:
                r["declined"] = read(home / "declined" / file)["reason"]
            ledger[req] = dict(
                id=req,
                asked=read(f / "asked.json"),
                body=(f / "request.body").read_text(),
                stream=stream.decode(),
            )
    ensure(
        len(rows) == 80
        and set(ledger) == {p.stem for p in (home / "accepted").glob("*.json")},
        "roster mismatch",
    )
    save(dest / "records.json", ledger)
    save(dest / "routing.json", dict(plan=plan, rows=rows))
    for file in dest.glob("*.json"):
        for k in ["provider.key", "adapter.key"]:
            ensure((home / k).read_bytes() not in file.read_bytes(), "private key")
    print(len(ledger), "signed routing records", flush=True)


def export(home, dest):
    times = []
    for b in sorted((home / "batches").iterdir()):
        ensure((b / "verified.json").exists(), "unverified batch")
        times.append(timing(b))
        for name in [
            "views.json",
            "hidden.plonk",
            "fl2/proof",
            "fl2/layout",
            *(
                f"fl2/keep/{x}.{ext}"
                for x in ("weights", "safeguard")
                for ext in ("proof", "names")
            ),
        ]:
            f = b / "public" / name
            if name == "fl2/layout" and not f.exists():
                continue
            ensure(f.is_file() and not f.is_symlink(), "expected public export")
            to = dest / b.name / name
            to.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(f, to)
    save(dest / "times.json", times)
    print(len(times), "verified batches", flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("home", type=Path)
    p.add_argument("dest", type=Path)
    p.add_argument("--capture", action="store_true")
    args = p.parse_args()
    args.dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    shutil.copyfile(args.home / "profile/profile.json", args.dest / "profile.json")
    if args.capture:
        capture(args.home, args.dest)
    else:
        export(args.home, args.dest)
