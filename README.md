# FlashProve-Serve

**Audit the LLM reply you actually received.**

Your coding agent made 100 calls last night and wrote a patch that broke a test. How do you check the API reply behind that patch?

FlashProve-Serve lets you pick that call after the fact. A participating vLLM gateway signs each reply as it streams. You keep the receipt and can later verify how closely the full reply followed the agreed model, without seeing the weights, system prompt or private reasoning.

**[Try it in your browser](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06)** · [Remove the private proof](https://s-jol.github.io/FlashProve-Serve/remove.html) · [Quick start](#quick-start) · [Paper](paper/main.pdf) · [中文](docs/BLOG_ZH.md)

I ran the same ten coding tasks under one API model name. All ten original 8B replies met the audit threshold. On a 1.5B route, six programs passed their tests but **none of the ten replies met the 8B threshold**. Switching to 4-bit weights gave a stranger result. Nine replies met the threshold. The only one that missed it contained [the exact same Python function as the original](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06).

[FlashProve 2](https://www.anthropic.com/research/progress-on-flashprove) supplies inference proofs and scoring. Serve splits the final check between the client and a zero-knowledge proof. Both scores in the example verify, including the contributions from hidden reasoning. The proof bounds deviation from a committed reference. It cannot identify which checkpoint ran or tell you whether the code is correct.

The client verified all 50 scores across five configurations in the H800 study. Offline verification averaged **0.71 s per reply on a Mac CPU**. You can replay [30 complete records in WebAssembly](demo/README.md).

| What I built | Result |
|---|---|
| [vLLM gateway and Triton sampler](gateway/vllm_noise/README.md) | **99.5% of native generated-token throughput** at concurrency 64, including hidden tokens. Only 1 of 1,024 gateway calls logged a first reply token event at the 256-token cap. [Serving and longer-run measurements](docs/EVIDENCE.md#what-the-recorded-results-can-establish). Proving ran separately. |
| [LinearSplit](docs/ENGINEERING.md#2-linearsplit-moves-the-vocabulary-scan-out-of-the-private-proof) | Sampling noise costs **1 BLAKE2b compression instead of 8,016** per hidden sampled token inside the zkVM. The CPU scans the 128,256-entry vocabulary. [Two sampled 8B chats](docs/EVIDENCE.md#sampled-8b-chats) verified across 48 turns. |
| [Qwen3-4B GPU conversion](docs/EVIDENCE.md#model-adaptation) | Grouping neurons by scale cut top-token disagreement with float32 from **23.27% to 0.5661%** over 24,552 positions. Two live requests verified. |
| [Lean 4 specifications](benchmarks/lean_audit.json) | **120 theorems, zero `sorry`**, covering the split, partially shared chat prefixes, stream reconstruction and token accounting. |
| [Adversarial and fault tests](docs/EVIDENCE.md#adversarial-and-fault-tests) | **60/60 expected outcomes** on a toy model with the provider’s signing key. The checks rejected 54 altered claims and flagged six evidence faults. No false accepts. |

[Liang Song](https://s-jol.github.io/FlashProve-Serve/research.html) · Independent project. I’m looking for LLM research or research engineering roles across pre-training, post-training, agents, safety and verifiable inference. [Email](mailto:sl12160010@gmail.com) · [X (@LiangSong850509)](https://x.com/LiangSong850509)

## Quick start

From a source checkout with Node.js 22.12+ and Python 3.11+, run these without downloading proofs.

```sh
node demo/test.mjs       # teaching model, including missing and altered evidence
python3 demo/replay.py   # run four recorded Python examples
python3 eval/paired.py   # recount 29 matched tasks
```

### Verify the 8B proofs (239 MB download)

Download [FlashProve-Serve-replay.zip](https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0.4/FlashProve-Serve-replay.zip), check its [SHA-256](https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0.4/SHA256SUMS), and enter the extracted `FlashProve-Serve/` directory. No GPU, weights or package installation required.

```sh
node demo/verify.mjs T01 T06 T08  # nine records
node demo/verify.mjs              # all 30
```

Of 30 verified replies, expect 0 over the limit for BF16, 1 for 4-bit and 10 for the smaller-model route. A Git checkout or [source ZIP](https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0.4/FlashProve-Serve-source.zip) can use `FL2_PROOFS` pointing to the extracted `demo/proofs` directory.

## How the audit works

[![One customer protocol across model profiles. The gateway signs the stream, the customer selects a saved request, the provider proves it and the customer verifies locally.](site/service.svg)](docs/ENGINEERING.md)

1. **Pin a profile.** The [client](client/README.md) fixes the commitments, decoding settings, token mappings and verification keys before sending a request.
2. **Save the stream.** The [gateway](gateway/README.md) signs the delivery, including commitments to private spans. The customer can select a saved request after delivery.
3. **Verify locally.** Check both the FlashProve 2 batch proof and the HiddenZK proof. [Remove one proof](https://s-jol.github.io/FlashProve-Serve/remove.html) to see why a valid receipt alone leaves the score unresolved.

The bound measures deviation from the pinned reference. Identifying the original backend requires separate evidence. Lengths, scores and commitments remain visible.

## What a pass can hide

On [T06](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06), two deployments returned the same working Python function. Only the BF16 reply met the full-reply limit. On [T08](https://s-jol.github.io/FlashProve-Serve/compare.html#Q08), the 4-bit function counted Alice twice and still met the limit. [Run the program tests](demo/replay.py) to check correctness independently.

I ran ten tasks per configuration on one H800 with greedy decoding and a DeepSeek-R1-Distill-Llama-8B research key. Proving ten replies averaged 11.2 minutes. The experiment log identifies the serving paths.

| Serving configuration | Tests passed | Grade worse than 1 | Over single-reply limit | Public replays |
|---|---:|---:|---:|---:|
| Original BF16 | 10/10 | 0/10 | 0/10 | 10 |
| 4-bit weights (W4A16) | 9/10 | 10/10 | 1/10 | 10 |
| Smaller-model route | 6/10 | 10/10 | 10/10 | 10 |
| Changed system prompt | 9/10 | 9/10 | 0/10 | 0 |
| Reasoning capped at 128 tokens | 10/10 | 6/10 | 0/10 | 0 |

**All ten 4-bit replies earned weaker grades than their BF16 counterparts.** FlashProve 2’s single-reply rule accepted nine, including eight at the limit. The grades expose a shift that a pass count largely hides. A [separate float32 study](docs/EVIDENCE.md#short-answers-after-long-reasoning) shows how long reasoning can dilute a short answer’s contribution to the score.

[Study records](benchmarks/h800_8k_5arm/results.json) · [Controls and limitations](docs/EVIDENCE.md#what-the-recorded-results-can-establish) · [Inspect all five shared private proofs](https://s-jol.github.io/FlashProve-Serve/blind.html) · [Replay the T01 coding bug](https://s-jol.github.io/FlashProve-Serve/outage.html)

## Read further

- [Protocol](docs/PROTOCOL.md) and [wire format](hidden-zk/PROTOCOL.md) define the statements and checks.
- [Engineering walkthrough](docs/ENGINEERING.md) follows the implementation from the signed stream to the private proof.
- [Evidence guide](docs/EVIDENCE.md) collects measurements, controls, deployment limits and [reproduction commands](docs/EVIDENCE.md#reproduce-the-checks) for the [CI checks](.github/workflows/ci.yml).
- [Paper and citation guide](paper/README.md) · [English article](docs/BLOG_EN.md) · [中文文章](docs/BLOG_ZH.md)

[Earlier single-token study](https://github.com/s-JoL/FlashProve-Serve/releases/download/v1.0.0/FlashProve-Serve.pdf) · [Archived code](https://github.com/s-JoL/FlashProve-Serve/tree/v2.0.4/answer-audit) · [Evaluation to deployment](docs/EVIDENCE.md#from-evaluation-to-service) · [License](LICENSE) · [Notices](THIRD_PARTY.md)

Built with Llama. Independent of Anthropic.
