#!/bin/bash
# prepare.sh STEP...: what the site of DeepSeek-R1-Distill-Llama-8B needs ahead of its commitments, on the proof host. Only "convert" uses the card.
#   convert   the released weights as integers of the class, and their bounds          6 minutes, 21 GB of disk. CONVERTER is TREE without qknorm/0004
#   index     the key: three rooms, --unkept                                           33 to 50 GB of RAM, under ram.lock
#   ahead     run/setup.py --ahead: text, weights, programs, audits, a fit for each room
#   dry       what each program of the commitments takes on card, host and disk, one JSON line each (build/dry)
# TREE is FL2 with patches/flashprove2-v2, build/dry and verifier/.
set -euo pipefail
export B=${B:-/srv/flashprove-serve}
HERE=$(dirname "$(realpath "$0")") R=${R:-$B/v2/r1}
TREE=${TREE:-$R/fl2} KEY=${KEY:-$R/key} SITE=${SITE:-$R/site} MODEL=${MODEL:-$B/models/DeepSeek-R1-Distill-Llama-8B}
. $B/v2/env.sh
export PATH=$B/v2/qknorm/venv/bin:$PATH HF_HUB_OFFLINE=1 PYTHONPATH=$TREE OMP_NUM_THREADS=8 OPENBLAS_NUM_THREADS=8 RAYON_NUM_THREADS=12
mkdir -p $R/logs; cd $TREE

capped() {  # GB CPUS LOG COMMAND: beside no other large job
  flock $B/locks/ram.lock taskset -c $2 python $HERE/capped.py $1 $R/logs/$3 "${@:4}" || { tail -n 5 $R/logs/$3; exit 1; }
  grep -v Landlock $R/logs/$3 | tail -n 5; cat $R/logs/$3.peak
}

dry() {  # PROGRAM WEIGHTS
  local work; work=$(mktemp -d $R/dry.XXXX); mkdir $work/keep
  CARD_BYTES=1e13 PROVE_BESIDE=0 python - "$TREE/build/dry" "$SITE/private/programs/$1" "$2" "$work" "$1" ${ROOM:+--room $ROOM} <<'P'
import json, os, re, resource, subprocess, sys
prover, program, weights, work, name, *room = sys.argv[1:]
words = [prover, program, "/dev/null", "--weights", weights, "--keep", f"{work}/keep", *room, "--verbose", "--dry", f"{work}/taken"]
done = subprocess.run(words, cwd=work, capture_output=True, text=True, timeout=1500)
row = {"program": name, "exit": done.returncode, "own_gb": round(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * 1024 / 1e9, 2)}
if os.path.exists(f"{work}/taken"):
    taken = json.load(open(f"{work}/taken"))
    card, pinned = re.search(r"([\d.]+) GB on the first card.*?([\d.]+) GB pinned", done.stdout, re.S).groups()
    row |= {"card_gb": float(card), "pinned_gb": float(pinned), "saved_gb": round(taken["saved"] / 1e9, 2)}
else:
    row["why"] = done.stderr[-300:]
print(json.dumps(row), flush=True)
P
  rm -rf $work
}

for step in "$@"; do
  echo "== $step $(date +%T)"
  case $step in
    convert)
      cd ${CONVERTER:?is a copy of TREE behind: git apply -R 0004-factor-by-group.patch}
      PYTHONPATH=$CONVERTER flock $B/locks/gpu.lock python -W ignore run/convert.py other $MODEL $R/converted $R/class $R/text; cd $TREE
      python -W ignore -m functions.menu.member $R/class $R/converted $R/weights ;;
    index)
      CUDA_VISIBLE_DEVICES= PLANNERS=${PLANNERS:-2} OPENBLAS_NUM_THREADS=4 RAYON_NUM_THREADS=8 PATH=$B/v2/toolchain/venv/bin:$PATH \
        capped 65 0-15 index.log python run/index.py $HERE/dense-8b.model $HERE/dense-8b.constraints $HERE/onecard.par $KEY --unkept --prover ;;
    ahead)
      . $HERE/words.sh
      CUDA_VISIBLE_DEVICES= capped 60 0-11 ahead.log python -W ignore run/setup.py "${WORDS[@]}" --turn "flock $B/locks/gpu.lock" --ahead
      for x in $(find -L $SITE/private/programs/own -name "*.fit"); do
        python -c 'import json, sys
x = json.load(open(sys.argv[1]))
print(sys.argv[1].split("/")[-2], *(f"{key} {x[key] / 1e9:.2f}" for key in ("card", "arena", "weights", "pinned", "own")), "GB")' $x
      done ;;
    dry)
      export CUDA_VISIBLE_DEVICES= P=$SITE/private
      for x in master setup guard.master guard.setup ranges guard; do dry own/$x.jsonl $P/weights; done
      for x in to1K to4K to8K; do dry $x/index.setup.jsonl $P/programs/0; done
      for x in ranges 0/guard; do dry $x.jsonl.index.setup $P/programs/0; done ;;
    *) echo "no step $step"; exit 2 ;;
  esac
done
