# FlashProve Serve · Provider Toolkit

Give a customer a signed record of an OpenAI-compatible Chat Completions call. Let the customer select a response for proof after receiving the stream. The customer can check the visible tokens and private token counts against a pinned model profile without receiving the provider’s reasoning or system instruction.

**Start with [DEPLOY.md](DEPLOY.md) and [INTEGRATION.md](INTEGRATION.md)** for the provider and customer commands. A provider must opt in, retain the required private state and operate a proving service. This toolkit targets an isolated, single-account deployment.

## What installs

From the extracted source kit on macOS or Linux, use a new Python 3.12 environment.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install dist/*.whl
flashprove-serve --help
flashprove-serve client --help
fl2serve verify --help
```

The local wheel includes the provider gateway, sampler, customer adapter, receipt ledger and offline client. Install only the sampler on a separate vLLM replica using the instructions in the guide. This release ships as a local wheel. Pip resolves the ordinary Python dependencies from your package index. The private state directory must use mode 0700. The signed ledger and exported records contain customer text.

## Verify before running a service

The [answer audit](../online/README.md) uses the local wheel and a separate worker. For a native check, set UPSTREAM to a local FlashProve clone containing c0b901329435f3060a9b98720529ef1d5575ae69. The build script clones it into a new directory, applies the client patches and needs a Rust toolchain. From this directory run

```sh
bash build-verifiers.sh "$UPSTREAM" "$PWD/native"
python -B ../online/restore.py "$PWD/account" --pin df9ed4c141bab5da985b586a5e521d70ad68e3df07eb6d976e49330bb6f11a84
python -B ../online/verify.py "$PWD/account" --pin df9ed4c141bab5da985b586a5e521d70ad68e3df07eb6d976e49330bb6f11a84 \
  --fl2 "$PWD/native/verifier" --fl2hz "$PWD/native/fl2hz"
```

The native archive covers the 58 selected responses with a visible body. Use [the browser or Node](../demo/README.md) to check the entire signed population. For live traffic verify the profile independently.

## Operator prerequisites

The gateway expects an existing BF16 DeepSeek-R1-Distill-Llama-8B deployment with the bundled sampler on an isolated replica for nonzero temperatures. The proof host needs Linux, CUDA, FlashProve 2, a committed site for the exact weights and room, SP1 artifacts including the guest, and both native verifiers. Supply your own model, private system text, secrets, state volume and resource locks. Keep the public profile and client kit separate from all private service files.

The included engine scripts and patch sets document the research setup. The GPU path was tested on an RTX PRO 6000 with 96 GB VRAM using CUDA 12.8, CUTLASS 4.5.0 and g++ 13. The optional ECC switch requires an explicit PROVE_WITHOUT_ECC=1. Review the example's --without-ecc flag. The worker uses the same ECC setting. Require a clean verification result before acting on an audit.

## Token mapping and scope

The single-turn profile fits 996 tokens including private spans. The [experimental chat service](CHAT.md) uses its own profile. Use separate account directories for different configurations.

The proof vocabulary exchanges IDs 2822 and 3775. A wrong mapping can change text meaning even when the numbers pass. Pin the tokenizer digest and use the numbered assets, FL2_SWAP and --numbered as described in [the integration guide](INTEGRATION.md). Check the gateway, model, sampler, verifier and tokenizer together before admitting traffic.

## Source and tests

The Python package under flashprove_serve contains the adapter, provider setup, export and command dispatch. Rebuild the wheel with `python -m pip wheel --no-deps . -w /tmp/fps-wheel` in a fresh environment. To run the local adapter integration test after installing the wheel, install pytest and pytest-asyncio, then run the following from the kit root.

```sh
export R1_CHECKPOINT=/path/to/original/DeepSeek-R1-Distill-Llama-8B
PYTHONPATH="$PWD/gateway/tests" python -m pytest -c gateway/pyproject.toml -q pilot/test_pilot.py pilot/test_dialogue.py pilot/test_numbering.py
```

The tests exercise HTTP and the OpenAI SDK with a fixture upstream. The demo directory contains the real-model evidence. See [the protocol](hidden-zk/PROTOCOL.md) and [the native client](hidden-zk/verifier/README.md) for byte layouts and proof inputs.
