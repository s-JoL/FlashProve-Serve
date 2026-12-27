# FlashProve-Serve

**Bringing verifiable inference to real-world LLM APIs**

[**Project website**](https://s-jol.github.io/FlashProve-Serve/) · [Verify a reply in your browser](https://s-jol.github.io/FlashProve-Serve/hidden.html) · [Paper PDF](https://s-jol.github.io/FlashProve-Serve/paper.pdf) · [Code walkthrough](docs/ENGINEERING.md) · [Download the proofs](https://github.com/s-JoL/FlashProve-Serve/releases/latest) · [中文](https://s-jol.github.io/FlashProve-Serve/zh.html)

**Did you get the model you paid for?** Repeating yesterday’s prompt only tests the service you get today. FlashProve-Serve lets you **audit the reply you actually received**.

A provider puts a gateway in front of vLLM and signs each streamed reply. The customer saves the record, chooses which replies to challenge later and checks the proofs locally. Each proof bounds how far the recorded token choices deviate from the model agreed on before the call.

[Anthropic’s FlashProve 2](https://www.anthropic.com/research/progress-on-flashprove) supplies the scoring rule and batch proofs. FlashProve-Serve adds the signed delivery record, checks for private prompts and reasoning, and reuse of shared conversation prefixes. The same customer workflow has been verified with DeepSeek-R1-Distill-Llama-8B and Qwen3-4B.

## Try a recorded audit

[![A reply with 64 public tokens and 572 private reasoning tokens. Open the browser verifier.](paper/figures/hero_x_card.png)](https://s-jol.github.io/FlashProve-Serve/hidden.html)

[**Verify the count**](https://s-jol.github.io/FlashProve-Serve/hidden.html) in your browser. The provider reported 636 reply tokens. Only 64 were public, including stream controls. Can you check the other 572 without reading them? No account, GPU or model weights required.

[**Remove one proof**](https://s-jol.github.io/FlashProve-Serve/remove.html) from the same record. The signature and batch proof still verify, but the client can no longer establish the private count or this reply’s score. Restore the proof and you can verify the score again. **The score is over the limit.** A valid proof can give the customer evidence of a failed check.

The provider must sign the original stream. An arbitrary chat transcript lacks that evidence.

| What do you want to check? | Where to start |
|---|---|
| Can the same code get different audit results? | [Compare two version sorters](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06) or [inspect a bug that passed the audit](https://s-jol.github.io/FlashProve-Serve/compare.html#Q08). |
| How would I integrate this with a service? | [Customer client](client/README.md) · [Provider gateway](gateway/README.md) · [Wire protocol](hidden-zk/PROTOCOL.md). Live audits require a configured prover and keys. |
| What does the proof establish? | [Technical walkthrough](docs/ENGINEERING.md) · [Paper](https://s-jol.github.io/FlashProve-Serve/paper.pdf) · [Lean specifications](lean/FlashProveServe) · [Evidence and limitations](docs/EVIDENCE.md). |
| Can I check a single disputed token? | [Inspect 58 receipts](https://s-jol.github.io/FlashProve-Serve/demo/comparison/index.html#matched) or [run the single-token study](https://github.com/s-JoL/FlashProve-Serve/tree/main/answer-audit/online). |

## Quick Start

**From the [replay archive](https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0/FlashProve-Serve-replay.zip)** (about 239 MB), compare the file with [SHA256SUMS](https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0/SHA256SUMS), extract it, and enter `FlashProve-Serve/`. Node 22.12+ runs both proof layers offline with no package installation.

```sh
node demo/verify.mjs T06 T08   # six records, three deployments per task
node demo/verify.mjs           # all 30 records
```

The full run verifies 30 records. Of ten replies per configuration, **zero from the original model, one from the 4-bit model and all ten from the smaller model** exceeded the limit.

**From Git**, run these commands at the repository root. The [small source archive](https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0/FlashProve-Serve-source.zip) opens directly to the same project. Both omit the large 8B batch proofs.

```sh
node demo/test.mjs       # toy batch, both verifiers and negative controls
python3 demo/replay.py   # run four saved program examples
python3 eval/paired.py   # recount the 29 matched outcomes
```

[Local browser instructions and archive contents](demo/README.md) · [Rebuild the paper and run checks](docs/EVIDENCE.md#reproduce-the-checks)

## What the customer learns

The customer needs independent evidence connecting the provider’s model commitment to the advertised weights. A score cannot identify the backend, establish how much computation ran, judge an answer or settle a price.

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

The gateway signs replies while serving traffic. A separate worker proves the selected records later. The verifier reconstructs the public part of each check from the customer’s own copy.

![The gateway signs the stream. A separate job generates evidence. The customer rebuilds the public statement locally.](paper/figures/fig_arch_split.png)

- **Private context.** We split the final calculation into public and private terms (LinearSplit). The customer scans the vocabulary locally. A zero-knowledge proof (HiddenZK) covers the private terms. For sampled reasoning with 128,256 vocabulary entries, computing the noise term inside the proof takes one BLAKE2b compression per hidden token instead of 8,016. The greedy demo skips this term. In the five-condition study each group of ten requests shared a 964-byte HiddenZK proof in addition to the FlashProve 2 proofs.
- **Shared history.** Reusing prompt rows for the same 32 turns reduced warm FlashProve 2 proving time from 166.4 to 59.7 seconds. The Mac client verified the chat in 54 seconds. Including startup reversed the gain for 16 turns. [Both comparisons](docs/EVIDENCE.md#prefix-sharing-and-the-historical-experiments)
- **Model support.** Changing models can require new conversion rules, kernels and keys. Across 21 models, our converter patch raised the number of configurations passing initial checks from 9 of 46 to 35 of 46. Each still needs numerical validation and proving. [Model-specific requirements](docs/EVIDENCE.md#model-adaptation)

**A verifier can pass while an important privacy setting is off.** In the SP1 v6.10.0 wrapper we examined, both the default and patched prover produced proofs that verified under the same key. The [wrapper patch](hidden-zk/prover/patches/gnark_stat_zk.patch) enables statistical zero knowledge. A [controlled comparison](benchmarks/hidden_zk_zk_option.json) checks the change in randomness and commitments. The [120 Lean theorems](benchmarks/lean_audit.json) cover selected specification properties, including both splits. They do not certify the deployed stack.

## What would it cost to operate?

[Online delivery](benchmarks/gateway_live_bench.json) retained 99.5% of generated-token throughput at concurrency 64 without inline proofs. Every request hit the 256-token cap. In a separate, longer test, 384/384 gateway replies and 382/384 native replies reached nonempty text.

[Proving ten requests](benchmarks/h800_8k_5arm/results.json) took 11.2 minutes on average. Offline verification averaged 0.71 seconds per request. [Fleet projections](benchmarks/fleet_cost.json) put additional GPU time at 6.1–11.4% for a 1% token audit budget on single-turn workloads under one prefill baseline. For a 30-turn agent workload with a different baseline, the projection rises to 61.3%. Concurrent production costs remain unmeasured.

Customers must track selection, quota admission and completion separately. An invoice can match a signed receipt while the proof is missing. [Audit policy and open questions](docs/EVIDENCE.md#project-goals-and-current-coverage)

---

**[Liang Song](mailto:sl12160010@gmail.com)** · Independent research in inference systems and verifiable computation. I welcome technical questions, independent reproductions and research collaborations.

The [single-token study](https://github.com/s-JoL/FlashProve-Serve/tree/main/answer-audit) preserves the original files and checksums. Its guides use `FL2` for FlashProve 2. Run their commands from `answer-audit/` unless a guide specifies a different directory.

[Evaluation-to-API study](docs/EVIDENCE.md#from-evaluation-to-service) · [License](LICENSE) · [Notices](THIRD_PARTY.md) · Built with Llama. Independent of Anthropic.
