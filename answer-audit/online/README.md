# Audit one completion

For the two FL2 comparisons, full routing trial and direct vLLM baseline, use [the study guide](STUDIES.md).

This adapter supports a single user message, temperature zero and a pinned DeepSeek-R1-Distill-Llama-8B profile. It serves ordinary OpenAI SDK clients. A successful stream ends in a signed record. The local customer adapter selects accepted receipts, persists each draw and schedules checks in the background. A customer may also challenge an existing record. The demo runs both roles on one private host.

## Reproduce the released data

From the repository root use Node.js 24+ and Python 3.12. The first command runs the WebAssembly verifiers and checks the full dataset before computing statistics. It needs only the Python standard library.

```sh
python -B online/reproduce.py > metrics.json
node demo/live/controls.mjs
```

| Evidence | Scope |
|---|---|
| [Customer files](../demo/live/records/) | Signed requests and streams, profile, sample roster, public proofs and statement data. |
| [Measurements](measurements.json) | SDK schedule, per-call and wave clocks, candidate and intervention logs. |
| [Search comparison](search.json) | Serialized repeat of two search procedures on matching private inputs. |
| [Decisions](decisions.json) | Provider-side check outcomes. The script compares these to independent replay. |
| [Proof timing](timings.json) and [recovery](recovery.json) | Completed batches and the original capacity rejection. |

The sample, pre-edit digests, intervention labels and timing observations come from the operator. Their provenance requires trust. Check a different installation by pinning its own inputs. A fresh sample will not have this exact roster.

### Native cross-check

For independent CPU replay of the eligible subset, use the [native build instructions](../provider/README.md). In a new virtual environment run

```sh
python -m pip install provider/dist/*.whl pytest pytest-asyncio
python -B -m pytest -q online
pin=df9ed4c141bab5da985b586a5e521d70ad68e3df07eb6d976e49330bb6f11a84
python -B online/restore.py /tmp/serve-check --pin "$pin"
python -B online/verify.py /tmp/serve-check --pin "$pin" \
  --fl2 "$PWD/provider/native/verifier" --fl2hz "$PWD/provider/native/fl2hz" > native.json
python -B online/reproduce.py --native native.json > metrics.json
```

Choose a new, empty destination name. The example pin identifies the shipped experiment. A live client must authenticate its own pin externally. The native check covers only entries in the supplied proof archive. Compare its IDs with the selection log you retained.

## Connect the service

A fresh audit requires a provisioned Linux proof host with a committed 8B site, its kit, the numbered tokenizer, an SP1 proving installation, the nested guest, a compatible FlashProve 2 build and authenticated vLLM. The kit excludes weights, proving secrets and infrastructure. Read [the integration guide](../provider/INTEGRATION.md) and [trust assumptions](../SECURITY.md). This greedy path does not need a stochastic sampler.

Run vLLM with the original 8B checkpoint, a protected `VLLM_API_KEY` and the served model name `ds-r1-8b`. The experiment used vLLM 0.35.0 with `--dtype bfloat16 --generation-config vllm --enable-prompt-tokens-details --max-model-len 1024 --max-num-seqs 8 --max-num-batched-tokens 1024 --enforce-eager --attention-backend TRITON_ATTN`. Suppress request and output logs. Use loopback and authenticated forwarding between hosts.

From the source root set these variables in both gateway and worker shells. Substitute absolute paths. Every process sharing the proof GPU must share a lock directory. Keep account state outside any public tree.

```sh
umask 077
export PROVIDER="$PWD/provider" HOME_DIR=/srv/serve/account
export MODEL_DIR=/srv/serve/numbered PIN_DIR=/srv/serve/site-profile
export UPSTREAM=http://127.0.0.1:19281 UPSTREAM_KEY=/run/secrets/inference
export FL2=/srv/flashprove FL2_PY=/srv/flashprove-env/bin/python
export SITE=/srv/serve/site LOCKS=/srv/serve/locks
export FL2_VERIFIER=/opt/verify/verifier FL2HZ=/opt/verify/fl2hz
export SP1=/srv/sp1 NESTED=/srv/serve/nested PROVER_BIN=/opt/prover/bin
export RAYON_NUM_THREADS=32 GOMAXPROCS=32 OMP_NUM_THREADS=4
export SAMPLE_RATE=0.05 REFERENCE_MODE=prefill
mkdir -p "$LOCKS" "$HOME_DIR"
python -m pip install provider/dist/*.whl nvidia-ml-py
python -B online/live.py
```

Generate `MODEL_DIR` with `provider/engine/numbered.py CHECKPOINT SITE OUT`. Token IDs 2822 and 3775 exchange places. `PIN_DIR` contains the matching `profile.json` and `kit/`. Assemble `NESTED` with `PINS.json`, `prove_chat.sh` and `nested-guest` from [the guest project](../provider/hidden-zk/nested/). Follow the prepared site's environment for SP1 tools. Inspect the worker's explicit `--without-ecc` setting before use. The room supports up to 996 total tokens including hidden spans.

First start creates local credentials, profile and `trusted.sha256`. Review the printed digest, public key, template and commitments independently before admitting calls. Set `EXPECTED_PROFILE_SHA256` on subsequent starts. For a separate provider-internal replay replica use `REFERENCE_URL` and `REFERENCE_KEY_FILE` on loopback. Both endpoints see private model inputs.

Start `python -B online/worker.py` after the adapter prints `READY`. With separate inference and proof devices, keep this process running in the second shell. With one card, let selected searches finish and unload inference before starting the worker. Do not overlap the two on a GPU without capacity planning. A low-rate worker waits up to `LINGER_SECONDS` for a fuller batch. The default is three seconds. Audit deadlines must include queue and proof time.

### Customer

Export `OPENAI_BASE_URL=http://127.0.0.1:19284/v1` and `ADAPTER_KEY_FILE=$HOME_DIR/adapter.key` in the customer shell. Send one normal request.

```python
import os
from pathlib import Path
from openai import OpenAI

api = OpenAI(api_key=Path(os.environ["ADAPTER_KEY_FILE"]).read_text().strip())
reply = api.chat.completions.create(
    model="ds-r1-8b",
    temperature=0,
    max_tokens=640,
    messages=[{"role": "user", "content": "Name the capital of Italy. One word."}],
)
print(reply.choices[0].message.content, reply.id)
```

Automatic selection requires no application action. Set `SAMPLE_RATE=1` to select every accepted receipt. GET `/v1/answer-audits/{id}` with the same bearer credential to inspect a result. Remove the `chatcmpl-` prefix. POST there for an explicit, idempotent challenge. [one_call.py](one_call.py) challenges a single call and polls for up to 1,200 seconds.

| Status | Meaning |
|---|---|
| NOT_SAMPLED | No check requested. |
| PENDING | Selected and waiting. Enforce a deadline outside the worker. |
| EXACT | All ordinary visible tokens have a verified zero bound. |
| MISMATCH | A different token is certified at the same position. Only `alert=true` crosses the operational threshold. |
| UNRESOLVED | No assurance. Retain the reason and count this outcome. |

The status route is local convenience. For independent replay after draining the worker, run `python online/export.py "$HOME_DIR" /private/new-archive`. Use `verify.py` with the customer's own pin. This archive can contain other proved records from the account. Never distribute it as a per-request receipt. Stop by creating `stop` and `stop-worker` in the account directory. Remove the markers before resuming.

## Controlled experiment only

Use a fresh, isolated account. [lab.py](lab.py) substitutes for the live adapter and intentionally changes designated responses. Never use this router with customer traffic. Start a second authenticated vLLM server as `small` with [the 3B checkpoint](https://huggingface.co/suayptalha/DeepSeek-R1-Distill-Llama-3B) and the same test credential. Configure `SMALL_URL` and `SMALL_TOKENIZER`, the latter pointing to its tokenizer JSON. Set `ADAPTER_PORT=19284 CONTROL_PORT=19285 SAMPLED_PORT=19286 REFERENCE_MODE=prefill` in both shells and export them.

1. Run `python online/lab.py`. From the other shell run `python online/load_trial.py`. This makes one warmup and 32 waves of eight calls. Each wave allows the reference queue to drain.
2. Run `python online/compare_search.py` while both models are resident. Stop the lab and unload inference on the single-card path. Capture the dedicated test records with `python online/collect.py "$HOME_DIR" /private/experiment`.
3. Run `LINGER_SECONDS=0 python online/worker.py`. Once each selection has an outcome, stop the worker. Run the same capture command with `--results`, then export to a fresh private directory.
4. Keep a separate record of failures, retries and elapsed time. For the released study a 51-receipt placement attempt failed before proving. An operator resubmitted the same signed jobs in two smaller batches. The shipped worker reserves more room and splits only an explicit pre-proof capacity refusal. Its recovery path is unit tested. A fresh run can differ in timing, boundaries, prompts selected and outcomes.

`collect.py` is strictly for synthetic lab records. It reads intervention metadata alongside public records. Keep its outputs private until reviewed. The decision path never reads experimental ground truth.
