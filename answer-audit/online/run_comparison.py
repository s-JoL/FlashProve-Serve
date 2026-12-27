"""Run a frozen cohort in a private directory. Never reissue a completion."""

import os
import time
import argparse
import subprocess
import sys
import math
from pathlib import Path
from decision import save, read, ensure, recorded, Profile
from comparison import requests_for


def plan(home, paired, limit=340):
    pro = Profile.load(home / "profile", (home / "trusted.sha256").read_text().strip())
    groups = []
    if paired:
        for p in sorted((home / "declined").glob("*.json")):
            a = read(home / "accepted" / p.name)
            ensure(
                (home / "selected" / p.name).is_file()
                and a["id"] == p.stem
                and not (home / "pending" / p.name).exists(),
                "bad decline",
            )
            s = recorded(pro, home / "records" / a["folder"])
            if s.tape.think_len > 0:
                groups.append(
                    (
                        (s.tape.length + 59) // 32,
                        dict(id=p.stem, choice=None, scopes=["whole"]),
                    )
                )
    for p in sorted((home / "pending").glob("*.json")):
        a = read(home / "accepted" / p.name)
        item = read(p)
        ensure(
            a["id"] == p.stem == item["id"] and (home / "selected" / p.name).is_file(),
            "not selected",
        )
        s = recorded(pro, home / "records" / a["folder"])
        t = s.tape
        ensure(s.receipt["req_id"] == p.stem, "wrong signed input")
        choice = item["choice"]
        scopes = requests_for(choice, paired)
        cost = sum(
            (n + 28 + 31) // 32
            for n in [
                t.length
                if not isinstance(x, list)
                else t.prompt_len + t.think_len + 2 + x[0]
                for x in scopes
            ]
        )
        groups.append((cost, dict(id=p.stem, choice=choice, scopes=scopes)))
    groups.sort(key=lambda z: -z[0])
    ensure(groups, "no input")
    count = math.ceil(sum(x for x, _ in groups) / limit)
    while True:
        bins = [[] for _ in range(count)]
        used = [0] * count
        for cost, x in groups:
            i = used.index(min(used))
            bins[i].append(x)
            used[i] += cost
        if max(used) <= limit + 10:
            break
        count += 1
    return bins, used


def execute(home, paired, limit):
    batches, used = plan(home, paired, limit)
    print("ROSTER", sum(map(len, batches)), used, flush=True)
    for i, group in enumerate(batches):
        b = home / "batches" / f"{i:02d}"
        if (b / "jobs.json").is_file():
            ensure(read(b / "jobs.json") == group, "changed tasks")
        else:
            save(b / "jobs.json", group)
    for i, g in enumerate(batches):
        b = home / "batches" / f"{i:02d}"
        if (b / "public").is_dir():
            continue
        print(
            "START",
            i,
            len(g),
            sum(len(x["scopes"]) for x in g),
            time.time(),
            flush=True,
        )
        with (b / "proof.log").open("ab") as log:
            subprocess.run(
                [sys.executable, "-u", Path(__file__).with_name("prove.py"), b],
                stdout=log,
                stderr=log,
                check=True,
            )
        save(b / "complete.json", dict(count=len(g), time=time.time()))
        print("PROVED", i, time.time(), flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("home", type=Path)
    p.add_argument(
        "--paired",
        action="store_true",
        help="Include all scopes for a new routing cohort",
    )
    p.add_argument("--limit", type=int, default=340)
    cfg = p.parse_args()
    execute(cfg.home.resolve(), cfg.paired, cfg.limit)
