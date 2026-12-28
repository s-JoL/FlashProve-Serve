# How to audit an LLM API across model deployments

**Liang Song** · [Contact](mailto:sl12160010@gmail.com) · [Paper](../paper/main.pdf) · [Run locally](../README.md#quick-start)

The gateway signs a stream before the customer decides to audit it. The hard part is reconstructing the exact token sequence from that stream while keeping parts of it private.

![Model profiles feed the same customer audit workflow.](../site/service.svg)

## The interface between the model and the service

Before the call, the provider publishes a [model profile](https://github.com/s-JoL/FlashProve-Serve/blob/main/client/fl2serve_client/profile.py). The client pins the commitment, tokenizer, decoding rules and verification material. Establishing which weights the commitment represents requires an independent source.

During the call, the [vLLM gateway](https://github.com/s-JoL/FlashProve-Serve/tree/main/gateway) signs the request and streamed delivery. The customer keeps the record. Proof generation can run on a separate schedule.

After delivery, the [client](https://github.com/s-JoL/FlashProve-Serve/tree/main/client) selects a retained request, reconstructs the public statement and verifies the evidence locally. A missing proof leaves an unresolved audit. A valid proof can also show that the bound on deviation exceeds the agreed limit.

## What it took to change models

I used the same customer workflow for DeepSeek-R1-Distill-Llama-8B and Qwen3-4B. The reference implementation and keys differ. In the R1 study I had to reconcile token IDs across the checkpoint and the prepared key. On Qwen, fixing how the GPU grouped neurons reduced top-token disagreement with float32 from **23.27% to 0.5661%** on the same 24,552 positions. Two live Qwen requests verified. [Review the conversion tests and their limits](https://github.com/s-JoL/FlashProve-Serve/blob/main/docs/EVIDENCE.md#model-adaptation).

## A worked example from the 8B study

My API returned the same Python function before and after 4-bit quantization. [Compare the version sorters (task 6)](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06). The two fenced blocks match byte for byte. The explanations differ. The original reply contained 1,432 hidden reasoning tokens and the 4-bit reply contained 572. Each proof covers its own complete sequence.

The records label the version sorter T06 and the role lookup T08. The original uses bfloat16 (BF16). The quantized model uses 4-bit weights and 16-bit activations (W4A16).

In the replay archive run `python3 demo/replay.py` to compare the code and rerun the tests. Then run `node demo/verify.mjs T06 T08`. The verifier checks each signature, batch proof and private proof and recomputes the grade. The test results printed by Node come from the log.

| Task and run | Python tests | Reply tokens | Certified ceiling (from grade and length) | Limit | Grade |
|---|---|---:|---:|---:|---:|
| Version sort · original | Pass | 1,828 | 7,824 | 125,184 | 1 |
| Version sort · 4-bit | Pass | 636 | 1,790,976 | 48,896 | 6 |
| Role lookup · original | Pass | 483 | 2,444 | 39,104 | 1 |
| Role lookup · 4-bit | Fail | 771 | 57,536 | 57,536 | 5 |

[FlashProve 2’s grading rule](https://github.com/anthropics/FlashProve/blob/c0b901329435f3060a9b98720529ef1d5575ae69/client/src/road/rule.rs#L40-L53) allows a larger total for longer replies. For these lengths the single-reply policy limit is `64 × (reply tokens + 128)`. All 50 certified values are discrete ceilings determined by grade and length. Their ratios do not measure ratios of actual distances. All eight grade-5 replies in the 4-bit group equal that limit. Equality qualifies, but the actual gap can be smaller. Grade 6 gives no useful bound on the actual deviation. See the [offline checker](../eval/verify_offline.py#L26) and [H800 records](../benchmarks/h800_8k_5arm/results.json).

The [4-bit T06 recording](https://s-jol.github.io/FlashProve-Serve/compare.html#coverage) contains 64 visible tokens, including stream controls. The provider kept 572 reasoning tokens and 26 system prompt tokens private. FlashProve 2’s standard client needs every token to finish the check. I split that calculation between the customer’s CPU and a proof supplied by the provider. This preserves the original score for the complete reply.

**Try the [three checks](https://s-jol.github.io/FlashProve-Serve/remove.html).** Choose *Verify with both proofs*, then *Remove Serve’s proof*. The [verifier](../demo/js/pairs.mjs) still accepts the signature and batch proof. Without the additional 964-byte PLONK proof shared across ten requests, it cannot establish the score or hidden counts for this request. The result is `FAULT_OR_UNSETTLED`. This tests a missing input to Serve. Stock FlashProve 2 can finish its check if given the private tokens.

Restore the proof and the 4-bit reply is verifiable again. The bound is still over the limit. This is different from having no verified score at all.

Can a provider run 8B only at audit time? Yes. The provider scores the original signed delivery against the pinned reference. A cheaper route can still produce a reply within the limit. Changing the signed text breaks the binding, as you can see by [editing T01](https://s-jol.github.io/FlashProve-Serve/compare.html#audit).

**What does the receipt bind?** At delivery, the gateway commits to the visible tokens and salted hashes of the private spans, and the [browser verifier](../demo/js/check.mjs#L124) ties any later proof back to that exact record. What a receipt cannot prove on its own is which physical GPU generated the stream or that a model name maps to the committed weights. The latter still needs an independent source.

## 1. Keep enough evidence to check the actual delivery

[FlashProve 2](https://github.com/anthropics/FlashProve/tree/c0b901329435f3060a9b98720529ef1d5575ae69) already separates generation and proving. It supplies the reference computation, commitments, score and decision rules. Serve adds a streaming gateway and customer-held record. The customer pins the service profile, saves the request and response with a signed receipt, and later selects a request for audit. A draw may exceed the gateway’s hard quota. Log the admission and proof verdict separately from any receipt-level invoice match.

Re-encoding displayed text can change token boundaries. [Stream framing](../gateway/fl2serve/wire.py) and [client checks](../client/fl2serve_client/audit.py) let the client reconstruct its side of the statement and check membership in the proved batch. A missing proof leaves the request unresolved. The provider must support the protocol and retain the relevant data.

## 2. LinearSplit moves the vocabulary scan out of the private proof

For sampled decoding, the most expensive term looks as if it needs the hidden token. It sums noise across the entire vocabulary. The sum uses the public seed, position and verifier coefficients. It requires no access to the model weights. Your CPU can compute it even at a hidden position. The private proof needs the noise for just the token the model selected.

![Sampling noise work inside the zkVM drops from 8,016 BLAKE2b compressions to one per sampled hidden reasoning token.](../paper/figures/linear_split.png)

Each compression produces 16 noise words. A full scan inside the zkVM would take 128,256 / 16 = 8,016 compressions. LinearSplit computes the single block containing the private token inside the zkVM. The public scan still runs on the client. These are operation counts for one term. The greedy T06 replay uses no sampling noise. The [sampled 8B chats](EVIDENCE.md#sampled-8b-chats) report guest instructions and proof times with the split enabled.

| Follow one check | What to look for |
|---|---|
| [Client calculation](../client/fl2serve_client/scalar.py#L125) | Which terms the customer can compute without the hidden token |
| [Private noise lookup](../hidden-zk/core/src/noise.rs#L40) | How to get the selected token’s noise from a single block |
| [Rust guest](../hidden-zk/core/src/check.rs#L81) | How the provider accounts for hidden tokens and enforces boundaries |
| [Lean theorem](../lean/FlashProveServe/LinearSplitEquivalence.lean#L363) | Why the two parts reconstruct the original equation |

The [protocol](PROTOCOL.md) defines the statement. The Lean model covers specified identities and invariants. It does not certify every line of the implementation.

### Checking the SP1 wrapper

In SP1 v6.10.0 the PLONK wrapper omitted `WithStatisticalZeroKnowledge()`. The tested gnark fork already blinds L, R, O and Z. My [wrapper patch](../hidden-zk/prover/patches/gnark_stat_zk.patch) adds statistical blinding for the quotient H. With [scripted randomness](../hidden-zk/prover/check_zk_option.py), [both proofs verified](../benchmarks/hidden_zk_zk_option.json) under the same key. L, R, O and Z matched, while H differed by exactly the added blinding terms. This is defensive hardening. The test demonstrates the effect of the option without establishing an attack.

## 3. Separate the cost of serving from the cost of proving

In a [gateway test](../benchmarks/gateway_live_bench.json) at concurrency 64 on an RTX PRO 6000 Blackwell, throughput was 3,563.3 output tokens/s through the gateway and 3,582.7 directly. No proving ran inline. See the [Triton kernel](../gateway/vllm_noise/fl2_noise/kernel.py). Native vLLM loaded the idle sampler too. Only one of 1,024 gateway requests at that load produced a visible first token before the 256-token cap. That run measures mostly hidden generation. A [separate greedy run](EVIDENCE.md#what-the-recorded-results-can-establish) at concurrency 64 recorded 39,881 intervals between visible answer events, with a median of 14.09 ms and p95 of 17.00 ms. These intervals include model generation.

In a separate [H800 experiment](../benchmarks/h800_8k_5arm/results.json), proving ten requests took about 11.2 minutes on average. CPU verification averaged 0.71 seconds per request. The H800 run used greedy decoding and an unkept research key. It does not benchmark the sampled-decoding optimization above. Capacity under concurrent serving and proving remains open. Each group of ten shared one 964-byte PLONK proof plus five FlashProve 2 batch proofs of about 14.7 MB each.

## 4. Reuse prompt rows across turns

The [nested statement](../hidden-zk/nested/core/src/check.rs) and the [client](../client/fl2serve_client/scalar.py#L172) must agree on where the shared prefix ends. FlashProve 2 already defines a tree layout for complete earlier text. Serve also shares a partial common prefix when the chat template drops earlier reasoning. A shared row contributes its own token but lacks the next-token term. The [Lean model](../lean/FlashProveServe/NestedSplitEquivalence.lean#L744) accounts for this at the first unshared token too.

In [two Blackwell chats](../benchmarks/blackwell_history.json), packing all turns into a single proof batch cut warm FlashProve 2 time substantially (from 166.4 to 59.7 s on the 32-turn chat). Including loading and trial batches, the 16-turn case moved from 185.9 to 201.6 s while the 32-turn case dropped from 270.1 to 204.5 s on my research engine (excluding HiddenZK, serving, and queue time; physical KV-cache hits remain signed provider claims).

## Does normal sampling trigger false alarms?

None of the ten BF16 replies exceeded the limit in the greedy H800 replay. In a separate [historical RTX PRO 6000 study](../benchmarks/score_t07.json) (120 bilingual prompts × 2 seeds at temperature 1, using float32 logits as a proxy for FlashProve 2’s integer reference), FlashProve 2’s compiled group rule passed all eight disjoint 30-reply groups of BF16 and all eight groups of INT8. Among eight NF4 groups, seven returned `not passed` and one returned `ALARM`, while the 3B substitute alarmed on all eight. Because these are proxy scores across repeated prompts and a different 4-bit format/rule from the single-reply H800 run, a production false-alarm rate for full sampled proofs remains open.

## Tracing the T01 outage bug

Task 1 forbids mutating the input log. Both generated functions return the right merged intervals on the sample input, but the smaller-model solution reuses an inner list reference and overwrites its end time in place. Compare the [original replies](../demo/data/h800_samples.json), [test](../eval/tasks.py#L377), and [Python replay](../demo/replay.py) (which checks syntax against the recorded answers before executing).

| Run log | Request ID | FlashProve 2 grade | Input preserved |
|---|---|---|---|
| 8B reference | `fbabb7e022519c1e51e1bc165585752f` | 1 | Yes |
| Smaller route (logged as 1.5B) | `fc8abeb6b84c0874a50fed7f2e6d44d4` | 6, over limit | No |

Across the [29-task retrospective comparison](../demo/data/paired.json) (excluding T11 on both sides after a receipt rejection), the reference passed 27/29 and the smaller-model route passed 16/29 (`python3 eval/paired.py` recounts the saved grades; cryptographic proofs cover `T01`–`T10` only). All ten substitutions exceeded the single-reply limit, versus one of ten 4-bit replies. Proofs authenticate scores. The run log supplies model labels.

The [browser inspector](https://s-jol.github.io/FlashProve-Serve/blind.html) verifies all five shared hidden-span proofs and displays the 50 recorded FlashProve 2 scores, while the replay archive bundles full WASM verification for 30 of those records (summaries and hidden proofs only for the remaining two arms). The [toy batch](https://s-jol.github.io/FlashProve-Serve/bill.html) and `node demo/test.mjs` run both verifiers locally across one honest run, four cheats, and a missing-proof control.

How should an operator budget audits when long Agent sessions share prefixes but only a short visible answer changes? [Discuss the measurements](mailto:sl12160010@gmail.com).
