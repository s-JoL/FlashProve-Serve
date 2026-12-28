# Adapt FlashProve 2 for serving and verification

The [customer workflow](../../client/README.md) stays the same when the provider changes models. These patches address integration and verification requirements of the underlying engine. See the [tested configurations](../../docs/EVIDENCE.md#model-adaptation).

These patches target [FlashProve 2 version 0.20.0](https://github.com/anthropics/FlashProve/tree/c0b901329435f3060a9b98720529ef1d5575ae69). Start at the FlashProve-Serve repository root. Set `UPSTREAM` to a clean checkout and `PATCHED` to a separate copy at the same revision. The commands below check all three patches before applying them to the second copy.

```sh
UPSTREAM="/path/to/clean/FlashProve"
PATCHED="/path/to/patched/FlashProve"
git -C "$PATCHED" apply --check "$PWD"/patches/flashprove2/000*.patch
git -C "$PATCHED" apply "$PWD"/patches/flashprove2/000*.patch
```

For the [toy CPU audit](../../hidden-zk/e2e/README.md) you only need patch 0002. In both commands above, replace `000*.patch` with `0002-export-client-equation-inputs.patch`.

| Patch | Who needs it | What it changes |
|-|-|-|
| `0001-open-reasoning-models` | an operator who makes a key | `start.py member` takes `qwen2` and `qwen3`, `max_window_layers`, `unsloth_fixed` and `use_mrope: false`; `tests/families.py` tests the two types |
| `0002-export-client-equation-inputs` | clients of hidden requests, the provider's audit worker | the verifier's option `--export-client-inputs FILE` writes the public values of the client's equation, after a YES only |
| `0003-verifier-in-webassembly` | a client in a browser | the direct verifier compiles for WebAssembly, and FlashProve 2's own `proved/web/run.mjs` runs it |

The patches leave the circuits, prover, listed keys and Lean files unchanged. Rebuilding the verifier with patch 0002 or 0003 produces a different binary from the one in the upstream `SUMS` file.

## What the converter checks

A `FITS` result from `start.py member` means the model’s dimensions, vocabulary and chat format pass the converter’s initial checks. The operator still needs a compatible key. [Two models require alternative chat templates](templates/). SmolLM3 inserts the current date. Phi-4-reasoning adds 233 tokens where the filler allows 36. The gateway can instead supply that text as a private system prompt.

## Check compatibility

Run the compatibility checker against the clean checkout. It works in a temporary clone. The output below goes to a new local report so that the published measurements stay intact.

```sh
python3 patches/flashprove2/verify_patches.py --fl2 "$UPSTREAM" --host "$(hostname)" --out /tmp/flashprove-compat.json
```

To build the WebAssembly verifier on Linux, use a checkout with patches 0002 and 0003 and the upstream toolchain.

```sh
(cd "$PATCHED" && ./build.sh fetch)
sh patches/flashprove2/build_wasm.sh "$PATCHED" OUT.wasm
```

## Temperature 0.7

FlashProve 2 leaves groups at temperature 0.7 unjudged. The [calibration script](temp07.py) derives thresholds from the upstream rules for temperatures 0 and 1. The [recorded comparison](../../benchmarks/score_t07.json) covers one 8B model. From this directory, use `python3 temp07.py calibrate LOGITS.npz` to check another model’s logits.
