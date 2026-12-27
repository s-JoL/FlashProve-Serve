#!/bin/bash
# commit_site.sh [check]: the GPU steps of the site of DeepSeek-R1-Distill-Llama-8B on the proof host, by FL2's run/setup.py. A second call goes on behind
# the last step that ended. "check" only looks whether all is there.
#   TREE       FL2 with patches/flashprove2-v2, build/prove, build/dry and the clients' three programs
#   UNTIL      ends ahead of keep, index, unchecked, to1K.first, to4K.first, to8K.first or checked
#   WALK=1     also proves known batches by all routes and makes the second copy of the commitment (27 GB more)
# $OUT/gpu.jsonl has a line for each GPU command, $OUT/samples.jsonl the samples, $OUT/setup.log what run/setup.py says; SITE/private/log is the prover's.
set -euo pipefail
: "${TREE:?is the tree with the sm_120 port}"
export B=${B:-/srv/flashprove-serve}
HERE=$(dirname "$(realpath "$0")") R=${R:-$B/v2/r1}
KEY=${KEY:-$R/key} SITE=${SITE:-$R/site} OUT=${OUT:-$R/gpu} MODEL=${MODEL:-$B/models/DeepSeek-R1-Distill-Llama-8B}
METER=${METER:-$B/vllm-venv/bin/python} P=$SITE/private
export TREE KEY SITE MODEL R
. $B/v2/env.sh; . $HERE/words.sh
stop() { echo "STOP: $*" >&2; exit 1; }

# What must be there
[ ! -s $SITE/public/ids.json ] || { echo "All is done: $(cat $SITE/public/ids.json)"; exit; }
[ -e $P/done/programs ] || stop "$SITE has no programs. Run prepare.sh ahead first"
[ ! -e $P/HALTED ] || stop "$P/HALTED says: $(cat $P/HALTED). Find the cause, then remove that file"
for x in build/prove build/dry; do [ -x $TREE/$x ] || stop "$TREE/$x is missing"; done
for x in proved/out/fv client/target/release/road verifier/target/release/verifier; do [ -x $TREE/$x ] || stop "$TREE/$x is missing, so no batch could leave. Run ./build.sh proved road verifier there"; done
[ ! $TREE/build/dry -ot $TREE/build/prove ] || stop "build/dry is older than build/prove, and FL2 would build it for another card. Run make ARCH=120 build/dry in $TREE"
grep -q ^ALONE $TREE/run/long/setup.py || stop "$TREE lacks blackwell/0004-one-card-rooms, so run/setup.py asks for eight cards' disk"
[ -z "$(sed 1d /proc/swaps)" ] || stop "this machine has swap"
(cd $KEY/prover; sha256sum -c --quiet $HERE/key.sha256) || stop "$KEY isn't the key of this folder"
if [ "$(nvidia-smi --query-gpu=ecc.mode.current --format=csv,noheader)" != Enabled ]; then
  grep -q PROVE_WITHOUT_ECC $TREE/build/prove || stop "ECC is off, and $TREE/build/prove takes no such card. Build it with blackwell/0005-ecc-off"
  export PROVE_WITHOUT_ECC=1; echo "ECC is off: a fault of the card's memory can spoil a proof, so each one is checked, and the one-time ones are made twice"
fi
mkdir -p $OUT; exec 8> $OUT/lock; flock -n 8 || stop "another call of this script runs"
flock -n $P true || stop "a program of an earlier call still runs on $SITE"
echo "free: $(df -h --output=avail $SITE | tail -n 1 | tr -d ' ') of disk"
[ "${1:-}" != check ] || { echo "All is there."; exit; }

# A step that broke off leaves files that no one uses. The master of the commitment stays, if it was whole.
if [ -e $P/keep ] && [ ! -e $P/done/keep ]; then
  if [ -e $P/done/master ]; then find $P/keep -mindepth 1 -maxdepth 1 ! -name master -exec rm -rf {} +; else rm -rf $P/keep; fi
fi
for x in index unchecked kits kit to1K.first to4K.first to8K.first walked; do [ -e $P/done/$x ] || rm -rf ${P:?}/$x; done

if [ "${WALK:-}" = 1 ]; then ! grep -qs "left out" $P/done/walked || rm $P/done/walked
elif [ ! -e $P/done/walked ]; then echo "walked: left out by commit_site.sh" > $P/done/walked; fi

# Fits are for one build of the prover.
if [ $TREE/build/dry -nt $P/done/to1K.fitted ]; then
  rm -f $P/done/to?K.fitted $P/to?K.fitted $(find -L $P/programs -name "*.fit"); $HERE/prepare.sh ahead
fi

rm -f $SITE/STOP; [ -z "${UNTIL:-}" ] || echo $UNTIL > $SITE/STOP
export PATH=$B/v2/qknorm/venv/bin:$PATH HF_HUB_OFFLINE=1 OMP_NUM_THREADS=8 OPENBLAS_NUM_THREADS=8 RAYON_NUM_THREADS=32
cd $TREE; code=0; echo "== $(date '+%F %T') $TREE $(git rev-parse HEAD) $(sha256sum < build/prove | cut -c1-16)" | tee -a $OUT/setup.log
# run/setup.py keeps a context of its own on the card (642 MiB) from start to end, and run_node.py then takes no such card for a PLONK proof. So all of
# it runs under the card's lock, and turn.py's lock is one of this folder.
flock $B/locks/gpu.lock python -W ignore run/setup.py "${WORDS[@]}" --turn "$METER -W ignore $HERE/turn.py $OUT $OUT/turn.lock" 2>&1 | grep --line-buffered -v Landlock | tee -a $OUT/setup.log || code=$?
$METER - $OUT/gpu.jsonl <<'E2' || true
import json, sys
print(f"{'program':34}{'exit':>5}{'s':>8}{'GB of card':>12}{'GB of RAM':>11}{'W':>6}")
for x in map(json.loads, open(sys.argv[1])):
    name = x["program"] + " again" * x["second time"]
    if "vram" in x:
        print(f"{name:34}{x['exit']:5}{x['wall_s']:8.1f}{x['vram']['card, peak'] / 1e9:12.2f}{x['ram']['cgroup anon + shmem, peak'] / 1e9:11.2f}{x['mean_w']:6.0f}")
    else:
        print(f"{name:34}{x['exit']:5}{x['wall_s']:8.1f}")
E2
[ -s $SITE/public/ids.json ] && { echo "The site is committed:"; cat $SITE/public/ids.json; exit; }
[ -n "${UNTIL:-}" ] && tail -n 1 $OUT/setup.log | grep -q "STOP is there" && { echo "It ended ahead of $UNTIL."; exit; }
stop "run/setup.py ended with $code. $P/log and $OUT/setup.log say why; the next call goes on from there"
