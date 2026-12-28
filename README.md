# FlashProve-Serve

**Verifiable inference infrastructure for LLM APIs**

[Liang Song](mailto:sl12160010@gmail.com) · [Project site](https://s-jol.github.io/FlashProve-Serve/) · [Paper](https://s-jol.github.io/FlashProve-Serve/paper.pdf) · [Run an audit](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06) · [System design](docs/ENGINEERING.md) · [中文](https://s-jol.github.io/FlashProve-Serve/zh.html)

[FlashProve 2](https://www.anthropic.com/research/progress-on-flashprove) proves a bound on how far a reply deviates from a reference model. FlashProve-Serve adds signed streaming receipts, a zero-knowledge proof for private reasoning and local CPU verification of a delivery the customer selects later.

[**Verify two replies in your browser**](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06) · [Run locally](#quick-start) · [Download v2.0.4](https://github.com/s-JoL/FlashProve-Serve/releases/tag/v2.0.4)

In [T06](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06), both deployments wrote exactly the same Python function. Both passed the tests. Only the original reply met the audit limit. In [T08](https://s-jol.github.io/FlashProve-Serve/compare.html#Q08) the 4-bit program counted Alice twice and still met it. **The proof covers the entire reply, including private reasoning.** The tests check the program.

## What changed under quantization?

I ran [ten programming tasks](https://s-jol.github.io/FlashProve-Serve/compare.html#ten) with greedy decoding on one H800. All 50 proofs verified against the same DeepSeek-R1-Distill-Llama-8B reference with a research key. The run log supplies the route labels and program results.

| Serving configuration | Tests passed | Grade worse than 1 | Over single-reply limit | Public replays |
|---|---:|---:|---:|---:|
| Original BF16 | 10/10 | 0/10 | 0/10 | 10 |
| 4-bit weights (W4A16) | 9/10 | 10/10 | 1/10 | 10 |
| Smaller-model route | 6/10 | 10/10 | 10/10 | 10 |
| Changed system prompt | 9/10 | 9/10 | 0/10 | 0 |
| Reasoning capped at 128 tokens | 10/10 | 6/10 | 0/10 | 0 |

The log names R1-Distill-Qwen-1.5B without a checkpoint revision. The [proxy](eval/nerf_proxy.py) decodes the other service’s output, re-encodes it with the 8B tokenizer and filters special tokens. I lack an 8B control with that same conversion. The comparison measures the entire service path.

Why did nine 4-bit replies meet the limit? The single-reply rule allows grade 5 at these lengths, including equality. Eight received grade 5 and one received grade 4. In a [separate float32 proxy study](benchmarks/score_t07.json) at temperature 1, none of eight groups of 30 NF4 replies passed the group rule. The quantizer, decoding and decision rule all differ.

[Measurements](benchmarks/h800_8k_5arm/results.json) · [Limits of the study](docs/EVIDENCE.md#what-the-recorded-results-can-establish) · [Inspect the five shared private proofs](https://s-jol.github.io/FlashProve-Serve/blind.html)

## Engineering highlights

* [LinearSplit](docs/ENGINEERING.md#2-linearsplit-moves-the-vocabulary-scan-out-of-the-private-proof) moves the vocabulary scan to the customer’s CPU. For 128,256 tokens in the vocabulary, this reduces noise work inside the zkVM from 8,016 BLAKE2b compressions to one per hidden sampled token. Greedy decoding skips that work.
* [SP1 wrapper check](benchmarks/hidden_zk_zk_option.json). In v6.10.0 I found that the wrapper omitted `WithStatisticalZeroKnowledge()`. The gnark fork already blinds `L, R, O, Z`. My [patch](hidden-zk/prover/patches/gnark_stat_zk.patch) enables additional statistical blinding for the quotient `H`. I have no concrete attack or public upstream issue or PR to cite.
* [Qwen3-4B](docs/EVIDENCE.md#model-adaptation). Grouping neurons by scale on the GPU cut top-token disagreement with float32 from 23.27% to 0.5661% across 24,552 positions. Two live requests verified in that separate study.

## Quick start

From a source checkout with Node.js 22.12+ and Python 3, run these without downloading proofs.

```sh
node demo/test.mjs       # teaching model, including missing and altered evidence
python3 demo/replay.py   # run four recorded Python examples
python3 eval/paired.py   # recount 29 matched tasks
```

### Verify the 8B proofs (239 MB download)

Download [FlashProve-Serve-replay.zip](https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0.4/FlashProve-Serve-replay.zip), check its [SHA-256](https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0.4/SHA256SUMS), and enter the extracted `FlashProve-Serve/` directory. No GPU, weights or package installation required.

```sh
node demo/verify.mjs T06 T08   # six records
node demo/verify.mjs           # all 30
```

Expect 30 verified records and 0, 1 and 10 over the limit, respectively. A Git checkout or [source ZIP](https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0.4/FlashProve-Serve-source.zip) can use `FL2_PROOFS` pointing to the extracted `demo/proofs` directory.

## One protocol across model profiles

[![One customer protocol across model profiles. The gateway signs the stream, the customer selects a saved request, the provider proves it and the customer verifies locally.](site/service.svg)](docs/ENGINEERING.md)

The customer pins a profile digest before the call. The profile fixes metadata, token mappings, commitments and verification keys. Numerical conversion and GPU kernels belong to the prover implementation. The gateway signs the stream, and the provider handles later audit requests separately from serving. A valid proof certifies an **upper bound on deviation**. Linking the commitment to the advertised weights requires independent evidence. The score cannot identify which backend ran.

[Verify 572 hidden tokens](https://s-jol.github.io/FlashProve-Serve/hidden.html) or [remove one proof](https://s-jol.github.io/FlashProve-Serve/remove.html). In the H800 study, ten requests shared one 964-byte private proof alongside five FlashProve 2 batch proofs of about 14.7 MB each. Proving ten averaged 11.2 minutes. CPU verification averaged 0.71 seconds per reply.

In a [32-turn comparison](docs/EVIDENCE.md#prefix-sharing-and-the-historical-experiments), sharing partial prefixes cut warm FlashProve 2 proving from **166.4 to 59.7 seconds**. HiddenZK alone took **282.6 seconds** in the corresponding service trace. The warm comparison excludes serving and HiddenZK.

## Explore the implementation

| Question | Evidence |
|---|---|
| How does a customer keep and challenge a streamed reply? | [Customer client](client/README.md) · [vLLM gateway](gateway/README.md) · [Protocol walkthrough](docs/PROTOCOL.md) · [Wire format](hidden-zk/PROTOCOL.md) |
| Can proof verification alone tell us which privacy option was used? | [Controlled comparison](benchmarks/hidden_zk_zk_option.json) · [SP1 wrapper change](hidden-zk/prover/patches/gnark_stat_zk.patch) |
| What changes for Qwen3-4B and other models? | [Numerical alignment and model-specific tests](docs/EVIDENCE.md#model-adaptation) |
| What would it cost to operate? | [Gateway measurements](benchmarks/gateway_live_bench.json) · [GPU cost projections](benchmarks/fleet_cost.json) · [Deployment questions](docs/EVIDENCE.md#project-goals-and-current-coverage) |
| How do I check the research? | [Browser and offline guide](demo/README.md) · [Rebuild the paper and run tests](docs/EVIDENCE.md#reproduce-the-checks) · [Lean specifications](lean/FlashProveServe) |

## Open problems & contact

How can an operator reuse verified prefix state across separate audits? How should a customer check a short answer following long private reasoning? In a [float32 proxy experiment](benchmarks/score_t07.json), 960 original reasoning tokens reduced the pooled price of 3B tails from 28.0 to 5.58, below 7.75. Only the separate far-token rule rejected those groups. NF4 tails started below 7.75. Reasoning supplied the missing length for a verdict. With full reasoning, both BF16 and NF4 tails passed in 98.4% of groups.

I’m interested in research engineering roles and collaborations in inference systems and verifiable serving. [Contact me](mailto:sl12160010@gmail.com).

## Paper and related work

[**FlashProve-Serve · Bringing Verifiable Inference to Real-World LLM APIs**](https://s-jol.github.io/FlashProve-Serve/paper.pdf) · [Source and citation guide](paper/README.md) · [Research article](https://s-jol.github.io/FlashProve-Serve/en.html)

The earlier [FlashProve-Next](https://arxiv.org/abs/2611.33741v2) sampled parts of an execution trace. Serve lets customers select a signed delivery and check the score for the entire reply, including private reasoning.

[Earlier single-token study](https://github.com/s-JoL/FlashProve-Serve/releases/download/v1.0.0/FlashProve-Serve.pdf) · [Archived code](https://github.com/s-JoL/FlashProve-Serve/tree/main/answer-audit) · [Evaluation to deployment](docs/EVIDENCE.md#from-evaluation-to-service) · [License](LICENSE) · [Notices](THIRD_PARTY.md)

Built with Llama. Independent of Anthropic.
