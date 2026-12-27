"""What clients pin of a site of FlashProve 2: python pins.py SITE OUT [--room NAME]. It needs no FL2 and no package.

    OUT/kit         the verifier's programs and seals, of one length key if the site has several; it goes beside profile.json
    OUT/fl2.json    [profile.fl2] of gateway.toml, or PINS.json of engine/nested/audit.py for receipts that are older than the key

A client takes one length key per profile, so a site with three rooms gets three of these. start_token and vocabulary are the key's own numbers: a key for
a class of models calls every model's start token by one number behind all vocabularies, and counts as many words as the largest has.
"""

import argparse
import hashlib
import json
import re
import shutil
from pathlib import Path

PROGRAMS = "proof", "ranges", "guard"  # the batch, and the commit proofs of the weights and of the safeguard
ENDINGS = "thin", "thin.late", "bound", "seal"  # as kit.py names them; the verifier finds bound beside the program


def key_digest(folder):
    """As client/fl2serve_client/profile.py computes it."""
    u32, files = lambda n: n.to_bytes(4, "little"), sorted(x for x in folder.iterdir() if x.is_file())
    parts = [b"fl2serve.fl2key".ljust(16, b"\0"), u32(len(files))]
    for path in files:
        parts += [u32(len(path.name)), path.name.encode(), hashlib.sha256(path.read_bytes()).digest()]
    return hashlib.blake2b(b"".join(parts)).hexdigest()[:64]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("site", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--room", default="")
    o = parser.parse_args()
    ids, chat = json.loads((o.site / "public/ids.json").read_text()), json.loads((o.site / "text/chat.json").read_text())
    source, kit = o.site / "private/kit", o.out / "kit"
    kit.mkdir(parents=True)
    for name in PROGRAMS:
        prefix = f"{o.room}." if o.room and (source / f"{o.room}.{name}.thin").exists() else ""  # A kit of several rooms has once what is the same in all.
        for ending in ENDINGS:
            own = source / f"{prefix}{name}.{ending}"
            if own.exists() or ending in ("thin", "seal"):
                shutil.copyfile(own, kit / f"{name}.{ending}")
    [vocabulary] = {int(x) for x in re.findall(r'"vocabulary": ?(\d+)', (kit / "proof.thin").read_text())}
    pins = {"key": "kit", "key_digest": key_digest(kit), "commitments": {stack: ids[stack] for stack in ("weights", "safeguard")}}
    pins |= {"toy": json.loads((o.site / "private/site.json").read_text())["toy"], "vocabulary": vocabulary}
    pins |= {"start_token": chat["start"]} if chat["start"] != chat["own_start"] else {}
    (o.out / "fl2.json").write_text(json.dumps(pins, indent=1) + "\n")
    print(json.dumps(pins, indent=1))


if __name__ == "__main__":
    main()
