# FlashProve-Serve

**Bringing verifiable inference to real-world LLM APIs**

[**Project website**](https://s-jol.github.io/FlashProve-Serve/) · [Verify a reply in your browser](https://s-jol.github.io/FlashProve-Serve/hidden.html) · [Paper](paper/main.pdf) · [Code walkthrough](docs/ENGINEERING.md) · [Download the proofs](https://github.com/s-JoL/FlashProve-Serve/releases/tag/v2.0) · [中文](https://s-jol.github.io/FlashProve-Serve/zh.html)

**Did you get the model service you paid for?** An API can label a reply with any model name. Rerunning your prompt a week later only tests the service you get that day.

FlashProve-Serve gives providers a gateway in front of vLLM and customers a way to **audit a reply they already received**. Before the call, the customer fixes the model and settings to check. They save the signed stream and choose which replies to audit later. The provider proves a bound on how far the recorded token choices deviate from the committed model. The customer checks it locally, even when the system prompt and reasoning stay private.

[![Verify 636 reply tokens, including 572 private reasoning tokens, in your browser](paper/figures/hero_x_card.png)](https://s-jol.github.io/FlashProve-Serve/hidden.html)

**Try removing one proof.** [Open the same reply](https://s-jol.github.io/FlashProve-Serve/remove.html), verify it, then remove Serve’s proof. The signature and FlashProve 2 batch still pass. The customer can no longer verify the hidden count or the individual score. Restore the proof and the score verifies. **It still exceeds the limit.**

This is a local replay of a real experiment. No account, model weights or GPU required. The 64 public tokens include stream controls. A provider has to participate from the start. You cannot paste in an arbitrary API transcript.

## Explore the evidence

- **How an audit differs from a code test.** [Compare two identical Python functions](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06) whose replies received different grades. Then [inspect the bug that passed the audit](https://s-jol.github.io/FlashProve-Serve/compare.html#Q08).
- **An integration.** See the [Python client](client/README.md), [vLLM gateway](gateway/README.md), [wire protocol](hidden-zk/PROTOCOL.md) and [single-token audit toolkit](https://github.com/s-JoL/FlashProve-Serve/tree/main/answer-audit/provider). The gateway needs a prepared proving site and keys for live audits.
- **The research.** Read the [paper](paper/main.pdf), follow [one equation from the client to the proof](docs/ENGINEERING.md), or inspect the [Lean specifications](lean/FlashProveServe) and [evidence by claim](docs/EVIDENCE.md).

## Quick Start

**From the [replay archive](https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0/FlashProve-Serve-replay.zip)** (about 239 MB), compare the file with [SHA256SUMS](https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0/SHA256SUMS), extract it, and enter `FlashProve-Serve/`. Node 22.12+ runs both proof layers offline with no package installation.

```sh
node demo/verify.mjs T06 T08   # six records, three deployments per task
node demo/verify.mjs           # all 30 records
```

Expect 30 verified records. Among ten replies per deployment, **0 original, 1 quantized and 10 substituted** exceeded the single-reply limit. A verified proof authenticates the score. The rule then interprets it.

**From Git**, run these commands at the repository root. The [small source archive](https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0/FlashProve-Serve-source.zip) opens directly to the same project. Both omit the large 8B batch proofs.

```sh
node demo/test.mjs       # toy batch, both verifiers and negative controls
python3 demo/replay.py   # run four saved program examples
python3 eval/paired.py   # recount the 29 matched outcomes
```

[Local browser instructions and archive contents](demo/README.md) · [Rebuild the paper and run checks](docs/EVIDENCE.md#reproduce-the-checks)

## What the customer learns

The proof bounds how far the recorded token choices deviate from a committed reference. You need a trusted link between that commitment and the advertised model. A score cannot identify the backend, establish how much computation ran, judge an answer or settle a price.

[![Ten tasks per configuration. Original 0, smaller model 10, 4-bit 1 over the limit.](paper/figures/experiment.png)](https://s-jol.github.io/FlashProve-Serve/compare.html#ten)

In our [five-condition study](benchmarks/h800_8k_5arm/results.json), we audited the same ten programming tasks under each configuration. We used greedy decoding, an 8B reference and a single H800 with a research key. We controlled the service and recorded the routes. We did not test commercial APIs.

| Service configuration | Programs passing tests | Replies over the FlashProve 2 limit |
|---|---:|---:|
| Original 8B model (bfloat16) | 10/10 | 0/10 |
| 4-bit weights, 16-bit activations | 9/10 | 1/10 |
| Smaller model (1.5B parameters) | 6/10 | 10/10 |
| Changed system prompt, scored under the original commitment | 9/10 | 0/10 |
| Reasoning cut at 128 tokens | 10/10 | 0/10 |

With 4-bit weights, only the version sorter (T06) exceeded the score limit. Only the role lookup (T08) failed its code tests. All 50 audits verified. The first three rows have complete downloadable replays. [See the other two rows, 40 negative controls and selection limits](docs/EVIDENCE.md#what-the-recorded-results-can-establish).

**Can a single token disagree even when the reply passes?** Yes. In a [separate study of 58 receipts](https://s-jol.github.io/FlashProve-Serve/demo/comparison/index.html#matched), 11 of 13 deliberately edited replies passed the whole-reply rule. A check at a specific prefix certified a different token choice on all 11. Three of 43 untreated controls also had local disagreements. Numerical differences can matter. [Earlier report and controls](https://github.com/s-JoL/FlashProve-Serve/blob/8c988464c2ad5dfccdce7574a9c6b99e03ecfcfa/paper/main.pdf)

## How it works across models and workloads

[FlashProve 2](https://www.anthropic.com/research/progress-on-flashprove) supplies the reference computation, batch proof and score. Serve binds the original stream to that computation, supports customer selection after delivery and extends the final check to private spans and shared history.

![The gateway signs the stream. A separate job generates evidence. The customer rebuilds the public statement locally.](paper/figures/fig_arch_split.png)

- **Private context.** LinearSplit moves the vocabulary scan to the customer. For sampled reasoning with 128,256 vocabulary entries, computing the noise term inside the proof takes one BLAKE2b compression per hidden token instead of 8,016. The greedy demo skips this term. In the five-condition study each group of ten requests shared a 964-byte HiddenZK proof in addition to the FlashProve 2 proofs.
- **Shared history.** Reusing prompt rows for the same 32 turns reduced warm FlashProve 2 proving time from 166.4 to 59.7 seconds. The Mac client verified the chat in 54 seconds. Including startup reversed the gain for 16 turns. [Both comparisons](docs/EVIDENCE.md#prefix-sharing-and-the-historical-experiments)
- **Model support.** The same workflow verified requests under R1-Distill-Llama-8B and Qwen3-4B profiles. Across 21 models the converter patch increased passing configuration checks from 9/46 to 35/46. These preflight checks precede numerical validation and proving. [Model-specific requirements](docs/EVIDENCE.md#model-adaptation)

**A verifier can pass while an important privacy setting is off.** In the SP1 v6.10.0 wrapper we examined, both the default and patched prover produced proofs that verified under the same key. The [wrapper patch](hidden-zk/prover/patches/gnark_stat_zk.patch) enables statistical zero knowledge. A [controlled comparison](benchmarks/hidden_zk_zk_option.json) checks the change in randomness and commitments. The [120 Lean theorems](benchmarks/lean_audit.json) cover selected specification properties, including both splits. They do not certify the deployed stack.

## What would it cost to operate?

[Online delivery](benchmarks/gateway_live_bench.json) retained 99.5% of generated-token throughput at concurrency 64 without inline proofs. Every request hit the 256-token cap. In a separate, longer test, 384/384 gateway replies and 382/384 native replies reached nonempty text.

[Proving ten requests](benchmarks/h800_8k_5arm/results.json) took 11.2 minutes on average. Offline verification averaged 0.71 seconds per request. [Fleet projections](benchmarks/fleet_cost.json) put additional GPU time at 6.1–11.4% for a 1% token audit budget on single-turn workloads under one prefill baseline. For a 30-turn agent workload with a different baseline, the projection rises to 61.3%. Concurrent production costs remain unmeasured.

Customers must track selection, quota admission and completion separately. An invoice can match a signed receipt while the proof is missing. [Audit policy and open questions](docs/EVIDENCE.md#project-goals-and-current-coverage)

---

**[Liang Song](mailto:sl12160010@gmail.com)** · Independent research in inference systems and verifiable computation. I welcome technical questions, independent reproductions and research collaborations.

[Evaluation-to-API study](docs/EVIDENCE.md#from-evaluation-to-service) · [License](LICENSE) · [Notices](THIRD_PARTY.md) · Built with Llama. Independent of Anthropic.
