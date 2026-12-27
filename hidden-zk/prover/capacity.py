"""Offline admission estimate for the measured HiddenZK configuration.

No mutation, cleanup or worker dispatch. Run with the site's RAM and GPU
reservations held, inference released, before promising audit capacity.
"""
import argparse
import hashlib
import json
from pathlib import Path

GIB = 2**30
TRACE = "7377a573659aab4466df57dfafd75fedbd4704e2c9b00a5cea1e4e83c4dce926"


def measured(path):
    raw=path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=TRACE:
        raise ValueError("Use the checked run ledger")
    rows=list(json.loads(raw)["rows"].values())
    successful=[x["increase_anon_shmem"] for x in rows if x["receipt"]]
    if len(successful)!=4 or len(rows)!=7:
        raise ValueError("incomplete set")
    # A fresh dispatch needs at least the observed increment, rounded up.
    return ((max(successful)+GIB-1)//GIB)*GIB


def estimate(anon,shmem,high,maximum,guard,increment,reserve):
    if (not all(type(x) is int and x>=0 for x in (anon,shmem,high,maximum,guard,increment,reserve))
            or min(increment,maximum,guard,high)==0):
        raise ValueError("invalid inputs")
    ceiling=min(high,maximum,guard)
    projected=anon+shmem+increment
    room=ceiling-projected-reserve
    return dict(admission="HOLD" if room<0 else "FITS_ESTIMATE",
                before_anon_shmem_bytes=anon+shmem,increment_bytes=increment,
                margin_bytes=reserve,projected_anon_shmem_bytes=projected,
                ceiling_bytes=ceiling,remaining_bytes=room,trace_sha256=TRACE,
                limits="A conservative screen on anon + shmem. Sampling can miss peaks. File cache, kernel memory, "
                "GPU use, worker failures and other cgroups are outside this estimate. No guarantee of completion.")


def read_group(root,increment,reserve):
    stat=dict(line.split() for line in (root/"memory.stat").read_text().splitlines())
    maximum=int((root/"memory.max").read_text())
    high=(root/"memory.high").read_text().strip()
    return estimate(int(stat["anon"]),int(stat["shmem"]),maximum if high=="max" else int(high),
                    maximum,112*GIB,increment,reserve)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("traces",type=Path)
    parser.add_argument("--margin-mib",type=int,default=4096,help="planning assumption above the rounded observed increase")
    args=parser.parse_args()
    result=read_group(Path("/sys/fs/cgroup"),measured(args.traces),args.margin_mib*2**20)
    print(json.dumps(result,indent=2))
    raise SystemExit(0 if result["admission"]=="FITS_ESTIMATE" else 3)
