#!/bin/bash
# Prepare a provider profile. Usage: live.sh LABEL pin
# SYSTEM points to a private file on the proof host.
set -eu
umask 077
export HERE=$(cd "$(dirname "$0")" && pwd) B=${FP_BASE:-/srv/flashprove-serve} L=$1 STEP=$2
case ${OF:=r1} in
r1) : "${LIVE:=$B/v2/live}" "${SITE:=$B/v2/r1/site}" "${ROOM:=to1K}" "${ID:=deepseek-r1-distill-llama-8b@2}"
  MODEL=$B/models/DeepSeek-R1-Distill-Llama-8B SERVED=ds-r1-8b UPSTREAM=8010 PORT=${PORT:-8120} ;;
qwen) : "${LIVE:=$B/v2/qlive}" "${SITE:=$B/v2/qwen/site36}" "${ROOM:=}" "${ID:=qwen3-4b@1}"
  MODEL=$LIVE/model SERVED=qwen3-4b UPSTREAM=8011 PORT=${PORT:-8121} ;;
*) echo "OF is r1 or qwen"; exit 2 ;;
esac
export LIVE SITE ROOM ID MODEL SERVED UPSTREAM PORT TREE=${TREE:-$B/v2/kern} TOKENS=${TOKENS:-996} PY=${SERVE_PY:-$B/vllm-uv/bin/python} FL2PY=${FL2PY:-$B/v2/qknorm/venv/bin/python}
export FL2HZ=${FL2HZ:-$B/v2/site/fl2hz} P=$LIVE/private/$L OUT=$LIVE/$L URL=http://127.0.0.1:$PORT
export FOLDER=$OUT/model FL2_SWAP=$(cat "$OUT/swap" 2> /dev/null || true)  # what ../numbered.py makes: a folder for gateway and client, and two tokens for vLLM
export PYTHONPATH=$HERE/../../gateway:$HERE/../../client TMPDIR=$B/tmp PYTHONDONTWRITEBYTECODE=1
export XDG_STATE_HOME=${XDG_STATE_HOME:-$B/v2/state}  # as at run/setup.py: FL2 proves no site that it hasn't begun under this account
say() { echo "$(date -u +%FT%TZ) $*" | tee -a "$OUT/steps.log"; }
sha() { sha256sum "$1" | cut -d' ' -f1; }
case $STEP in
pin)
  [ ! -e "$P" ] || { echo "$P is there already"; exit 1; }; [ ! -e "$OUT" ] || { echo "$OUT is there already"; exit 1; }; mkdir -p "$P" "$OUT" "$LIVE/base/logs"
  for x in locks models vllm-uv tmp; do ln -sfn "$B/$x" "$LIVE/base/$x"; done
  cp "$SYSTEM" "$P/system.txt"
  export FL2_SWAP=$("$PY" "$HERE/../numbered.py" "$MODEL" "$SITE" "$FOLDER"); echo "$FL2_SWAP" > "$OUT/swap"
  "$PY" "$HERE/../pins.py" "$SITE" "$OUT/pins" --room "$ROOM" > /dev/null
  "$PY" - <<'E2'
import json, os
from pathlib import Path
from string import Template
fl2 = json.loads(Path(os.environ["OUT"], "pins/fl2.json").read_text())
table = lambda x: "{ " + ", ".join(f"{k} = {json.dumps(v)}" for k, v in x.items()) + " }" if isinstance(x, dict) else json.dumps(x)
text = Template(Path(os.environ["HERE"], "gateway.toml").read_text()).substitute(os.environ)
Path(os.environ["P"], "gateway.toml").write_text(text + "[profile.fl2]\n" + "".join(f"{k} = {table(v)}\n" for k, v in fl2.items()))
E2
  "$PY" -m fl2serve profile "$P/gateway.toml" > "$P/profile.printed"
  head -c -1 "$P/profile.printed" > "$OUT/profile.json"        # print's newline is no part of it
  say "profile pinned: $(sha "$OUT/profile.json"), key of $(date -u -r "$SITE/public/ids.json" +%FT%TZ)" ;;
*) echo "Usage: live.sh LABEL pin" >&2; exit 2 ;;
esac
