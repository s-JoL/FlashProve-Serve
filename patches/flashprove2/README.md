# Patches for FlashProve 2 v0.20.0 (c0b9013)

    git -C FL2 apply "$PWD"/patches/flashprove2/000*.patch      # or any one alone

| Patch | Who needs it | What it changes |
|-|-|-|
| `0001-open-reasoning-models` | an operator who makes a key | `start.py member` takes `qwen2` and `qwen3`, `max_window_layers`, `unsloth_fixed` and `use_mrope: false`; `tests/families.py` tests the two types |
| `0002-export-client-equation-inputs` | clients of hidden requests, the provider's audit worker | the verifier's option `--export-client-inputs FILE` writes the public values of the client's equation, after a YES only |
| `0003-verifier-in-webassembly` | a client in a browser | the direct verifier compiles for WebAssembly, and FL2's own `proved/web/run.mjs` runs it |

None touches a circuit, the prover, a listed key or a Lean file. A verifier with 0002 or 0003 is another binary than the one in FL2's `SUMS`.

`FITS` from `start.py member` speaks of a model's sizes, words and chat form. It is no key, and FL2 lists none for these models. Two models need
another chat template, in `templates/`: SmolLM3's own writes the day's date, and Phi-4-reasoning's own puts so much text before
each request that FL2's fillers don't fit (233 tokens where 36 have room). The operator can send that text as a system prompt, which the gateway can hide.

`temp07.py` reads groups of replies at temperature 0.7, which FL2's rule leaves unjudged. Its bars (`temp07.json`) are FL2's own for 0 and 1, with a
derivation for the step to 0.7 that `benchmarks/score_t07.json` checks on one 8B model. `python temp07.py calibrate LOGITS.npz` tests them on another model's logits.

    python verify_patches.py --fl2 FL2 --host NAME ...        # writes benchmarks/fl2_patch_compat.json; --help has the rest
    sh build_wasm.sh TREE OUT.wasm                            # on Linux, after FL2's ./build.sh fetch
