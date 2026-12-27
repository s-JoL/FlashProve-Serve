#!/bin/sh
# prove_over_ssh.sh HOST COMMAND REQUESTS OUT [TIMES]: the gateway's `prove` when FL2's prover lives on another machine.
#
# COMMAND, on HOST, takes REQUESTS and OUT as prove_batch.py does. Its folder there is private and is erased when it ends.
# TIMES, a local folder, keeps a copy of times.json, which has no contents of any request; the gateway erases OUT.
set -eu
host=$1 command=$2 requests=$3 out=$4 times=${5:-}
mkdir -m 700 "$out"
ssh -o BatchMode=yes "$host" "set -e; umask 077; d=\$(mktemp -d); trap 'rm -rf \"\$d\"' EXIT; trap 'exit 1' HUP INT TERM
  cat > \"\$d/requests\"; $command \"\$d/requests\" \"\$d/out\" >&2; tar -C \"\$d/out\" -cf - ." < "$requests" > "$out/.tar"
tar -C "$out" -xf "$out/.tar"
rm "$out/.tar"
[ -z "$times" ] || cp "$out/times.json" "$times/$(date -u +%Y%m%dT%H%M%SZ).fl2.json"
