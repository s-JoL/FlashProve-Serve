"""Customer-side native proof replay for the two comparisons. No labels are used."""

import argparse
import hashlib
import json
import os
import re
import shutil
import tempfile
import time
from pathlib import Path
from collections import defaultdict
from comparison import construct
from decision import Profile, GUEST, recorded, read, save, ensure
from verify import Audit, Record, native, check_slot, public_values


def verify_batch(profile, folder, records, fl2, hz):
    tools = native(fl2, hz)
    entries = read(folder / "views.json")
    ensure(
        0 < len(entries) <= 512 and len({e["number"] for e in entries}) == len(entries),
        "slot count",
    )
    digests = []
    by_id = defaultdict(list)
    stages = {}
    for e in entries:
        k = e["id"]
        ensure(re.fullmatch("[a-f0-9]{32}", k) and k in records, "unrecognized input")
        ensure(
            type(e["number"]) is int
            and 0 <= e["number"] < 512
            and re.fullmatch("[a-f0-9]{64}", e["lid"]),
            "bad location",
        )
        ensure(
            len(e["score"]) == 3 and all(type(x) is int and x >= 0 for x in e["score"]),
            "unrecognized score",
        )
        if k not in stages:
            record = Record(records[k])
            stage = recorded(profile, record.folder)
            ensure(stage.receipt["req_id"] == k, "substituted receipt")
            audit = Audit(profile, record, folder, tools)
            stages[k] = audit, audit._in_the_keys_numbers(stage)
        digests.append(check_slot(folder, tools, stages[k], e, make=construct))
        by_id[k].append([e["choice"], e["score"]])
    tools.hidden_zk._verify(folder / "hidden.plonk", public_values(digests), GUEST)
    return dict(by_id)


def on_host(home):
    profile = Profile.load(
        home / "profile", (home / "trusted.sha256").read_text().strip()
    )
    seen = set()
    for b in sorted((home / "batches").iterdir()):
        jobs = read(b / "jobs.json")
        if not (b / "public").is_dir():
            continue
        paths = {
            e["id"]: home
            / "records"
            / read(home / "accepted" / (e["id"] + ".json"))["folder"]
            for e in jobs
        }
        ensure(
            len(paths) == len(jobs) and not seen.intersection(paths),
            "duplicate receipt",
        )
        seen.update(paths)
        if (b / "verified.json").exists():
            continue
        output = verify_batch(
            profile,
            b / "public",
            paths,
            os.environ["FL2_VERIFIER"],
            os.environ["FL2HZ"],
        )
        ensure(
            {k: [x[0] for x in v] for k, v in output.items()}
            == {e["id"]: e["scopes"] for e in jobs},
            "wrong claims",
        )
        save(b / "verified.json", dict(count=len(output), time=time.time()))
        print("VERIFIED", b.name, len(output), flush=True)


def replay(root, fl2, hz):
    study = root / "demo/comparison"
    digest = hashlib.sha256((study / "index.json").read_bytes()).hexdigest()
    ensure(
        (study / "integrity.mjs").read_text().strip()
        == f'export const INDEX="{digest}";',
        "comparison index",
    )
    index = read(study / "index.json")
    ensure(set(index) == {"matched", "routing"}, "missing study")
    out = {}
    for name, section in index.items():
        base = study / name
        src = (
            base if name == "routing" else root / "demo/live/records"
        ) / "records.json"
        ensure(
            hashlib.sha256(src.read_bytes()).hexdigest() == section["records"],
            "receipt index",
        )
        records = read(src)
        out[name] = {}
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            shutil.copytree(root / "demo/split/profile", home / "profile")
            shutil.copyfile(base / "profile.json", home / "profile/profile.json")
            profile = Profile.load(home / "profile", section["pin"])
            paths = {}
            for k, record in records.items():
                ensure(
                    re.fullmatch(r"[0-9a-f]{32}", k) and record["id"] == k,
                    "wrong record ID",
                )
                path = home / "records" / k
                save(path / "asked.json", record["asked"])
                (path / "stream.sse").write_bytes(record["stream"].encode())
                (path / "request.body").write_bytes(record["body"].encode())
                ensure(
                    recorded(profile, path).receipt["req_id"] == k,
                    "invalid signed record",
                )
                paths[k] = path
            for batch, size in section["batches"].items():
                ensure(re.fullmatch(r"\d{2}", batch), "bad batch ID")
                data = verify_batch(profile, base / batch, paths, fl2, hz)
                ensure(
                    not out[name].keys() & data.keys()
                    and sum(map(len, data.values())) == size,
                    "overlap or omissions",
                )
                out[name].update(data)
            ensure(len(out[name]) == section["receipts"], "wrong number of receipts")
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--host", type=Path, help="private experiment home, for operators only"
    )
    p.add_argument("--fl2", default="verifier")
    p.add_argument("--fl2hz", default="fl2hz")
    a = p.parse_args()
    if a.host:
        on_host(a.host)
    else:
        print(
            json.dumps(
                replay(Path(__file__).resolve().parents[1], a.fl2, a.fl2hz),
                sort_keys=True,
            )
        )
