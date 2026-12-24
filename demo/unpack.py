"""Extract a single record for the separately built native client, using only the standard library."""

import argparse
import hashlib
import json
import re
from pathlib import Path

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("case", help="1 through 6, long, dialog or history")
p.add_argument("out", type=Path)
args = p.parse_args()
src = Path(__file__).resolve().parent / "data"
index = (src / "cases.json").read_bytes()
if hashlib.sha256(index).hexdigest() != "46124d46059d92bd193dbb67674505ef40ab0a4f497a1dc1a6df62071ca35603":
    raise ValueError("index mismatch")
cases = json.loads(index)
if args.case in ("history", "dialog", "long"):
    chosen = [x for x in cases if x.get("group") == args.case]
    if len(chosen) != (1 if args.case == "long" else 4):
        raise ValueError("group unavailable")
elif args.case in tuple("123456"):
    chosen = [cases[int(args.case) - 1]]
else:
    p.error("Unknown case")
args.out.mkdir(parents=True, exist_ok=False)
for i, case in enumerate(chosen):
    for name, h in case["files"].items():
        if (
            not re.fullmatch("[a-f0-9]{64}", h)
            or not re.fullmatch("[A-Za-z0-9_./-]+", name)
            or ".." in name
            or name.startswith("/")
        ):
            raise ValueError("unexpected name")
        b = (src / (h + ".bin")).read_bytes()
        if hashlib.sha256(b).hexdigest() != h:
            raise ValueError("file mismatch")
        if len(chosen) > 1:
            if name.startswith("record/"):
                name = f"records/{i:02d}/" + name[7:]
            elif name.startswith("bundle/"):
                name = f"records/{i:02d}/audit/one/" + name[7:]
            elif name == "external.json":
                name = "pins/fl2.json"
            elif name == "bill.json":
                name = f"bill-{i:02d}.json"
        out = args.out / name
        out.parent.mkdir(exist_ok=True, parents=True)
        if out.exists() and out.read_bytes() != b:
            raise ValueError("conflicting evidence")
        out.write_bytes(b)
    print(case["id"], "profile", case["pin"])
