#!/bin/bash
# Run from inside the unpacked kit on a prepared FL2 host.
set -euo pipefail
umask 077
: "${FP_BASE:?}" "${LIVE:?}" "${SERVE_PY:?}" "${PORT:=18913}" "${INFER_PORT:=18911}"
export FP_BASE LIVE PORT SERVE_PY
export TMPDIR="$FP_BASE/tmp" XDG_STATE_HOME="$FP_BASE/v2/state"
export RAYON_NUM_THREADS=32 GOMAXPROCS=32 PYTHONDONTWRITEBYTECODE=1
export PATH="$(dirname "$SERVE_PY"):${PROVER_BIN:-/usr/local/bin}:/usr/local/cuda/bin:$PATH"
P="$LIVE/private/online"
export VLLM_API_KEY="$(cat "$LIVE/vllm.token")"
test "${#VLLM_API_KEY}" -ge 32
export ID=deepseek-r1-distill-llama-8b@split1
cmd="$(dirname "$SERVE_PY")/flashprove-serve"
case "$1" in
  pin)
    : "${SYSTEM:?}"
    "$SERVE_PY" engine/measure.py --help -- >/dev/null
    "$SERVE_PY" -c "import pynvml"
    bash engine/live/live.sh online pin
    "$cmd" configure --template "$P/gateway.toml" --config "$P/provider.toml" --port "$PORT" \
      --lock "$FP_BASE/locks/gpu.lock" --vllm "http://127.0.0.1:$INFER_PORT"
    "$SERVE_PY" -m fl2serve profile "$P/provider.toml" | head -c -1 > "$LIVE/customer-profile.json"
    sha256sum "$LIVE/customer-profile.json"
    ;;
  start)
    exec 9>>"$LIVE/gateway.lock"
    flock -n 9
    printf '%s\n' "$$" > "$LIVE/gateway.pid"
    exec "$cmd" start --config "$P/provider.toml";;
  *) exit 2;;
esac
