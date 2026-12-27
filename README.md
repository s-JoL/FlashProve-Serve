# Verify a signed API reply

The separate [**FlashProve-Serve-replay.zip**](https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0/FlashProve-Serve-replay.zip) includes the study source snapshot plus `demo/proofs/`. From the extracted project directory, run `node demo/verify.mjs` with Node 22.12 or later. No npm install, network, GPU or model weights. Use `node demo/verify.mjs T06 T08` to check a smaller set. The command exits nonzero on missing data, a failed verification or disagreement with the recorded grade.

Expect 30 verified records. The CLI counts replies **over** the limit. Expect 0/10 for the original model (bfloat16), 1/10 with 4-bit weights and 16-bit activations and 10/10 for the smaller model. [Version sorting (T06)](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06) is the only 4-bit reply above the limit. Its Python code is identical to the original. [Role lookup (T08)](https://s-jol.github.io/FlashProve-Serve/compare.html#Q08) is the only 4-bit program that failed its tests. Its reply met the limit exactly. Six programs still passed the code tests after the switch. The proof covers the score. The experimenter supplies the model labels, tasks, test outcomes and the mapping from advertised model to weight commitment. The research key was generated with `--unkept`. This is a replay of fixed greedy, independent turns, with a pinned token subset. It cannot authenticate arbitrary chats.

## Three shareable replays

[Verify the count online](https://s-jol.github.io/FlashProve-Serve/hidden.html) · [Remove the proof online](https://s-jol.github.io/FlashProve-Serve/remove.html) · [Compare deployments online](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06)

[Compare deployments](https://s-jol.github.io/FlashProve-Serve/compare.html), [check the hidden count](https://s-jol.github.io/FlashProve-Serve/hidden.html), or [remove a proof](https://s-jol.github.io/FlashProve-Serve/remove.html). Each link opens its own page with a copy button. Shared links open a fresh check. They do not include any user data or assert that the recipient has already verified anything. Run over HTTP with the replay files present. The signed receipt supplies the initial counts. Only the completed check verifies them.

On the removal page choose **Verify with both proofs**, **Remove Serve’s proof**, and **Restore and verify**. All three checks use the same archived request. The omission happens in memory. A missing download is an error, separate from this experiment.

## Try the same reply twice

Open the [first example](https://s-jol.github.io/FlashProve-Serve/compare.html#coverage) over HTTP as described below, with the replay data present. Choose **Verify this reply**. The browser checks the 4-bit T06 reply against the recorded profile. Its score covers 572 hidden reasoning tokens and 64 visible tokens including stream controls. The 26 private system tokens belong to the prompt.

Choose **Remove Serve’s proof**. The same verifier runs without the additional PLONK proof. The signature and FlashProve 2 batch pass again, but the client cannot validate the hidden contribution. The result is `FAULT_OR_UNSETTLED`. Choose **Restore proof and verify** to restore the proof. No files change.

## What runs locally

1. [The pair viewer](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06) first displays archived results. With the replay data, compare the original with either 4-bit or a smaller model on any of ten tasks and press Verify. The page runs the same [checks as Node](js/pairs.mjs). It reconstructs token IDs from SSE byte frames, matches the saved prompt and receipt, verifies Ed25519 and checks the batch and setup proofs with FlashProve 2. It rebuilds the public statement and verifies the hidden-span PLONK proof and membership. Only then does it report a verified bound. For the first pair expect about 40 MB of downloads. No proof is generated here.
2. Start with `python3 -m http.server -d demo 8000` and open http://localhost:8000/ or use the hosted HTTPS page. The source-only copy has the signed T01 exercise, all recorded scores, five [hidden-span checks](https://s-jol.github.io/FlashProve-Serve/blind.html) and a separate [toy batch](https://s-jol.github.io/FlashProve-Serve/bill.html). It does not include the 8B proof objects.
3. Run `python3 demo/replay.py` to check the byte-identical T06 code and the duplicate user in T08, plus the T07 clamp and T01 outage examples. Only reviewed local functions run, after comparison with the recorded syntax. The interactive outage replay uses JavaScript. Run `python3 eval/paired.py` to recount the 29 matched outcomes. Neither command invokes a model.

## Archive layout and rebuild

`proofs/profile/` contains the public profile and verification key files. `proofs/{reference,quantized,substitute}/Txx/` contains the request body, public prompt token IDs and handshake fields from the client, SSE and bundle manifest. `proofs/objects/` deduplicates bundle files by SHA-256, including 15 FlashProve 2 batches and 3 shared hidden-span proofs. The signed streams expose the original prompts and visible answers. No private instructions, hidden text or signing keys are needed. The included pins describe this experiment. A live customer must separately trust their profile and tokenizer.

The 8B build uses [nested.wasm](fl2/nested.wasm), SHA-256 `2a88fedf7e9b5e2b1673f7743252d650efecc8ec21594dfc9ee4f28cce496d1c`. In a clean temporary copy of FlashProve 2 at `c0b901329435f3060a9b98720529ef1d5575ae69`, apply 0002 and 0003 from `patches/flashprove2/`, then [the nested export patch](../patches/flashprove2-v2/nested/0001-export-depths.patch). Run [the WASM builder](../patches/flashprove2/build_wasm.sh) on Linux with FlashProve 2's prefetched crates. The toy verifier keeps its original build. Both use the same client-side [hidden verifier](../hidden-zk/verifier/src/lib.rs).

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
