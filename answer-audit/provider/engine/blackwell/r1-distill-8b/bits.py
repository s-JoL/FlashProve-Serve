"""The audit of a key, one JSON line for each program and each room: python bits.py FL2 KEY/prover, in FL2's environment.

FL2 prints single programs to one decimal, rounded. Here each figure has two decimals and is cut, never rounded up. "room" is what a client relies on:
the batch, its index and the one-time programs together, as plan.audit adds them up.
"""

import json
import sys
from math import log2
from pathlib import Path

sys.path[0] = sys.argv[1]
from plan.audit.report import apart, audit

key, cut = Path(sys.argv[2]), lambda bits: [int(x * 100) / 100 for x in bits]
shared = [key / x for x in ("ranges.jsonl", "ranges.jsonl.index", "0/guard.jsonl", "0/guard.jsonl.index", "0/link.jsonl", "0/guard-link.jsonl")]
rooms = {x.parent.name: [x, x.with_name("index.jsonl")] for x in sorted(key.glob("to*/proof.jsonl"))}
paths = shared + sum(rooms.values(), [])
results, found = {}, apart([(x,) for x in paths])()
for path, x in zip(paths, found):
    said = audit(path, results=(row := []), found=[x])
    results[path] = row and row[0][1:]
    print(json.dumps({"program": str(path.relative_to(key)), "bits a round, in all, without work": row and cut(row[0][1:]), "audit": said.partition(":")[0]}), flush=True)
for name, own in rooms.items():
    worst, *totals = zip(*(results[x] for x in own + shared))
    print(json.dumps({"room": name, "bits a round, in all, without work": cut([min(worst), *(-log2(sum(2**-x for x in total)) for total in totals)])}))
