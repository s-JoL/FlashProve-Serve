# How to audit an LLM API across model deployments

**Liang Song** · [Contact](mailto:sl12160010@gmail.com) · [Paper](../paper/main.pdf) · [Run locally](../README.md#quick-start)

A provider can change the checkpoint or serving configuration between two requests. A customer who kept yesterday’s reply needs evidence tied to yesterday’s deployment. I built FlashProve-Serve to separate that audit protocol from the model it checks.

![Model profiles feed the same customer audit workflow.](../site/service.svg)

## The interface between the model and the service

**Before the call**, the provider publishes a [model profile](https://github.com/s-JoL/FlashProve-Serve/blob/main/client/fl2serve_client/profile.py). The client pins the commitment, tokenizer, decoding rules and verification material. Establishing which weights the commitment represents requires an independent source.

**During the call**, the [vLLM gateway](https://github.com/s-JoL/FlashProve-Serve/tree/main/gateway) signs the request and streamed delivery. The customer keeps the record. Proof generation can run on a separate schedule.

**After delivery**, the [client](https://github.com/s-JoL/FlashProve-Serve/tree/main/client) selects a retained request, reconstructs the public statement and verifies the evidence locally. A missing proof leaves an unresolved audit. A valid proof can also show that the bound on deviation exceeds the agreed limit.

## What it took to change models

I used the same customer workflow for DeepSeek-R1-Distill-Llama-8B and Qwen3-4B. The reference implementation and keys differ. In the R1 study I had to reconcile token IDs across the checkpoint and the prepared key. On Qwen, fixing how the GPU grouped neurons reduced top-token disagreement with float32 from **23.27% to 0.5661%** on the same 24,552 positions. Two live Qwen requests verified. [Review the conversion tests and their limits](https://github.com/s-JoL/FlashProve-Serve/blob/main/docs/EVIDENCE.md#model-adaptation).

## A worked example from the 8B study

My API returned the same Python function before and after 4-bit quantization. [Compare the version sorters (task 6)](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06). The two fenced blocks match byte for byte. The explanations differ. The original reply contained 1,432 hidden reasoning tokens and the 4-bit reply contained 572. Each proof covers its own complete sequence.

The records label the version sorter T06 and the role lookup T08. The original uses bfloat16 (BF16). The quantized model uses 4-bit weights and 16-bit activations (W4A16).

**Reproduce it.** In the replay archive run `python3 demo/replay.py` to compare the code and rerun the tests. Then run `node demo/verify.mjs T06 T08`. The verifier checks each signature, batch proof and private proof and recomputes the grade. The test results printed by Node come from the log.

| Task and run | Python tests | Reply tokens | Verified upper bound | Limit | Grade |
|---|---|---:|---:|---:|---:|
| Version sort · original | Pass | 1,828 | 7,824 | 125,184 | 1 |
| Version sort · 4-bit | Pass | 636 | 1,790,976 | 48,896 | 6 |
| Role lookup · original | Pass | 483 | 2,444 | 39,104 | 1 |
| Role lookup · 4-bit | Fail | 771 | 57,536 | 57,536 | 5 |

[FlashProve 2’s grading rule](https://github.com/anthropics/FlashProve/blob/c0b901329435f3060a9b98720529ef1d5575ae69/client/src/road/rule.rs#L40-L53) allows a larger total for longer replies. For these lengths the ceiling is `64 × (reply tokens + 128)`. All eight grade-5 replies in the 4-bit group report that ceiling. Equality qualifies, but the actual gap can be smaller. Grade 6 gives no useful bound on the actual deviation. See the [offline checker](../eval/verify_offline.py#L26) and [H800 records](../benchmarks/h800_8k_5arm/results.json).

The [4-bit T06 recording](https://s-jol.github.io/FlashProve-Serve/compare.html#coverage) contains 64 visible tokens, including stream controls. The provider kept 572 reasoning tokens and 26 system prompt tokens private. FlashProve 2’s standard client needs every token to finish the check. I split that calculation between the customer’s CPU and a proof supplied by the provider. This preserves the original score for the complete reply.

**Try the [three checks](https://s-jol.github.io/FlashProve-Serve/remove.html).** Choose *Verify with both proofs*, then *Remove Serve’s proof*. The [verifier](../demo/js/pairs.mjs) still accepts the signature and batch proof. Without the additional 964-byte PLONK proof shared across ten requests, it cannot establish the score or hidden counts for this request. The result is `FAULT_OR_UNSETTLED`. This tests a missing input to Serve. Stock FlashProve 2 can finish its check if given the private tokens.

Restore the proof and the 4-bit reply is verifiable again. The bound is still over the limit. This is different from having no verified score at all.

**What stops the provider from using 8B only during the audit?** Nothing. We want it to evaluate the signed sequence under the agreed model. It can’t replace the original with a better answer. [Edit a copy of T01](https://s-jol.github.io/FlashProve-Serve/compare.html#audit) to see the binding fail. A cheaper model’s reply can also meet the limit.

**What does the receipt bind?** It fixes the visible tokens and commitments to private spans at delivery. The [browser checks](../demo/js/check.mjs#L124) bind a later proof to that record. This cannot establish which hardware generated the text or that the provider signed a faithful log of its internal computation. A credible deployment also needs an independent mapping from a model name to its weight commitment.

## 1. Keep enough evidence to check the actual delivery

[FlashProve 2](https://github.com/anthropics/FlashProve/tree/c0b901329435f3060a9b98720529ef1d5575ae69) already separates generation and proving. It supplies the reference computation, commitments, score and decision rules. Serve adds a streaming gateway and customer-held record. The customer pins the service profile, saves the request and response with a signed receipt, and later selects a request for audit. A draw may exceed the gateway’s hard quota. Log the admission and proof verdict separately from any receipt-level invoice match.

Re-encoding displayed text can change token boundaries. [Stream framing](../gateway/fl2serve/wire.py) and [client checks](../client/fl2serve_client/audit.py) let the client reconstruct its side of the statement and check membership in the proved batch. A missing proof leaves the request unresolved. The provider must support the protocol and retain the relevant data.

## 2. LinearSplit moves the vocabulary scan out of the private proof

For sampled decoding, the most expensive term looks as if it needs the hidden token. It sums noise across the entire vocabulary. The sum uses the public seed, position and verifier coefficients. It requires no access to the model weights. Your CPU can compute it even at a hidden position. The private proof needs the noise for just the token the model selected.

![Sampling noise work inside the zkVM drops from 8,016 BLAKE2b compressions to one per sampled hidden reasoning token.](../paper/figures/linear_split.png)

Each compression produces 16 noise words. A full scan inside the zkVM would take 128,256 / 16 = 8,016 compressions. LinearSplit computes the single block containing the private token inside the zkVM. The public scan still runs on the client. These are operation counts for one term. The greedy T06 replay uses no sampling noise.

| Follow one check | What to look for |
|---|---|
| [Client calculation](../client/fl2serve_client/scalar.py#L146) | Which terms the customer can compute without the hidden token |
| [Private noise lookup](../hidden-zk/core/src/noise.rs#L40) | How to get the selected token’s noise from a single block |
| [Rust guest](../hidden-zk/core/src/check.rs#L81) | How the provider accounts for hidden tokens and enforces boundaries |
| [Lean theorem](../lean/FlashProveServe/LinearSplitEquivalence.lean#L363) | Why the two parts reconstruct the original equation |

The [protocol](PROTOCOL.md) defines the statement. The Lean model covers specified identities and invariants. It does not certify every line of the implementation.

### An implementation detail that changed what I tested

When I checked SP1 v6.10.0, I found that the PLONK wrapper omitted gnark’s statistical zero-knowledge option. A successful verification alone would miss the difference. The [wrapper patch](../hidden-zk/prover/patches/gnark_stat_zk.patch), [differential check](../hidden-zk/prover/check_zk_option.py) and [recorded result](../benchmarks/hidden_zk_zk_option.json) document how I tested the change. This is a separate implementation check from the model-swap experiment.

## 3. Separate the cost of serving from the cost of proving

In a [gateway test](../benchmarks/gateway_live_bench.json) at concurrency 64 on an RTX PRO 6000 Blackwell, throughput was 3,563.3 output tokens/s through the gateway and 3,582.7 directly. No proving ran inline. See the [Triton kernel](../gateway/vllm_noise/fl2_noise/kernel.py).

In a separate [H800 experiment](../benchmarks/h800_8k_5arm/results.json), proving ten requests took about 11.2 minutes on average. CPU verification averaged 0.71 seconds per request. The H800 run used greedy decoding and an unkept research key. It does not benchmark the sampled-decoding optimization above. Capacity under concurrent serving and proving remains open.

## 4. Reuse prompt rows across turns

The [nested statement](../hidden-zk/nested/core/src/check.rs) and the [client](../client/fl2serve_client/scalar.py#L172) must agree on where the shared prefix ends. FlashProve 2 already defines a tree layout for complete earlier text. Serve also shares a partial common prefix when the chat template drops earlier reasoning. A shared row contributes its own token but lacks the next-token term. The [Lean model](../lean/FlashProveServe/NestedSplitEquivalence.lean#L744) accounts for this at the first unshared token too.

In [two Blackwell chats](../benchmarks/blackwell_history.json), using one proof batch per chat saved warm FlashProve 2 time. Counting loading and trial batches, the 16-turn case went from 185.9 to 201.6 seconds and the 32-turn case from 270.1 to 204.5 seconds. Both layouts ran on our research engine. These comparisons exclude HiddenZK, serving and queue time. Physical KV-cache hits remain a signed provider claim.

## Does normal sampling trigger the same warning?

Zero of ten BF16 replies exceeded the limit in this greedy replay. We also have a [historical RTX PRO 6000 study](../benchmarks/score_t07.json) with 120 bilingual prompts and two seeds per prompt at temperature 1. It used float32 logits in place of FlashProve 2’s integer reference. FlashProve 2’s compiled group rule passed all eight disjoint groups of 30 BF16 replies and all eight INT8 groups. Of eight NF4 groups, seven returned `not passed` and one returned `ALARM`. The 3B substitute produced eight alarms. This used a different 4-bit format and a different decision rule from the single-reply H800 replay.

The scores here are proxies. Eight groups per condition give little precision and reuse the prompts. A production false alarm rate for full proofs under sampling remains unknown.

## Follow the two replies that produced the outage bug

The T01 instruction forbids mutating the log. Both functions return the right union for the sample input. The substitute reuses a mutable row and overwrites its end time. Compare the [original replies](../demo/data/h800_samples.json), [test](../eval/tasks.py#L377) and [Python replay](../demo/replay.py). The replay checks the code against the parsed answers before running it.

| Run log | Request ID | FlashProve 2 grade | Input preserved |
|---|---|---|---|
| 8B reference | `fbabb7e022519c1e51e1bc165585752f` | 1 | Yes |
| Smaller route (logged as 1.5B) | `fc8abeb6b84c0874a50fed7f2e6d44d4` | 6, over limit | No |

The [retrospective comparison](../demo/data/paired.json) matches tasks on both sides, excluding T11 after a receipt rejection. The reference passed 27/29 and the substitute 16/29. Run `python3 eval/paired.py` to recount the recorded grades. The proof study covers T01–T10 only.

All ten substitutions exceeded the single-reply limit. Only one of ten 4-bit replies did. The proof authenticates the score against the pinned reference. The run log supplies the model labels. A trusted source still has to associate a name with the committed weights. These ten tasks do not estimate a population detection rate.

The [browser inspector](https://s-jol.github.io/FlashProve-Serve/blind.html) verifies five shared hidden-span proofs and displays recorded FlashProve 2 scores. The separate replay archive includes 30 of the 50 records and both WASM verifiers. The other two conditions have summaries and hidden proofs only in this release. The [toy batch](https://s-jol.github.io/FlashProve-Serve/bill.html) runs both checks locally. Run `node demo/test.mjs` from the repository root to reproduce a valid case, four rejections and a missing proof.

**Open question.** How should an operator budget audits for long agent sessions when prefixes recur and a change affects only a short tail? I’m interested in research engineering work on inference systems and verifiable serving. [Get in touch](mailto:sl12160010@gmail.com).
