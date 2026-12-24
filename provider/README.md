# FlashProve Serve · vLLM developer preview

Give a customer a signed record of an OpenAI-compatible Chat Completions call. Let the customer select a response for proof after receiving the stream. The customer can check the visible tokens and private token counts against a pinned model profile without receiving the provider’s reasoning or system instruction.

**Start with [DEPLOY.md](DEPLOY.md) and [INTEGRATION.md](INTEGRATION.md)** for the provider and customer commands. A provider must opt in, retain the required private state and operate a proving service. This package targets a private, single-account canary.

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

The local wheel includes the provider gateway, sampler, customer adapter, receipt ledger and offline client. Install only the sampler on a separate vLLM replica using the instructions in the guide. This preview ships as a local wheel. Pip resolves the ordinary Python dependencies from your package index. The private state directory must use mode 0700. The signed ledger and exported records contain customer text.

## Verify before running a service

Set REPLAY to the absolute path of the sibling demo directory. Set UPSTREAM to a local clone of FlashProve containing c0b901329435f3060a9b98720529ef1d5575ae69. A Rust toolchain, build tools, Git, network access for missing dependencies and a fresh build directory are required. The script makes a separate clone and applies the two client export patches there.

```sh
bash build-verifiers.sh "$UPSTREAM" "$PWD/native"
python "$REPLAY/unpack.py" 1 "$PWD/first"
fl2serve verify --profile first/profile \
  --profile-sha256 b3231b55aec0d10ce9652cde0a2977a956793aa5015d1b473ea881fbaae0db05 \
  --fl2-verifier "$PWD/native/verifier" --fl2hz "$PWD/native/fl2hz" first/record first/bundle
```

Expect VERIFIED, toy_key false, score [1708, 0, 1] and 247 hidden reasoning tokens. This sample has an approximate whole-reply score. For your own traffic provision the model commitments, verifier kit and profile hash independently before the first call.

## Operator prerequisites

The gateway expects an existing BF16 DeepSeek-R1-Distill-Llama-8B deployment with the bundled sampler on an isolated replica for nonzero temperatures. The proof host needs Linux, CUDA, FlashProve 2, a committed site for the exact weights and room, SP1 artifacts including the guest, and both native verifiers. Supply your own model, private system text, secrets, state volume and resource locks. Keep the public profile and client kit separate from all private service files.

The included engine scripts and patch sets document the research setup. The GPU path was tested on an RTX PRO 6000 with 96 GB VRAM using CUDA 12.8, CUTLASS 4.5.0 and g++ 13. The optional ECC switch requires an explicit PROVE_WITHOUT_ECC=1. Review the example's --without-ecc flag. A race in the earlier port caused one batch in 46 to fail self-checks. After the fix, 40 delayed test batches passed. These observations cannot exclude other races. They assume a prepared host layout, including local environment files, and are not a one-command installation of the GPU prover. Use engine/live/live.sh to prepare a profile. Use a separate inference host to keep serving during a proof. The first 100-call trial stopped vLLM for GPU proving. The separate split-host experiment kept vLLM running.

## Scope and tokenizer requirements

For experimental whole-conversation audits see [CHAT.md](CHAT.md). The single-turn template allows 996 tokens including private spans. CHAT.md also covers the 8,162-token template. Keep the same profile and customer database across restarts. Use the separate chat experiments in the replay kit to study shared rows and longer contexts.

The original trial revision uses a vocabulary with two token IDs that differ from the proof key, 2822 and 3775. If either occurs anywhere, including a private span, this provider can decline to produce a proof. The customer must retain the failed selection as unresolved. See the first long-chat attempt in the replay kit. The included sampler, gateway and prover use the corrected numbering. Follow the instructions for FL2_SWAP, the new tokenizer and --numbered in INTEGRATION.md. The installer pins tokenizers 0.23.3 for the numbering script. The reference computation uses token IDs. A wrong mapping can change the meaning of text even if the numeric proof passes. The provider and both live customer adapters therefore require the reviewed tokenizer digest. Preserve old profiles for historical audits only. A different model or tokenizer requires separate review. Always test the tokenizer, sampler, model, client and proof together before admitting traffic to a new profile.

A receipt authenticates a provider claim. Successful audits establish consistency under the stated score and assumptions. Cached usage, the price charged, factual accuracy, actual execution hardware, hidden text quality and the 95 unaudited answers remain outside that claim. The single-card setup used an unkept key, with ECC disabled. No public multi-tenant or continuous availability guarantee is offered.

## Source and tests

The Python package under flashprove_serve contains the adapter, provider setup, export and command dispatch. Rebuild the wheel with `python -m pip wheel --no-deps . -w /tmp/fps-wheel` in a fresh environment. To run the local adapter integration test after installing the wheel, install pytest and pytest-asyncio, then run the following from the kit root.

```sh
export R1_CHECKPOINT=/path/to/original/DeepSeek-R1-Distill-Llama-8B
PYTHONPATH="$PWD/gateway/tests" python -m pytest -q pilot/test_pilot.py pilot/test_dialogue.py pilot/test_numbering.py
```

The tests exercise HTTP and the OpenAI SDK with a fixture upstream. The demo directory contains the real-model evidence. See [the protocol](hidden-zk/PROTOCOL.md) and [the native client](hidden-zk/verifier/README.md) for byte layouts and proof inputs.
