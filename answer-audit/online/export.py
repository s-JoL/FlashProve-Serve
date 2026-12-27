"""Export verified examples to a *private* directory for the account owner to review.
A real customer's requests and visible content must never be published without permission.
"""

import os
import shutil
import sys
from pathlib import Path

from decision import Profile, ensure, read, recorded, save


def copy(home, dest):
    profile = Profile.load(
        home / "profile", (home / "trusted.sha256").read_text().strip()
    )
    dest.mkdir(mode=0o700)
    (dest / "pin").write_text(profile.sha256)
    for file in (home / "profile").rglob("*"):
        if file.is_file() and (
            file.name in ("profile.json", "tokenizer.json", "tokenizer_config.json")
            or file.parent.name == "kit"
        ):
            target = dest / "profile" / file.relative_to(home / "profile")
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(file, target)
    count = 0
    for batch in sorted((home / "batches").glob("*")):
        if (batch / "split.json").is_file():
            continue
        ensure((batch / "verified.json").exists(), "batch did not verify")
        ids = [e["id"] for e in read(batch / "jobs.json")]
        ensure(
            ids and set(ids) == {r["id"] for r in read(batch / "public/views.json")},
            "wrong roster",
        )
        out = dest / "batches" / batch.name
        save(out / "ids.json", ids)
        for f in [
            "views.json",
            "hidden.plonk",
            "fl2/layout",
            "fl2/proof",
            *(
                f"fl2/keep/{k}.{ext}"
                for k in ("weights", "safeguard")
                for ext in ("proof", "names")
            ),
        ]:
            old = batch / "public" / f
            if f == "fl2/layout" and not old.exists():
                continue
            new = out / "public" / f
            new.parent.mkdir(parents=True, exist_ok=True)
            ensure(not old.is_symlink(), "unexpected link")
            shutil.copyfile(old, new)
        for req in ids:
            meta = read(home / "accepted" / (req + ".json"))
            folder = home / "records" / meta["folder"]
            stage = recorded(profile, folder)
            ensure(stage.receipt["req_id"] == req, "wrong response")
            output = dest / "records" / req
            output.mkdir(parents=True)
            for f in ["asked.json", "request.body", "stream.sse"]:
                shutil.copyfile(folder / f, output / f)
            count += 1
    ensure(count > 0, "empty set")
    print(count, "verified records exported")


if __name__ == "__main__":
    os.umask(0o077)
    copy(Path(sys.argv[1]), Path(sys.argv[2]))
