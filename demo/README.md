# Audit a recorded API delivery

[Compare two signed replies](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06) · [Inspect ten tasks](https://s-jol.github.io/FlashProve-Serve/compare.html#ten) · [Check a private count](https://s-jol.github.io/FlashProve-Serve/hidden.html) · [Remove a proof](https://s-jol.github.io/FlashProve-Serve/remove.html)

These examples replay saved evidence from the 8B study using the same customer workflow that runs against any supported model profile. See the [system guide](https://s-jol.github.io/FlashProve-Serve/engineering.html) for the gateway, client, and model-specific setup.

## Verify the 30 recorded replies offline

Download the [replay archive](https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0.4/FlashProve-Serve-replay.zip), verify its SHA-256 digest against [the published checksums](https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0.4/SHA256SUMS), extract the ZIP, and enter `FlashProve-Serve/`. Node.js 22.12 or later runs the verifier offline with no extra packages, GPU, or model weights.

```sh
node demo/verify.mjs T06 T08   # two tasks, three configurations each
node demo/verify.mjs           # all 30 records
```

The script exits nonzero if any file is missing, verification fails, or a recomputed grade disagrees with the saved record. A clean run verifies 30 records: out of ten replies per configuration, zero from the original 8B model, one from the 4-bit model, and all ten from the smaller-model route exceed the single-reply limit.

- [Version sorting (T06)](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06) is the only 4-bit reply over the limit, even though its Python function matches the original byte for byte.
- [Role lookup (T08)](https://s-jol.github.io/FlashProve-Serve/compare.html#Q08) is the only 4-bit program that fails its unit tests, yet its grade-5 bound still meets the limit (the displayed number is the ceiling of grade 5).

The proofs authenticate the deviation scores against the committed reference; model labels, task descriptions, unit-test outcomes, and the mapping from the 8B name to its commitment come from the experiment log. This study used greedy decoding, a fixed subset of token data, and a research key built with `--unkept`.

## Negative control: removing the private proof

On the [removal page](https://s-jol.github.io/FlashProve-Serve/remove.html), click **Verify with both proofs**, **Remove Serve’s proof**, and **Restore and verify** on the same 4-bit T06 reply (572 private reasoning tokens and 64 public tokens including stream controls; the 26 private system tokens belong to the prompt).

Without the 964-byte private proof, the Ed25519 signature and FlashProve 2 batch proof still verify, but the client cannot establish this request’s score or private token count and returns `FAULT_OR_UNSETTLED`. Restoring the proof makes the full score verifiable again without altering any files.

## Running the browser demos locally

1. **Full 8B pair viewer (`http://localhost:8000/#Q06`).** With the replay archive extracted, compare the original 8B model against either 4-bit or the smaller-model route on any of the ten tasks. Pressing Verify runs the same [verifier pipeline as Node](js/pairs.mjs): reconstructing token IDs from SSE byte frames, checking the Ed25519 receipt and FlashProve 2 batch/setup proofs, rebuilding the public statement, and checking the HiddenZK PLONK proof and batch membership (~40 MB downloaded on the first pair; no proving runs in the browser).
2. **Source-only checkout.** Start a local server with `python3 -m http.server -d demo 8000` and open `http://localhost:8000/`. Without the 239 MB replay proofs, the source tree still runs the signed T01 receipt exercise, all recorded scores, five [hidden-span checks](https://s-jol.github.io/FlashProve-Serve/blind.html), and the [bill demo](bill.html). Open `http://localhost:8000/bill.html` to run the LinearSplit vocabulary scan with sampling enabled.
3. **Python program checks.** Run `python3 demo/replay.py` to verify the byte-identical T06 code, the T08 duplicate-user bug, T07 clamping, and T01 input mutation (only reviewed local functions run after syntax comparison against the recorded answers). Run `python3 eval/paired.py` to recount all 29 matched outcomes. Neither command invokes a model.

## Teaching example: a zero-visible-token bill (`bill.html`)

```sh
cd demo && python3 -m http.server        # then open http://localhost:8000/bill.html
```

This self-contained toy-model demo audits a request that returned no visible text at all while billing 48 hidden reasoning tokens and a hidden system prompt. It runs both WebAssembly verifiers in parallel Web Workers with no external network requests:

- FlashProve 2’s verifier checks the batch proof and setup (“commit”) proofs for weights and safeguard under the pinned key, exporting the public equation inputs.
- `fl2hz` checks the 964-byte PLONK proof while the page builds the request statement from the customer’s record and looks it up in the proof’s digest list.

Five adversarial buttons tamper with the evidence before checking—four cheats that must end `REJECTED` (the first three use valid provider signatures) and one missing-proof fault that must end `FAULT_OR_UNSETTLED`:

| Button | Caught by |
|---|---|
| Bill 47 hidden and 1 visible, total unchanged | Receipt counts vs. received stream; no valid statement can be built |
| Bill one more hidden token | Request budget / length check; statement is absent from the proof’s list |
| Swap the system prompt | Unlisted commitment; statement is absent from the proof’s list |
| Change one byte of the proof | PLONK pairing check (byte 500 sits in an evaluation past header/curve checks) |
| Remove the proof file | Missing evidence (`FAULT_OR_UNSETTLED`) |

### Browser timing (`bill.html`)

Milliseconds in headless Chrome 159 on an Apple M1, median (min–max) across 20 honest runs (`../benchmarks/demo_browser.json`):

| Stage | First click after load | Subsequent clicks |
|---|---:|---:|
| All ten checks, click to verdict | 849 (846–885) | 845 (837–851) |
| Same, until verdict painted | 851 (848–886) | 847 (838–852) |
| PLONK proof (964 bytes) | 848 (845–883) | 844 (836–850) |
| FlashProve 2 batch proof (2.03 MB) | 408 (404–507) | 404 (399–415) |
| FlashProve 2 commit proofs (weights + safeguard) | 130 (128–185) | 128 (124–135) |
| Customer’s public half of the equation | 86 (86–88) | 42 (42–43) |

Because both verifiers run concurrently in Web Workers, end-to-end latency is dominated by the PLONK check. File fetch and WASM compilation happen before the click (40 ms median from local disk, 36–158 ms; 10.6 MB over a network). A tampered PLONK proof takes roughly twice as long (1,676 ms for the flipped byte) because SP1’s verifier tries a second hash before rejecting. Requires WebCrypto Ed25519 and WebAssembly SIMD on `localhost` or HTTPS (tested in Chrome 159).

### Demo tests

```sh
node test.mjs [--json]                                  # run page modules and both verifiers in Node
node chrome.mjs [--json] [--runs N] [--shots FOLDER]    # real clicks in headless Chrome at 1100, 390, and 320 px
python build.py measure                                 # run both and update benchmarks/demo_browser.json
```

## Archive layout, WASM rebuild, and notices

- **`proofs/` (in the replay archive).** `proofs/profile/` stores the public profile and verification key files; `proofs/{reference,quantized,substitute}/Txx/` stores each request body, public prompt token IDs, handshake fields, SSE stream, and bundle manifest; `proofs/objects/` deduplicates bundle files by SHA-256 (15 FlashProve 2 batches and 3 shared hidden-span proofs). No private prompts, hidden reasoning, or signing keys are included.
- **`data/` and `js/`.** `js/fl2hz.wasm` and `js/fl2hz.mjs` come from `hidden-zk/verifier`. `data/` holds one toy audit (`profile/`, `record/`, `bundle/`); `python build.py --help` lists rebuild commands.
- **Rebuilding `fl2/nested.wasm`.** The 8B build uses [nested.wasm](fl2/nested.wasm) (SHA-256 `2a88fedf7e9b5e2b1673f7743252d650efecc8ec21594dfc9ee4f28cce496d1c`). On a clean checkout of FlashProve 2 at `c0b901329435f3060a9b98720529ef1d5575ae69`, apply patches `0002` and `0003` from `patches/flashprove2/` plus [the nested export patch](../patches/flashprove2-v2/nested/0001-export-depths.patch), then run [build_wasm.sh](../patches/flashprove2/build_wasm.sh) on Linux with FlashProve 2’s prefetched crates. The toy verifier (`fl2/verifier.wasm`) uses patches `0002` and `0003` only; both share the same client-side [hidden verifier](../hidden-zk/verifier/src/lib.rs).
- **Third-party attribution.** `fl2/` derives from FlashProve 2 v0.20.0 (`c0b90132`), Copyright 2026 Anthropic PBC, under the [Apache License 2.0](fl2/LICENSE) with its [notices](fl2/NOTICE). `run.mjs` is its `proved/web/run.mjs` unchanged; Anthropic did not publish these WASM builds.
