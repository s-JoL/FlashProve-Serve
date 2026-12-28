# FlashProve-Serve

**How can you verify a model’s reply when most of its tokens are private?**

[Liang Song](mailto:sl12160010@gmail.com) · Independent research in inference systems and verifiable computation

[**Paper**](https://s-jol.github.io/FlashProve-Serve/paper.pdf) · [**Verify a reply**](https://s-jol.github.io/FlashProve-Serve/hidden.html) · [How it works](docs/ENGINEERING.md) · [Project site](https://s-jol.github.io/FlashProve-Serve/) · [中文](https://s-jol.github.io/FlashProve-Serve/zh.html)

My API reported **636 reply tokens**. Only 64 appeared in the public stream, including control tokens. You can verify the count of the other **572** in your browser without reading the reasoning.

[FlashProve 2](https://www.anthropic.com/research/progress-on-flashprove) checks a reply against a model the provider committed to. Its final client check needs every token of that request. **The expensive sum in the sampling check depends only on public inputs.** I split the equation so the client can scan the vocabulary even at hidden positions. The provider proves the private contribution in zero knowledge. I proved in Lean that the two parts recover the original score.

I built a gateway for vLLM that signs the delivery before the customer chooses what to audit. This lets a customer challenge yesterday’s reply even if the service has changed since then.

## Try a recorded audit

[Verify the count](https://s-jol.github.io/FlashProve-Serve/hidden.html) → [Remove one proof](https://s-jol.github.io/FlashProve-Serve/remove.html) → [Compare the two replies](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06)

Remove the proof for the private tokens. The signature and batch proof still verify, but the count and score for this reply become unresolved. Restore it and you can verify both again. **The count checks out. The score is outside the agreed limit.**

This replay needs no account, model weights or GPU. A live audit requires a participating provider and a trusted link between the advertised model and its commitment. A score measures agreement with that reference. It cannot identify the hardware or guarantee a correct answer.

## Research results

[![Sampling noise inside the private proof, 8,016 hash compressions reduced to one per hidden sampled token. The client still scans the vocabulary.](paper/figures/linear_split.png)](docs/ENGINEERING.md#2-linearsplit-moves-the-vocabulary-scan-out-of-the-private-proof)

- **Private verification.** For a 128,256-token vocabulary, computing sampling noise inside the proof takes **one hash compression per hidden reasoning token**, down from 8,016 for an in-proof scan. The client does the scan. This counts operations for one term. The greedy browser example skips sampling noise. [Derivation and Rust implementation](docs/ENGINEERING.md#2-linearsplit-moves-the-vocabulary-scan-out-of-the-private-proof) · [Equivalence proof in Lean](lean/FlashProveServe/LinearSplitEquivalence.lean#L363)
- **Shared conversations.** Some chat templates drop old reasoning. I derived the correction needed to reuse the surviving prefix. For one 32-turn conversation, sharing rows reduced warm FlashProve 2 proving time from **166.4 to 59.7 seconds** on the same recorded tokens. This excludes serving and the private proof. In the 16-turn case startup costs reversed the saving. [Timings](docs/EVIDENCE.md#prefix-sharing-and-the-historical-experiments) · [Shared-prefix theorem](lean/FlashProveServe/NestedSplitEquivalence.lean#L744)
- **GPU correctness.** A model can pass conversion and still disagree numerically. In a separate Qwen3-4B study, correcting how the GPU grouped differently scaled neurons reduced top-token disagreement with float32 from **23.27% to 0.5661%** on the same 24,552 positions. Two live requests verified under that research profile. [Recorded comparison](benchmarks/blackwell_history.json#L670-L697) · [Archived GPU patch](https://github.com/s-JoL/FlashProve-Serve/blob/3240a2a9d4e3426d3be5564e5f0d64c1cdc349be/answer-audit/provider/patches/flashprove2-v2/qknorm/0005-factors-on-the-card.patch)
- **What a passing score can miss.** In a separate study, **11 of 13 edited replies** passed the whole-reply rule. An extra proof at a fixed prefix identified a different token choice in each of those 11. Three of 43 untreated controls also showed a local difference. Two further examples were unchanged continuations. [Inspect the 58 receipts](https://s-jol.github.io/FlashProve-Serve/demo/comparison/index.html#matched) · [Study and controls](docs/EVIDENCE.md#whole-replies-and-individual-tokens)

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

Download the [replay archive](https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0.1/FlashProve-Serve-replay.zip) (239 MB), check its [SHA-256 digest](https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0.1/SHA256SUMS), and open the extracted `FlashProve-Serve/` directory. Node.js 22.12 or later runs the checks offline without package installation.

```sh
node demo/verify.mjs T06 T08   # version sorting and role lookup, three configurations each
node demo/verify.mjs           # all 30 public records
```

Expect 30 verified records, with 0, 1 and 10 replies over the limit in the first three rows above. A Git checkout and the [smaller source ZIP](https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0.1/FlashProve-Serve-source.zip) omit the large batch proofs. Both support these examples.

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
