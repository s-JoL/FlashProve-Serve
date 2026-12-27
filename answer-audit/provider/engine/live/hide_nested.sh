#!/bin/bash
# The gateway's hide_nested on the GPU node: hide_nested.sh INPUT PROOF KEY, one round by hidden-zk/nested/prove_chat.sh, which takes the card's lock itself.
set -euo pipefail
export PATH=${PROVER_BIN:-/usr/local/bin}:/usr/bin:/bin
umask 077
H=${H:-/srv/flashprove-serve/v2/hiddenzk}
[ "$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["program_key"])' "$H/PINS.json")" = "$3" ]
d=$(mktemp -d /dev/shm/long.XXXXXX); trap 'rm -rf "$d"' EXIT  # the input holds what the proof hides: in memory only
trap 'exit 1' HUP INT TERM
cp "$1" "$d/round.hzin"; chmod 600 "$d/round.hzin"
label=long-$(date -u +%Y%m%dT%H%M%SZ)
THREADS=${THREADS:-32} "$H/prove_chat.sh" "$label" round="$d/round.hzin"
cp "$H/run/$label/round/plonk.bin" "$2"
