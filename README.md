# Audit a recorded API delivery

[Compare two signed replies](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06) · [Inspect ten tasks](https://s-jol.github.io/FlashProve-Serve/compare.html#ten) · [Check a private count](https://s-jol.github.io/FlashProve-Serve/hidden.html) · [Remove a proof](https://s-jol.github.io/FlashProve-Serve/remove.html)

The same customer workflow applies across model profiles. These examples replay saved evidence from the 8B study. The [system guide](https://s-jol.github.io/FlashProve-Serve/engineering.html) explains the service, model-specific setup and checks. Run the browser verifier to distinguish what the provider signed from what the proofs establish.

## Verify the 30 recorded replies offline

Download the [replay archive](https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0.2/FlashProve-Serve-replay.zip) and compare its SHA-256 digest with [the published checksums](https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0.2/SHA256SUMS). Extract the ZIP and enter `FlashProve-Serve/`. Node.js 22.12 or later runs the verifier without additional packages, network access, a GPU or model weights.

```sh
node demo/verify.mjs T06 T08   # two tasks, three configurations each
node demo/verify.mjs           # all 30 records
```

The verifier exits with an error if evidence is missing, verification fails or the recomputed grade differs from the saved grade. The full run should verify 30 records. Of ten replies per configuration, zero from the original model, one with 4-bit weights and all ten from the smaller model exceeded the limit.

- [Version sorting (T06)](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06) was the only 4-bit reply over the limit. Its Python code matched the original exactly.
- [Role lookup (T08)](https://s-jol.github.io/FlashProve-Serve/compare.html#Q08) was the only 4-bit program that failed its tests. Its grade of 5 still passes. The displayed bound is the ceiling of the grade.

The proofs cover the scores. The experimenter supplied the model labels, task descriptions, test results and link between the 8B model name and its commitment. This study used greedy decoding, a fixed subset of token data and a research key generated with `--unkept`. The replay only works on the supplied records.

## What happens when a proof is missing?

On the [removal page](https://s-jol.github.io/FlashProve-Serve/remove.html), select **Verify with both proofs**, **Remove Serve’s proof**, then **Restore and verify**. All three checks use the same version-sorting reply, with 572 private reasoning tokens and 64 public tokens including stream controls. The 26 private system tokens belong to the prompt.

Without the private proof, the signature and batch proof still verify. The client cannot establish this reply’s score or private token count. This is the verifier’s `FAULT_OR_UNSETTLED` outcome. Restoring the proof brings back the verified score. No files change.

## What runs locally

1. [The pair viewer](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06) first displays archived results. With the replay data, compare the original with either 4-bit or a smaller model on any of ten tasks and press Verify. The page runs the same [checks as Node](js/pairs.mjs). It reconstructs token IDs from SSE byte frames, matches the saved prompt and receipt, verifies Ed25519 and checks the batch and setup proofs with FlashProve 2. It rebuilds the public statement and verifies the hidden-span PLONK proof and membership. Only then does it report a verified bound. For the first pair expect about 40 MB of downloads. No proof is generated here.
2. Start with `python3 -m http.server -d demo 8000` and open http://localhost:8000/ or use the hosted HTTPS page. The source-only copy has the signed T01 exercise, all recorded scores, five [hidden-span checks](https://s-jol.github.io/FlashProve-Serve/blind.html) and a separate [toy batch](https://s-jol.github.io/FlashProve-Serve/bill.html). It does not include the 8B proof objects.
3. Run `python3 demo/replay.py` to check the byte-identical T06 code and the duplicate user in T08, plus the T07 clamp and T01 outage examples. Only reviewed local functions run, after comparison with the recorded syntax. The interactive outage replay uses JavaScript. Run `python3 eval/paired.py` to recount the 29 matched outcomes. Neither command invokes a model.

## Archive layout and rebuild

`proofs/profile/` contains the public profile and verification key files. `proofs/{reference,quantized,substitute}/Txx/` contains the request body, public prompt token IDs and handshake fields from the client, SSE and bundle manifest. `proofs/objects/` deduplicates bundle files by SHA-256, including 15 FlashProve 2 batches and 3 shared hidden-span proofs. The signed streams expose the original prompts and visible answers. No private instructions, hidden text or signing keys are needed. The included pins describe this experiment. A live customer must separately trust their profile and tokenizer.

The 8B build uses [nested.wasm](fl2/nested.wasm), SHA-256 `2a88fedf7e9b5e2b1673f7743252d650efecc8ec21594dfc9ee4f28cce496d1c`. In a clean temporary copy of FlashProve 2 at `c0b901329435f3060a9b98720529ef1d5575ae69`, apply 0002 and 0003 from `patches/flashprove2/`, then [the nested export patch](https://github.com/s-JoL/FlashProve-Serve/blob/53845d6dcd9ecebf517d900e2373ec21968c60c9/patches/flashprove2-v2/nested/0001-export-depths.patch). Run [the WASM builder](https://github.com/s-JoL/FlashProve-Serve/blob/53845d6dcd9ecebf517d900e2373ec21968c60c9/patches/flashprove2/build_wasm.sh) on Linux with FlashProve 2's prefetched crates. The toy verifier keeps its original build. Both use the same client-side [hidden verifier](https://github.com/s-JoL/FlashProve-Serve/blob/53845d6dcd9ecebf517d900e2373ec21968c60c9/hidden-zk/verifier/src/lib.rs).

# Demo: a bill for tokens that nobody sees

    cd demo && python3 -m http.server        # then open http://localhost:8000/bill.html

One request got no visible word back, and its bill has 48 hidden reasoning tokens and a hidden system prompt. The page checks that bill from the
customer's own record. It runs both verifiers itself, in Web Workers beside each other, and loads nothing from elsewhere:

- FlashProve 2's verifier, on the batch proof and on the setup ("commit") proofs of weights and safeguard, under the pinned key. It exports the public numbers of the equation.
- `fl2hz`, on the 964-byte PLONK proof. Beside it the page builds the request's statement from the record and that export, and looks for it in the proof's list.

Five more buttons spoil the evidence first. Four are cheats, and each must end REJECTED by the check named here. The fifth takes the proof file away,
which must end FAULT_OR_UNSETTLED.

| Button | Caught by |
|-|-|
| Bill 47 hidden and 1 visible, total unchanged | the bill against the received tokens; no statement can be built from the false numbers |
| Bill one more hidden token | the request's own limit; the statement is not in the proof's list |
| Swap the system prompt | the commitment was never published; the statement is not in the proof's list |
| Change one byte of the proof | PLONK's pairing check. Byte 500 lies in an evaluation, behind all header and curve checks |

The first three are false receipts that the provider signed with its own key, so the signature passes on them.

## Times

Milliseconds in headless Chrome 159 on an Apple M1, median (least to most) of 20 honest runs each:

| | first click after loading | later clicks |
|-|-|-|
| all ten checks, from the click to the verdict | 849 (846 to 885) | 845 (837 to 851) |
| the same, until the verdict is painted | 851 (848 to 886) | 847 (838 to 852) |
| PLONK proof, 964 bytes | 848 (845 to 883) | 844 (836 to 850) |
| FlashProve 2's batch proof, 2.03 MB | 408 (404 to 507) | 404 (399 to 415) |
| FlashProve 2's commit proofs of weights and safeguard | 130 (128 to 185) | 128 (124 to 135) |
| the customer's half of the equation | 86 (86 to 88) | 42 (42 to 43) |

The verifiers run side by side, so the total is the PLONK check and little else. The clock starts at the click. Fetching the files and compiling both
modules happen before it and are not in the total: 40 (36 to 158) ms from this machine's own disk, more over a network (10.6 MB).
A PLONK proof that fails takes twice as long, 1676 ms for the changed byte, because SP1's verifier tries a second hash before it refuses.
Everything is in `../benchmarks/demo_browser.json`.

The page needs Ed25519 in WebCrypto and WebAssembly with SIMD, on `localhost` or https. It was tested in Chrome 159 alone.

## Tests

    node test.mjs [--json]                                  the page's modules and both verifiers without a page
    node chrome.mjs [--json] [--runs N] [--shots FOLDER]    the page in headless Chrome, with real clicks, at 1100, 390 and 320 px
    python build.py measure                                 both, and their results in benchmarks/demo_browser.json

## Files

`js/fl2hz.wasm` and `js/fl2hz.mjs` are copies from `hidden-zk/verifier`. `data/` is one audit of the Python client: `profile/`, with FlashProve 2's whole
verifier key because its pinned digest covers all of it, `record/` and `bundle/`. `build.py` makes and checks both; `python build.py --help` has the commands.

`fl2/` comes from FlashProve 2 v0.20.0 (`c0b90132`), Copyright 2026 Anthropic PBC, under the [Apache License 2.0](fl2/LICENSE) with its [notices](fl2/NOTICE).
`run.mjs` is its `proved/web/run.mjs`, unchanged. `verifier.wasm` is its `verifier/`, changed by the patches 0002 and 0003 of `patches/flashprove2` and built by
`build_wasm.sh` there. Anthropic published no such build.
