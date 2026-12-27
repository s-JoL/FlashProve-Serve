"""The step "scored" of run/setup.py by itself, for a site that prepare.sh made: python score_ahead.py SITE CHECKPOINT SAFEGUARDS TURN...
run/setup.py takes it only when the disk has room for all commitments. Run it in the root of FL2 whose build/prove is for this card."""

import json
import re
import sys
import time
from pathlib import Path

sys.path[0] = "."
from run import member
from run.setup import header, read_model

site, checkpoint, guard, *turn = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), *sys.argv[4:]
private = site / "private"
assert (private / "done/bounded").exists() and not (private / "done/scored").exists()
frame, begun = read_model(private / "plans/record/record.json", False)["frame"], time.time()
clear = int(re.search(r", clear (\d+)", header(next(private.glob("p*s/0/guard.setup.jsonl")))["guards"])[1])
said = member.scored(frame, checkpoint, private / "converted", private / "weights", site / "text", None, private / "scored", turn, guard, clear)
(private / "done/scored").write_text(f"scored: {time.time() - begun:.0f} s, 0.0 GiB\n")
print(said)
