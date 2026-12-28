# FlashProve-Serve

**Verifiable inference infrastructure for LLM APIs**

[Liang Song](mailto:sl12160010@gmail.com) · [Project site](https://s-jol.github.io/FlashProve-Serve/) · [Paper](https://s-jol.github.io/FlashProve-Serve/paper.pdf) · [Run an audit](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06) · [System design](docs/ENGINEERING.md) · [中文](https://s-jol.github.io/FlashProve-Serve/zh.html)

**Did you get the model you paid for?** If an API changed overnight, repeating yesterday’s prompt only tells you what it serves today. FlashProve-Serve lets you choose a reply you already received and check how closely it agrees with the model you signed up for.

I built a gateway for vLLM, a customer client and a separate proof service. The gateway signs streamed deliveries. The customer selects which ones to audit, and the provider can schedule proofs after generation. The customer verifies the results locally.

[![One customer protocol across model profiles. The gateway signs the stream, the customer selects a saved request, the provider proves it and the customer verifies locally.](site/service.svg)](docs/ENGINEERING.md)

## What stays the same when the model changes?

The customer follows the same steps across deployments. **The model profile carries the differences.** A new checkpoint can require new token mappings, numerical conversions, kernels and verification keys. Customers pin the matching profile before sending requests.

I tested this workflow with **DeepSeek-R1-Distill-Llama-8B** and **Qwen3-4B**. The 8B study verified 50 deliveries across five configurations. Two live Qwen requests verified in a separate study. [Which models were tested and how](docs/EVIDENCE.md#model-adaptation)

[FlashProve 2](https://www.anthropic.com/research/progress-on-flashprove) supplies the reference computation, scoring rule and batch proofs. Serve connects them to the original API delivery, handles private context and reuses shared portions of conversations. An audit needs a participating provider and an independent link between the model name and its commitment. It bounds agreement with that reference. It cannot identify the machine that generated a reply or guarantee the answer is right.

## Try a customer audit

[**Verify two signed replies**](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06) · [Inspect ten coding tasks](https://s-jol.github.io/FlashProve-Serve/compare.html#ten) · [Remove one proof](https://s-jol.github.io/FlashProve-Serve/remove.html)

The same version-sorting function passed its tests twice. Only one reply met the agreed limit. Run both checks in your browser, then compare a case where [a buggy program still met the limit](https://s-jol.github.io/FlashProve-Serve/compare.html#Q08). These are recorded audits. No account, GPU or model weights required.

## Research and implementation

- **Choosing after delivery.** The [gateway](gateway/README.md) binds the request, model profile and stream to a signed record before the customer chooses. The [client](client/README.md) can challenge a retained request or sample across requests. If the provider withholds evidence, the client reports an unresolved audit.
- **GPU correctness.** A model can pass conversion and still disagree numerically. In a separate Qwen3-4B study, correcting how the GPU grouped differently scaled neurons reduced top-token disagreement with float32 from **23.27% to 0.5661%** on the same 24,552 positions. Two live requests verified under that research profile. [Recorded comparison](benchmarks/blackwell_history.json#L670-L697) · [Archived GPU patch](https://github.com/s-JoL/FlashProve-Serve/blob/3240a2a9d4e3426d3be5564e5f0d64c1cdc349be/answer-audit/provider/patches/flashprove2-v2/qknorm/0005-factors-on-the-card.patch)
- **Shared conversations.** Some chat templates drop old reasoning. I derived the correction needed to reuse the surviving prefix. For one 32-turn conversation, sharing rows reduced warm FlashProve 2 proving time from **166.4 to 59.7 seconds** on the same recorded tokens. This excludes serving and the private proof. In the 16-turn case startup costs reversed the saving. [Timings](docs/EVIDENCE.md#prefix-sharing-and-the-historical-experiments) · [Shared-prefix theorem](lean/FlashProveServe/NestedSplitEquivalence.lean#L744)
- **Private verification.** For a 128,256-token vocabulary, computing sampling noise inside the proof takes **one hash compression per hidden sampled token**, down from 8,016 for an in-proof scan. The client does the scan. This counts operations for one term. The greedy browser example skips sampling noise. [Derivation and Rust implementation](docs/ENGINEERING.md#2-linearsplit-moves-the-vocabulary-scan-out-of-the-private-proof) · [Equivalence proof in Lean](lean/FlashProveServe/LinearSplitEquivalence.lean#L363)
- **What a passing score can miss.** In a separate study, **11 of 13 edited replies** passed the whole-reply rule. An extra proof at a fixed prefix identified a different token choice in each of those 11. Three of 43 untreated controls also showed a local difference. Two further examples were unchanged continuations. [Inspect the 58 receipts](https://s-jol.github.io/FlashProve-Serve/demo/comparison/index.html#matched) · [Study and controls](docs/EVIDENCE.md#whole-replies-and-individual-tokens)

A [private reasoning example](https://s-jol.github.io/FlashProve-Serve/hidden.html) checks the count of 572 hidden tokens in a 636-token reply. Removing the private proof leaves the signed record intact but prevents the customer from verifying the full score.

## What changed under quantization?

I ran the same ten programming tasks under five configurations, with greedy decoding, a single H800 and a research key. The reference was DeepSeek-R1-Distill-Llama-8B. The experiment log supplies the route labels and test results. The proofs authenticate the scores.

| Configuration | Programs passing tests | Replies outside the limit | Complete public replays |
|---|---:|---:|---:|
| Original 8B model | 10/10 | 0/10 | 10 |
| 4-bit weights | 9/10 | 1/10 | 10 |
| Smaller-model route, logged as 1.5B | 6/10 | 10/10 | 10 |
| Changed system prompt | 9/10 | 0/10 | — |
| Reasoning capped at 128 tokens | 10/10 | 0/10 | — |

**All ten 4-bit replies received weaker grades. Only one crossed the limit.** That [version sorter](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06) contained exactly the same Python as the original. The [role lookup](https://s-jol.github.io/FlashProve-Serve/compare.html#Q08) returned a duplicate user and still met the limit. The score covers the whole reply, including private reasoning.

All 50 records verified in the study. CPU verification averaged **0.71 seconds per reply**. Proving ten took **11.2 minutes** on average. Each group of ten shared a 964-byte proof of the private contribution in addition to the FlashProve 2 proofs. [Measurements](benchmarks/h800_8k_5arm/results.json) · [Study design and limitations](docs/EVIDENCE.md#what-the-recorded-results-can-establish)

## Quick start

Download the [replay archive](https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0.2/FlashProve-Serve-replay.zip) (239 MB), check its [SHA-256 digest](https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0.2/SHA256SUMS), and open the extracted `FlashProve-Serve/` directory. Node.js 22.12 or later runs the checks offline without package installation.

```sh
node demo/verify.mjs T06 T08   # version sorting and role lookup, three configurations each
node demo/verify.mjs           # all 30 public records
```

Expect 30 verified records, with 0, 1 and 10 replies over the limit in the first three rows above. A Git checkout and the [smaller source ZIP](https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0.2/FlashProve-Serve-source.zip) omit the large batch proofs. Both support these examples.

```sh
node demo/test.mjs       # small teaching model, including changed and missing evidence
python3 demo/replay.py   # run the four saved programs
python3 eval/paired.py   # recount a separate 29-task comparison
```

## Explore the implementation

| Question | Evidence |
|---|---|
| How does a customer keep and challenge a streamed reply? | [Customer client](client/README.md) · [vLLM gateway](gateway/README.md) · [Protocol walkthrough](docs/PROTOCOL.md) · [Wire format](hidden-zk/PROTOCOL.md) |
| Can proof verification alone tell us which privacy option was used? | [Controlled comparison](benchmarks/hidden_zk_zk_option.json) · [SP1 wrapper change](hidden-zk/prover/patches/gnark_stat_zk.patch) |
| What changes for Qwen3-4B and other models? | [Numerical alignment and model-specific tests](docs/EVIDENCE.md#model-adaptation) |
| What would it cost to operate? | [Gateway measurements](benchmarks/gateway_live_bench.json) · [GPU cost projections](benchmarks/fleet_cost.json) · [Deployment questions](docs/EVIDENCE.md#project-goals-and-current-coverage) |
| How do I check the research? | [Browser and offline guide](demo/README.md) · [Rebuild the paper and run tests](docs/EVIDENCE.md#reproduce-the-checks) · [Lean specifications](lean/FlashProveServe) |

## Paper and related work

[**FlashProve-Serve · Bringing Verifiable Inference to Real-World LLM APIs**](https://s-jol.github.io/FlashProve-Serve/paper.pdf) · [Source and citation guide](paper/README.md) · [Research article](https://s-jol.github.io/FlashProve-Serve/en.html)

The earlier [FlashProve-Next](https://arxiv.org/abs/2611.33741v2) sampled parts of an execution trace. Serve lets customers select a signed delivery and check the score for the entire reply, including private reasoning.

[Earlier single-token study](https://github.com/s-JoL/FlashProve-Serve/releases/download/v1.0.0/FlashProve-Serve.pdf) · [Archived code](https://github.com/s-JoL/FlashProve-Serve/tree/main/answer-audit) · [Evaluation to deployment](docs/EVIDENCE.md#from-evaluation-to-service) · [License](LICENSE) · [Notices](THIRD_PARTY.md)

Built with Llama. Independent of Anthropic.
