#!/bin/bash
# Run inside the inference host's dedicated folder with a private vllm.token.
set -euo pipefail
umask 077
: "${MODEL:=$PWD/model}" "${VENV:=$PWD/env}" "${INFER_PORT:=18911}"
export VLLM_NO_USAGE_STATS=1 HF_HUB_OFFLINE=1 OMP_NUM_THREADS=4
export VLLM_API_KEY="$(cat vllm.token)"
test "${#VLLM_API_KEY}" -ge 32
export PATH="$VENV/bin:$PATH"
export FL2_SWAP=2822,3775
exec 9>>inference.lock
flock -n 9
if [ -e model.sha256 ]; then (cd "$MODEL"; sha256sum --check "$OLDPWD/model.sha256"); fi
nvidia-smi --query-gpu=name,memory.free --format=csv
printf '%s\n' "$$" >inference.pid
args=(--host 127.0.0.1 --port "$INFER_PORT" --served-model-name ds-r1-8b
    --dtype bfloat16 --generation-config vllm --enable-prompt-tokens-details
    --max-model-len "${MAX_MODEL_LEN:-1024}" --max-num-seqs "${SEQS:-4}"
    --max-num-batched-tokens 1024 --enforce-eager --attention-backend TRITON_ATTN
    --gpu-memory-utilization "${GPU_FRACTION:-0.83}" --cpu-offload-gb "${OFFLOAD_GB:-4}"
    --disable-uvicorn-access-log --disable-log-requests --disable-log-outputs)
case "${1:-serve}" in
  serve) args+=(--logits-processors fl2_noise.processor:FL2Sampler);;
  baseline) unset FL2_SWAP;;
  *) exit 2;;
esac
exec "$VENV/bin/vllm" serve "$MODEL" "${args[@]}"
