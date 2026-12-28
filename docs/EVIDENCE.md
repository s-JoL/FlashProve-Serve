# FlashProve-Serve design and evidence

[What the recorded results can establish](#what-the-recorded-results-can-establish) · [Sampled 8B chats](#sampled-8b-chats) · [Adversarial and fault tests](#adversarial-and-fault-tests) · [Short answers](#short-answers-after-long-reasoning) · [Deployment choices](#deployment-choices) · [Project goals and current coverage](#project-goals-and-current-coverage) · [Other research directions](#other-research-directions) · [Whole replies and individual tokens](#whole-replies-and-individual-tokens) · [From evaluation to service](#from-evaluation-to-service) · [Code and evidence by layer](#code-and-evidence-by-layer) · [Prefix sharing and the historical experiments](#prefix-sharing-and-the-historical-experiments) · [Model adaptation](#model-adaptation) · [Reading the archived scores](#reading-the-archived-scores) · [Reproduce the checks](#reproduce-the-checks)

The [five-configuration study](../benchmarks/h800_8k_5arm/results.json) reports 50 verified scores. The [offline exercise](../demo/README.md) checks 30 complete records from three configurations. The [other two configurations](https://s-jol.github.io/FlashProve-Serve/blind.html) expose their private proofs and recorded scores. The multi-turn and Qwen measurements come from separate runs.

The study logs name the model routes and the test runner supplies the program outcomes. A proof authenticates the score against the chosen reference. Whether the score meets a policy and whether the answer solves the task are separate questions.

## What the recorded results can establish

- The [five-condition study](../benchmarks/h800_8k_5arm/results.json) records the substituted route as 1.5B. The [proxy](../eval/nerf_proxy.py) calls this mode `swap_3b`, accepts a `model_3b` override, applies the other server's chat template, limits generation to 4,096 tokens, re-encodes the response and filters special tokens. The exact launch override and checkpoint revision are absent. The original 8B control skipped this conversion. A matched control would send that same 8B model through the proxy with the same template, budget and token filtering, recording both checkpoints and the token IDs before and after conversion. The proof scores the sequence against the committed 8B reference. It cannot attest the route or isolate parameter count.
- The control named `unpinned_sys_commit` in [offline evaluation](../eval/verify_offline.py) changes the client profile. Ten such checks and ten cross-order swaps were unresolved. Ten count edits and ten visible-stream edits were rejected. A separate [receipt predicate](../client/fl2serve_client/receipt.py) checks the allowed prompt commitment. A [signed fixture test](../client/tests/test_client.py) exercises an unknown digest under the same profile.
- [Additional studies](../benchmarks/retrospective.json) identify three historical reports by SHA-256. A prototype re-proved whole reply, reasoning, suffix and body on two public synthetic calls. The eight native results agreed across macOS and Linux. One whole-reply score had G=1612 and its body had G=0. This took extra proofs and supplies no calibrated short-span rule. A separate local recheck covered four windows of 100 receipts each. Counts of nonblank, naturally stopped replies were 66, 100, 59 and 70. All nine selected proofs verified, six on such replies. These windows differ in budget and workload. The aggregates contain no original bundles.
- The [gateway study](../benchmarks/gateway_live_bench.json) counts hidden tokens toward throughput. At concurrency 64 the gateway delivered 3,563.3 generated tokens/s versus 3,582.7 for native vLLM with the idle sampler loaded. Proving ran separately. At concurrency 64 only one of 1,024 gateway requests logged a first reply token event before the 256-token cap. In a separate longer test the median time to nonempty text was 5.040 s through the gateway versus 5.002 s natively. Outputs differed. These medians do not isolate gateway latency. The longer greedy run recorded 39,881 gaps between visible answer events through the gateway at concurrency 64 (median 14.091 ms, p95 16.995 ms). The separate 256-token throughput run cannot characterize sustained visible SSE writes.
- Both greedy comparisons bypass the sampler. Ten serial replies matched all 5,511 tokens. The paired test at concurrency one had identical prompt tokens but only 2/32 matching replies (native control 24/24). The [benchmark cautions](../benchmarks/gateway_live_bench.json) identify different prefix-cache histories as a possible source of rounding differences. No cold-cache control isolated a cause.
- Only the 2,048- and 16,384-token sampled inputs in the [HiddenZK table](../paper/generated/tab_hiddenzk_scaling.tex) have three measurements each. The [generator](../paper/scripts/facts.py) groups runs by case, checks input hashes, then computes column medians and ranges. A single 48-token run per mode cannot establish which mode is faster.

## Sampled 8B chats

The [Blackwell service traces](../benchmarks/blackwell_history.json) record two DeepSeek-R1-Distill-Llama-8B chats at **T = 179/256**. Each used one FlashProve 2 batch and one 964-byte HiddenZK proof. The Mac client verified both chats. These are historical aggregates from a research build. Proof verification at this temperature is separate from applying a decision threshold. The stock single-reply rule only judges inexact replies at T = 0 or 1. The downloadable replay covers a separate **T = 0** H800 study.

| Turns | Hidden reasoning tokens | Guest instructions | HiddenZK proving (wall s) | Mac verification (s) |
|---:|---:|---:|---:|---:|
| 16 | 5,176 | 18,384,338 | 287.5 | 24.2 |
| 32 | 8,423 | 32,858,599 | 282.6 | 54.0 |

Each row is a single run. The instruction count covers the whole guest. Proving time covers HiddenZK alone. On the longer trace, FlashProve 2 also waited 1,078.09 seconds for locks. The site runner measured the time spent acquiring exclusive file locks before launching FlashProve 2. The aggregate does not identify the lock holder. The prover and vLLM could not fit on that GPU together.

**What LinearSplit saves.** Across 13,599 sampled reasoning tokens, the [guest](../hidden-zk/core/src/check.rs) needs 13,599 [noise compressions](../hidden-zk/core/src/noise.rs). Scanning a 128,256-entry vocabulary inside the guest at those same positions would require 13,599 × 8,016 = 109,009,584. These are operation counts for the noise term. The client still scans the vocabulary. The [layout comparison](#prefix-sharing-and-the-historical-experiments) measures prefix sharing.

To measure elapsed savings, run both guest implementations on identical signed tokens, seeds and verifier inputs with the same hardware and build settings. Check that the scores agree and both proofs verify with their respective keys. Report guest instructions, GPU time, CPU wrapping, client time and wall time separately, including failed runs. No full-scan timing is available here.

## Adversarial and fault tests

All [60 toy-model cases](../benchmarks/adversarial_matrix.json) behaved as expected with access to the provider’s signing key. The 54 refusals include **49** client audit rejections and **five** cases tested directly at the guest or proof verifier. For example, moving a token from private reasoning into the visible reply preserved the tape but failed the client’s boundary check.

The remaining **six** cases deliberately supplied two truncated proofs, two missing proofs, an unpinned profile and an unlisted signing key. Each returned `FAULT_OR_UNSETTLED`. The client withholds acceptance without inferring fraud from incomplete evidence. No false claim passed.

Native Rust and WASM each rejected one mutation at each of 964 proof bytes and 32 public-value bytes, for **1,992 checks across 996 positions**. This tests the protocol and implementations under a toy key. The [historical controls](#prefix-sharing-and-the-historical-experiments) used separate research keys.

## Short answers after long reasoning

In the H800 study, the [single-reply rule](ENGINEERING.md#a-worked-example-from-the-8b-study) accepted 29 of 40 replies from altered configurations. All ten 4-bit grades were weaker than their paired BF16 grades. At those lengths grade 5 qualified by equality. Eight received grade 5, one grade 4 and one grade 6.

The [float32 proxy study](../benchmarks/score_t07.json) asks how a short answer affects a group score. At T = 179/256, adding 960 original reasoning tokens to 47 examples with 3B endings reduced the pooled price from 28.0 to 5.58, below 7.75. The separate far-token check still rejected those groups. With all reasoning included in a different sample, 98.4% of resampled groups passed for both BF16 and NF4 endings. The endings alone were too short for the 64-token average length requirement.

In the full 3B tail sample, the model read the reasoning delimiter as text. The study excluded 61 of 237 immediate endings and assigned zero gap to the first token of each remaining continuation to model an aligned separator. These conditional results cannot estimate the raw substitution rate. The proxy uses extended temperature thresholds and generates no proofs. Its separate T = 1 result of zero passes in eight NF4 groups of 30 changes the quantizer, decoding and decision rule relative to the H800 study. It cannot establish how grouping alone would affect those W4A16 replies.

## Deployment choices

[FlashProve 2, Section 9](https://www.anthropic.com/research/progress-on-flashprove) raises five research directions and then asks how to deploy provable inference. I address the four design decisions in that deployment discussion. They are choices in a research implementation, not a production qualification.

| Decision | What a customer or operator does | Evidence and remaining trust |
|---|---|---|
| Publish the model commitment | The provider exports a profile. The customer pins a digest and verification material before sending data. | [Profile checks](../client/fl2serve_client/profile.py). An external party must tie the commitment to the model name. |
| Select requests | Sign the stream first. Challenge a retained ID or use a client-selected sample. A nested chat requires all its turns. | [Selection](../client/fl2serve_client/challenge.py) and [gateway](../gateway/fl2serve/audit.py). A signature alone gives no model proof. Missing evidence stays unresolved. Review the [hard quota](../gateway/fl2serve/store.py) separately from the sampling probability. |
| Place the prover | Separate low-latency delivery from subsequent FlashProve 2 and HiddenZK jobs. | [H800 study](../benchmarks/h800_8k_5arm/results.json) and [Blackwell studies](../benchmarks/blackwell_history.json) used different single-card research builds. Neither demonstrates a concurrent production fleet. |
| Decide when and how to verify | Check delivery on receipt. Later, rebuild the public statement on CPU and verify both proof layers. | [Python](../client/fl2serve_client/audit.py) and [Node/browser replay](../demo/js/pairs.mjs). The browser replay pins a subset of tokens for fixed examples. |

## Project goals and current coverage

The long-term target is a service that providers can operate continuously and customers can verify independently. Each new workload must preserve the applicable upstream guarantees. A successful demonstration on one configuration does not establish parity on another.

| Goal | Evidence in this preview | What would establish broader coverage |
|---|---|---|
| Keep the service interface independent of the model | The [profile](../client/fl2serve_client/profile.py) carries tokenizer, template, context limits, sampling settings and cryptographic material. The gateway and client share a delivery protocol. | Validate each converter, model, decoding mode and context range with matching keys and end-to-end evidence. Compare with FlashProve 2 at the same guarantee. |
| Give customers control over verification | A retained delivery can be challenged by ID. The client can draw a sample. The replay checks a whole fixed set. | Compare full verification, targeted challenges and random audits on the same traffic. Preserve distinct verdicts for exact matches, bounded scores, failed checks and missing evidence. |
| Preserve private context across real conversations | HiddenZK checks private spans. The historical nested build shares prompt rows within a batch. | Demonstrate large conversations across batches, with retention, isolation and independent replay. |
| Keep serving while audits arrive | Separate measurements cover streaming, proof jobs and queue delays. | Measure useful completed replies, deadlines, recovery and total cost under concurrent load with an independent operator. Include empty replies, retries and missing proofs. |

A model change leaves the sequence of customer actions intact. It can still change token boundaries, supported sampling, reference arithmetic, keys and the cost of a proof. A customer must pin the new profile before relying on it. The protocol currently depends on FlashProve 2's statement and scoring rules.

An operator can also [reserve dispute capacity](../gateway/fl2serve/admission.py) and grant a specific selection for a named customer. It is disabled by default. The [budget check](../gateway/fl2serve/store.py) runs before the queue reservation. With no prior spending, a 5% quota needs 20,000 served tokens in the same window to admit one 1,000-token challenge without burst credit. A reserved slot alone cannot guarantee a dispute. The customer should log selections, rejected admissions, outstanding challenges and completed audits. The [invoice checker](../client/fl2serve_client/billing.py) can match a bill to a receipt without a proof. It does not implement the full challenge-history semantics of the Lean specification.

### Agent cost sensitivity

The [batch scheduler](../gateway/fl2serve/audit.py) keeps a nested batch within one client because its layout reveals chat structure. In the [cost model](../benchmarks/fleet_cost_model.py), let s be the effective fraction of flat FlashProve 2 work saved by prefix sharing and u the fraction of paid slot capacity used. Scale the FlashProve 2 component by (1 − s) / u. HiddenZK has its own batch size. The gateway cost stays fixed.

For the 30-turn agent at the 60× baseline, assume one chat per hidden proof and 50% savings before unused capacity. The [scenario grid](../benchmarks/fleet_cost.json) gives the following additional GPU time over serving.

| Paid slot occupancy | 1% coverage | 5% coverage |
|---:|---:|---:|
| 100% | +31.4% | +155.2% |
| 50% | +61.4% | +305.2% |
| 25% | +121.4% | +605.2% |

Half occupancy cancels the assumed FL2 savings. The main table assumes 64 requests per hidden proof, which explains the small remaining difference. These scenarios do not transfer the 32-turn chat timings to the agent workload. They exclude queueing, CPU wrap time and discrete scheduling effects.

## Other research directions

| FlashProve 2 question | Scope here |
|---|---|
| Native inference agreement | I measure deviation and detection limits using FlashProve 2's score. Exact agreement for arbitrary native execution remains open. |
| Proofs of evaluation | I linked evaluation and customer records under one commitment in a [separate study](#from-evaluation-to-service). The dataset, test runner, labels and aggregate benchmark score are outside the proof. |
| Private AI auditor | HiddenZK handles private token spans. An agent reading private data and proving its tool calls would need additional machinery. |
| Provable training | The profile begins at committed weights. It says nothing about training history. |
| Excluding undeclared computation | A receipt and score cannot establish what other work a server did. |

## Whole replies and individual tokens

The [matched study](https://github.com/s-JoL/FlashProve-Serve/blob/8c988464c2ad5dfccdce7574a9c6b99e03ecfcfa/online/comparison.json) checks a separate set of 58 receipts. Two continuations were unchanged. The other 56 split as follows.

| Receipts | Count | Local disagreements | Alerts |
|---|---:|---:|---:|
| Edited, within the whole-reply limit | 11 | 11 | 10 |
| Edited, over the limit | 2 | 2 | 2 |
| Untreated | 43 | 3 | 0 |

The retrospective K > 0 screen flagged the same twelve edits but did not identify the reference token.

The [single-token checker](https://github.com/s-JoL/FlashProve-Serve/tree/v2.0.4/answer-audit/online) compares a delivered token and an alternative at the same fixed prefix. Its extra proof can identify a conditional disagreement. It cannot identify the backend. A separate 40-pair routing study measured 34 local mismatches and 31 alerts on the 3B route, versus one mismatch and zero alerts for the 8B controls. [Inspect both studies](https://s-jol.github.io/FlashProve-Serve/demo/comparison/index.html#matched). These samples do not enter the 50-request H800 results.

## From evaluation to service

In [two H800 exercises](../benchmarks/evaluation_link.json), the same operator played evaluator, provider and customer. Within each exercise the evaluator checked five replies before the customer submitted 100 requests. Five customer IDs were selected after signing. The same committed reference was used for both stages.

| Exercise | Evaluation records verified | Customer records verified | Original substitution arm |
|---|---:|---:|---|
| First | 5/5 | 0/5 selected | Outside this exercise |
| Second | 5/5 | 5/5 selected | 0/5, provider errors |

The first customer's hidden proof job stopped at a memory limit. The second exercise reached 10 of 15 planned proofs. A separate exploratory substitution produced five verified but truncated replies with no visible answer. It does not replace the failed arm. In each exercise the other 95 customer records have only delivery evidence. Aggregate counts are provided for context, without the private requests.

## Code and evidence by layer

Start with [FlashProve 2, version 0.20.0](https://github.com/anthropics/FlashProve/tree/c0b901329435f3060a9b98720529ef1d5575ae69). FlashProve 2 already supports [serving](https://github.com/anthropics/FlashProve/blob/c0b901329435f3060a9b98720529ef1d5575ae69/run/service.py), [reply and group rules](https://github.com/anthropics/FlashProve/blob/c0b901329435f3060a9b98720529ef1d5575ae69/client/src/road/rule.rs) and [tree layouts](https://github.com/anthropics/FlashProve/blob/c0b901329435f3060a9b98720529ef1d5575ae69/functions/ends/layout.py). The following links distinguish the extensions from the baseline.

| Question | Implementation | What to check |
|---|---|---|
| Can the customer recover the original token boundaries? | [Stream framing](../gateway/fl2serve/wire.py), [reconstruction](../client/fl2serve_client/stream.py) | [Visible bytes](../lean/FlashProveServe/VisibleBytes.lean) and [framing](../lean/FlashProveServe/VisibleFrames.lean) |
| Which work stays private? | [Public scalar](../client/fl2serve_client/scalar.py), [guest check](../hidden-zk/core/src/check.rs), [noise lookup](../hidden-zk/core/src/noise.rs) | [Split equivalence](../lean/FlashProveServe/LinearSplitEquivalence.lean), [wrapper configuration](../benchmarks/hidden_zk_zk_option.json) |
| Can a provider shift a token between hidden and visible counts? | [Boundary checks](../client/fl2serve_client/audit.py), [bill](../client/fl2serve_client/billing.py) | [Reasoning length](../lean/FlashProveServe/ReasoningTape.lean), [customer bill](../lean/FlashProveServe/CustomerBill.lean), [toy adversarial suite](../benchmarks/adversarial_matrix.json) |
| How does sampling reach vLLM? | [Triton kernel](../gateway/vllm_noise/fl2_noise/kernel.py) | [Online measurements](../benchmarks/gateway_live_bench.json) exclude proof generation. The [temperature study](../benchmarks/score_t07.json) uses proxy scores. |
| How do turns share history? | [Grouping](../gateway/fl2serve/audit.py), [offset export](../patches/flashprove2-v2/nested/0001-export-depths.patch), [client correction](../client/fl2serve_client/scalar.py#L172) | [Nested theorem](../lean/FlashProveServe/NestedSplitEquivalence.lean#L744) and [client tests](../client/tests/test_nested.py) |

## Prefix sharing and the historical experiments

Three quantities can look alike. The signed `cached` field reports what the serving engine says it reused. The verified layout tells the client which **proof rows** two turns share within a batch. Reusing an authenticated KV state across separate audits remains open.

The [December 24 aggregates](../benchmarks/blackwell_history.json) identify the engineering revision and SHA-256 digests of the source reports. These are historical measurements on an RTX PRO 6000 Blackwell with ECC off and research keys. The public checkout contains the client math, export patch, [nested guest source](../hidden-zk/nested/guest/src/main.rs), [statement](../hidden-zk/nested/core/src/check.rs), [wire format](../hidden-zk/PROTOCOL.md#11-version-2-the-turns-of-a-chat) and formal model. It omits the historical version-2 verifier binary, GPU port, site setup and raw chat bundles. Treat the numbers as reported measurements. Running the H800 replay cannot reproduce them.

| Turns | Layout | Proof rows | Warm FlashProve 2 batch time | FlashProve 2 including loading and trials |
|---:|---|---:|---:|---:|
| 16 | Independent histories | 28,768 | 83.3 s | 185.9 s |
| 16 | Shared | 8,096 | 59.7 s | 201.6 s |
| 32 | Independent histories | 60,864 | 166.4 s | 270.1 s |
| 32 | Shared | 14,624 | 59.7 s | 204.5 s |

Each comparison re-proved the same recorded tokens with my patched engine. The flat baseline put each turn in its shortest fitting slot class. The table excludes serving, lock waits and HiddenZK. In the separate 32-turn service trace, HiddenZK alone took 282.6 s. All 32 turns verified, but one exhausted its budget before any visible answer. The 59,483 cumulative tokens include repeated prompts. The longest turn was 2,963 tokens.

Other records in the same file have different denominators.

- **Live selection.** The client drew five of 100 requests. The run had failed attempts and a repeat challenge. The five were ready 814 seconds after the first challenge. The client reported six verified requests overall, including a separate request.
- **Context and model coverage.** One 7,791-token R1 request verified. The same study records both a failed chat and a four-turn recovery after aligning token IDs. See the model-specific checks below.
- **Negative controls.** A separate exercise with real proofs accepted 16 controls and rejected 64 altered claims. These earlier receipts required separately pinned keys. Keep this distinct from the 60-case toy suite.

## Model adaptation

The client pins each profile separately. The [converter check](../benchmarks/fl2_patch_compat.json) tested 46 combinations of model, template and specification on 21 models. FlashProve 2 `member` passed 9 combinations before the patch and 35 afterwards. The number of models with at least one pass rose from 5 to 18. These are preflight results. The current [gateway](../gateway/fl2serve/model.py) and [client](../client/fl2serve_client/tokens.py) require compatible ByteLevel BPE tokenizers.

**R1.** In the [historical reports](../benchmarks/blackwell_history.json), checkpoint and key disagreed about two token numbers. Of 320 recorded requests, 35 contained one of them. After aligning the prepared tokenizer, gateway ID mapping and sampler with the key, all four turns of a new chat containing the affected ID verified. This test exercises the fix. It does not retroactively validate the failed chat.

**Qwen3-4B.** FlashProve 2 supplied QK-Norm. Serve adapted conversion and [GPU grouping](https://github.com/s-JoL/FlashProve-Serve/blob/3240a2a9d4e3426d3be5564e5f0d64c1cdc349be/answer-audit/provider/patches/flashprove2-v2/qknorm/0005-factors-on-the-card.patch). On the same 24,552 positions, first-choice disagreement with float32 fell from 23.27% without the GPU fix to 0.5661% with it. Two live requests (331 and 283 total tokens) verified under a research profile with room for 996 tokens. The second exercised a remapped ID. Re-proving one recorded batch of 63 requests five times in a single FlashProve 2 process took 61.934 s median per batch. This excludes other stages of the service.

**Shared prefixes.** Upstream FlashProve 2 already nests complete earlier text. A template that drops earlier reasoning can preserve only part of that text. Serve shares this common part up to the previous prompt boundary and adjusts the equation at the first unshared token. The recorded Mac client took 24.2 and 54.0 seconds for the 16- and 32-turn chats respectively.

## Reading the archived scores

Use the integer fields for arithmetic. In historical H800 exports, `mean_gap_nats_at_most` was rounded to nearest and can round down. The current SDK and blind page round the clipped mean bound G / (1024 × reply length) upwards for display. An over-limit score supplies no useful bound. In the historical [temperature study](../benchmarks/score_t07.json), the prose definition of `priced_mean` conflates the grade-six certificate cap of 704n in 1/256-nat units with its group price. The [implemented price](../paper/scripts/facts.py) at grade six is min(704n, 32(n + 128)). I preserve the original exports.

## Reproduce the checks

The [CI workflow](../.github/workflows/ci.yml) runs CPU checks on pull requests and pushes to main. It regenerates the paper tables and checks for drift. GPU proving and the large replay archive are separate.

From the repository root, use Python 3.11+, Lean 4.34 via elan, and Node 22.12+. The [replay guide](../demo/README.md) lists the additional files needed for the 8B checks.

```sh
python3 -B lean/audit.py
python3 -B paper/scripts/facts.py
tectonic -X compile paper/main.tex
node demo/test.mjs
python3 eval/paired.py
(cd benchmarks && python3 -m unittest test_fleet_cost_model)
```

The PDF uses checked-in figures. To regenerate the research plots, run `python3 paper/scripts/make_figures.py` with NumPy and Matplotlib. The script also writes a promotional image. Use a scratch copy to preserve the release artwork.

For the client and Rust tests, use a Python environment with the client extras and a Rust toolchain.

```sh
python3 -m pip install -e 'client[prompt,fast,test]' -e 'gateway[test]' openai
(cd client && python3 -m pytest tests)
(cd gateway && python3 -m pytest tests)
(cd hidden-zk/tests && cargo test --release --locked)
(cd hidden-zk/nested && cargo test --release --locked)
(cd hidden-zk/verifier && cargo test --release --locked && cargo build --release --locked)
node --test hidden-zk/tests/wasm.mjs
```

Client integration tests need external binaries via `FL2SERVE_VERIFIER` and `FL2SERVE_FL2HZ`, a matching FlashProve 2 checkout via `FL2SERVE_FL2` and a [prepared fixture](../client/tests/test_real_tools.py) via `FL2SERVE_REAL_AUDIT`. Some gateway tests need the R1 tokenizer via `FL2SERVE_MODEL`. Check the skip summary.

The nested Rust tests run the guest statement natively against the Python client's 14-turn toy input. They check its expected digest and reject a missing input and an altered opening. This runs no SP1 prover. Optional Python integration tests require the [external tools and fixture](../client/tests/test_real_tools.py) and a version-2 capable verifier for nested chats.

The [Lean audit](../benchmarks/lean_audit.json) checks compiled specification declarations. The Python, Rust, GPU code and full composed protocol are outside this formal guarantee.
