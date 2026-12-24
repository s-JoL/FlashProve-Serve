#!/bin/bash
# Statistical zero-knowledge PLONK proofs of chats on the GPU node, one for each input, with version 1's prover, circuit
# files and runner. There, nested-guest, PINS.json and this file lie in one folder, and version 1's files in $SP1:
#
#     ./prove_chat.sh LABEL NAME=INPUT.hzin ...             # an input holds secrets: in /dev/shm, mode 0600
#     ./prove_chat.sh LABEL --fixture NAME=INPUT.hzin ...   # synthetic inputs, from any path
#
# Leaves run/LABEL/NAME/{plonk.bin,public_values.bin,receipt.json}. run_node.py waits for the card's lock and holds it, so
# don't call this under flock: it would wait for itself.
set -euo pipefail
cd "$(dirname "$0")"
SP1=${SP1:-/srv/flashprove-serve/sp1} LOCK=${LOCK:-/srv/flashprove-serve/locks/gpu.lock}
export PATH=${PROVER_BIN:-/usr/local/bin}:/usr/bin:/bin PYTHONPATH=$SP1/py
pin() { python3 -c 'import json, sys; print(json.load(open("PINS.json"))[sys.argv[1]])' "$1"; }
label=$1; shift
sha256sum --check --quiet <<< "$(pin guest_elf_sha256)  nested-guest"
sha256sum --check --quiet <<< "$(pin plonk_vk_sha256)  $SP1/plonk/v6.1.0/plonk_vk.bin"
mkdir -p tmp run
[ -e dist ] || ln -s "$SP1/dist" dist
# --threads sets RAYON_NUM_THREADS and GOMAXPROCS.
python3 -B "$SP1/run_node.py" --base . --params "$SP1/plonk/v6.1.0" --lock "$LOCK" --threads "${THREADS:-32}" \
  --elf nested-guest --key "$(pin program_key)" --label "$label" "$@"
python3 - run/"$label"/*/receipt.json <<'EOF'
import json, sys
for path in sys.argv[1:]:
    receipt = json.load(open(path))
    assert receipt["ok"] and receipt["statistical_zero_knowledge_log_lines"] == 1, f"{path}: no statistical zero-knowledge proof"
    print(path, receipt["total"])
EOF
