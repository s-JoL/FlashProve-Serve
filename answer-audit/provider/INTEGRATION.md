# FlashProve Serve · vLLM Integration Guide

Serve a normal Chat Completions request, return a signed receipt, then prove a sample chosen on the customer's machine. The customer can also request a proof for one earlier response. The provider must participate. A customer cannot add this to an arbitrary API after the fact.

## Where each process runs

```text
existing OpenAI SDK → customer adapter (127.0.0.1:8181) → provider gateway → private vLLM
                        ├ local SQLite + records             ├ receipt signer + retained tokens
                        └ native verification ← bundles ←───┴ FL2 + HiddenZK proving pool
```

Keep production vLLM on its own inference hosts. Run the gateway and proving pool on a separate provider host with an authenticated private connection to vLLM. The example assumes a private tunnel to vLLM at 127.0.0.1:8000. It keeps the gateway private too. Expose neither port to the public. This guide covers a single-account deployment.

## Provider setup

Use the full DeepSeek-R1-Distill-Llama-8B BF16 model. The gateway needs the model's matching tokenizer and template. Use the gateway, sampler, client and engine from the same source revision, with the token mapping described below. The gateway gives each independent request its own chat id so a nesting-capable prover cannot merge separate customers' prompts into one chat. Use this archive in a fresh environment. Do not combine its wheel with a different install of fl2serve-client, fl2serve-gateway or fl2-noise.

1. On the inference host, install the sampler in the **vLLM environment**. Keep the service's ordinary production launch flags and add the flags below on a dedicated replica. The sampler operates on requests carrying FL2 parameters. A service with no logits processor cannot serve this profile's nonzero temperatures.

```bash
python -m pip install ./gateway/vllm_noise
export FL2_SWAP=2822,3775
vllm serve "$MODEL" --host 127.0.0.1 --port 8000 --served-model-name ds-r1-8b \
  --dtype bfloat16 --generation-config vllm --enable-prompt-tokens-details \
  --logits-processors fl2_noise.processor:FL2Sampler
```

2. On the proof host, use a prepared FlashProve Serve installation. This requires a committed site matching the actual model, its public verifier kit, the GPU prover, SP1 artifacts, the pinned HiddenZK guest and both verifiers. The integration archive does not contain weights, proving keys, site state, CUDA builds or credentials. The layout below follows `engine/live/live.sh`. The FL2 site must support 16 batch slots and up to 996 tokens per slot. The example template passes `--without-ecc` for the experimental GPU. Review that option for your hardware.

```bash
set -eu
umask 077
export BASE=/srv/flashprove-serve
export FP_BASE="$BASE" LIVE="$BASE/service" SYSTEM=/private/provider/instruction.txt
export PORT=8122 ID=deepseek-r1-distill-llama-8b@provider1
export XDG_STATE_HOME="$BASE/state" TMPDIR="$BASE/tmp"
export PYTHONPATH="$PWD/gateway:$PWD/client:$PWD/gateway/vllm_noise"
export RAYON_NUM_THREADS=32 GOMAXPROCS=32
PY="$BASE/vllm-uv/bin/python"
"$PY" -m pip install dist/*.whl nvidia-ml-py
P="$LIVE/private/online"
# If the private upstream requires authentication, supply VLLM_API_KEY via your secret manager.
"$BASE/vllm-uv/bin/flashprove-serve" preflight --vllm http://127.0.0.1:8000
bash engine/live/live.sh online pin
"$BASE/vllm-uv/bin/flashprove-serve" configure --template "$P/gateway.toml" --config "$P/provider.toml" \
  --lock "$BASE/locks/gpu.lock" --vllm http://127.0.0.1:8000
"$PY" -m fl2serve profile "$P/provider.toml" | head -c -1 | sha256sum
"$BASE/vllm-uv/bin/flashprove-serve" start --config "$P/provider.toml"
```

Use the original weights at `$BASE/models/DeepSeek-R1-Distill-Llama-8B`. The pin step runs `engine/numbered.py`. Check that `$LIVE/online/swap` reads `2822,3775` and the generated model directory contains `numbers.json`. The gateway and sampler translate between these IDs and the original checkpoint. The proof command must have `--numbered`. Give the client only `tokenizer.json` and `tokenizer_config.json` copied from `$LIVE/online/model`, dereferencing links. Never distribute the directory itself. The SHA-256 of the new `tokenizer.json` must be `7d2e3d8f7aec4b3f7d8ef32d819adae213474f27087c534d18b324c0fd59a658`. Re-pin the profile before collecting new traffic.

Run pin and configure once for a fresh directory. Use only the last line to restart with the same environment. The operator checks a malformed temperature and 32 public test tokens using the sampler's reference rule before serving. This catches common setup errors. It does not establish the identity of the weights. Provision the final profile digest, public kit from `$LIVE/online/pins/kit`, model identity and gateway credential from `$P/gateway.token` separately to the customer. Confirm the expected weight and safeguard commitments independently. Keep the provider's signing key, private prompts, witnesses and generated config private.

The generated config takes the global RAM lock before the GPU lock for both FL2 and HiddenZK. Receipts and fetched bundles have 24-hour provider retention settings. The gateway's challenge budget is token based, with an 8,192-token burst allowance in this profile. Review this and the one-day retention window before offering a service.

## Customer setup

Use Python 3.12 with a dedicated environment. Set MODEL to a local folder with the numbered tokenizer.json and tokenizer_config.json. KIT must be the public FL2 verifier kit. Use absolute paths for VERIFIER and FL2HZ from build-verifiers.sh. Supply the independently received digest as `PIN`, the provider credential as `FL2SERVE_API_KEY`, and a private tunnel or HTTPS origin as `GATEWAY`. Use a local FL2 verifier built with public export support and the native `fl2hz` verifier. The client records raw prompts and replies locally. Use a private encrypted volume with space monitoring and your own deletion policy.

```bash
umask 077
python -m pip install dist/*.whl
mkdir -p private
fl2serve pin --url "$GATEWAY" --model "$MODEL" --fl2-key "$KIT" --sha256 "$PIN" private/profile
test -s private/local.token || openssl rand -hex 32 > private/local.token
export FL2SERVE_LOCAL_TOKEN="$(cat private/local.token)"
flashprove-serve client --gateway "$GATEWAY" --profile private/profile --pin "$PIN" \
  --state private/state --fl2 "$VERIFIER" --fl2hz "$FL2HZ" \
  --window 100 --draws 1 --allow-requested
```

Keep the same state across restarts. Changing the pin or draw policy requires a fresh directory. Leave out `--allow-requested` to disable customer-triggered extra proofs. The local adapter checks the signature, handshake, public input, reply and counts before returning a non-streaming response or the final SSE `[DONE]`. Treat earlier deltas as provisional. The model and proof may be offline even if the local ledger responds.

```python
from openai import OpenAI
import os

sdk = OpenAI(base_url="http://127.0.0.1:8181/v1", api_key=os.environ["FL2SERVE_LOCAL_TOKEN"], max_retries=0)
answer = sdk.chat.completions.create(
    model="ds-r1-8b", messages=[{"role": "user", "content": "What is 17 + 25?"}],
    temperature=0.7, max_tokens=650,
)
print(answer.id, answer.choices[0].message.content, answer.usage)
```

Save `answer.id` as `ID` in a separate terminal with the same environment for a later audit. Each command below reads `FL2SERVE_LOCAL_TOKEN` (legacy `PILOT_TOKEN` is also accepted). An explicit audit can consume provider compute and budget.

```bash
flashprove-serve query --id "$ID"
flashprove-serve query --id "$ID" --audit --wait 3600
flashprove-serve export --profile private/profile --state private/state \
  --fl2 "$VERIFIER" --fl2hz "$FL2HZ" "$ID" private/request.zip
unzip -q private/request.zip -d private/recheck
fl2serve verify --profile private/recheck/profile --profile-sha256 "$PIN" \
  --fl2-verifier "$VERIFIER" --fl2hz "$FL2HZ" private/recheck/record private/recheck/bundle
```

Use `--receipt-only` to export signed evidence before a proof exists. The archive includes the customer's original request and visible stream. Treat it as private. The separate trusted digest matters because a digest in the archive alone cannot authenticate the operator.

## Operations

All local API routes require the local bearer credential. The console assets are public on loopback. Use `/v1/audits` for the signed, pending, verified and failed totals. Use `GET /v1/receipts/{id}` and `POST /v1/receipts/{id}/audit` to inspect and request a proof. Repeating a targeted request returns its existing job. The adapter permits one pending targeted request. Random sampling continues independently. Use `GET /v1/usage.csv` and `POST /v1/reconcile` with the external CSV body to check an invoice against the ledger. Both accept `?cohort=1` for a closed sample window. The finding field `evidence` distinguishes signature-only checks from proofs. The cache count is always just a provider claim.

* A complete window includes successful signed requests in local completion order. Sampling uses the OS random source without replacement. The transaction persists the exact draw and a digest of the roster before contacting the provider. This is a private client decision, with no publicly verifiable randomness claim.
* The adapter never substitutes a new receipt for a failed selection. Unfinished windows stay open across restarts. A slow account may need a targeted audit before provider retention expires. The sample rate counts requests, so token coverage varies. A refused challenge can leave a selected request unresolved.
* `SIGNED` means a valid receipt. `VERIFIED` in an audit requires real-key FL2 and any required HiddenZK checks. A nonzero score can pass. This is a model-consistency and count check, with no claim about answer correctness, exact execution, wall time or price. `REJECTED` and `FAULT_OR_UNSETTLED` stay separate. Never extrapolate five verdicts to the other 95.
* The supported surface is single-turn plain text Chat Completions with a fixed profile, temperatures 0, 0.7 or 1, and streaming or non-streaming output. The 996-token ceiling includes hidden system, prompt and reply. Tool calls, multimodal messages, customer isolation across tenants, automatic rotation, cluster failover and public ingress are outside the current scope.

## Reproducing the workload

Use a fresh state directory and `--window 100 --draws 5 --allow-requested`. Run `python pilot/canary.py prepare private/run --pin "$PIN"` before asking questions, then `python pilot/canary.py window private/run`. This sends 100 synthetic bilingual prompts in waves of eight via the original OpenAI SDK, disables automatic SDK retries, and makes an additional call after challenge acknowledgement. If individual attempts fail, the log keeps them and labels any fill-in calls. For the separate overlap diagnostic, issue `python pilot/canary.py overlap private/run` while the prover is running, then request that response's audit by ID. Use `python pilot/report.py private/state private/run report.json` after settlement. Inspect the provider time logs independently to distinguish queueing from active execution.

