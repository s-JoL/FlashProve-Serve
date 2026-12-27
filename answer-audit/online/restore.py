"""Rebuild a native verification archive for the released dataset."""

import argparse
import re
import shutil
from pathlib import Path
from fl2serve_client import Profile
from decision import ensure, read, recorded, save


def restore(out, pin):
    demo = Path(__file__).resolve().parents[1] / "demo"
    src = demo / "live/records"
    out.mkdir(mode=0o700)
    shutil.copytree(demo / "split/profile", out / "profile")
    shutil.copyfile(src / "profile.json", out / "profile/profile.json")
    profile = Profile.load(out / "profile", pin)
    data = read(src / "records.json")
    expected = set(read(src / "selection.json"))
    seen = set()
    ensure(len(data) == 256 and len(expected) == 60, "wrong cohort")
    for name in sorted(src.glob("batch-*")):
        views = read(name / "views.json")
        reqs = list(dict.fromkeys(view["id"] for view in views))
        for req in reqs:
            ensure(
                re.fullmatch("[a-f0-9]{32}", req)
                and req in expected - seen
                and req == data[req]["id"],
                "unexpected id",
            )
            seen.add(req)
            entry = data[req]
            folder = out / "records" / req
            save(folder / "asked.json", entry["asked"])
            (folder / "request.body").write_bytes(entry["body"].encode())
            (folder / "stream.sse").write_bytes(entry["stream"].encode())
            ensure(recorded(profile, folder).receipt["req_id"] == req, "wrong response")
        batch = out / "batches" / name.name
        save(batch / "ids.json", reqs)
        public = batch / "public"
        shutil.copytree(name / "fl2", public / "fl2")
        for field in ("hidden.plonk", "views.json"):
            shutil.copyfile(name / field, public / field)
    ensure(len(seen) == 58 and len(expected - seen) == 2, "unexpected coverage")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    p.add_argument("--pin", required=True)
    args = p.parse_args()
    restore(args.out, args.pin)
