# FlashProve Serve · Developer Preview

**Did the API match the evaluated model?** Pin an evaluation report, receive four signed API responses, then choose a receipt to check offline. Compare the two answers to 3 + 4 and inspect the proof for the disputed digit.

[Open the guide](demo/preview/README.md) · [Offline HTML](https://github.com/s-JoL/FlashProve-Serve/releases/download/v1.1.0-preview.1/FlashProve-Serve-Preview.html) · [SDK kit](https://github.com/s-JoL/FlashProve-Serve/releases/download/v1.1.0-preview.1/FlashProve-Serve-SDK.zip)

```sh
# Requires Node.js 24+ and uv. No GPU or API key.
uv run --no-project --python 3.12 demo/preview/sdk.py --pick ask
```

This preview simulates the operator, evaluator and customer with existing public recordings. It runs the real SDK and proof checks locally. The examples were selected after the experiment. They establish no live deployment or independent benchmark.

---

# Did your LLM provider serve the model you paid for?

**FlashProve Serve makes a single LLM API response independently checkable, down to one token.**

Yesterday the model got your task right. Today it missed an obvious step. Did the provider quietly switch you to a cheaper model? A worse answer alone can’t tell you. Neither can the model name in the response.

With a participating provider, you can ask a question the evidence can settle. **Would the promised model have chosen this token here?**

[**Verify the receipt in your browser ↗**](https://s-jol.github.io/FlashProve-Serve/demo/index.html#verify) · [Website](https://s-jol.github.io/FlashProve-Serve/) · [Paper](paper/main.pdf) · [Research post](https://s-jol.github.io/FlashProve-Serve/blog.html) · [中文](https://s-jol.github.io/FlashProve-Serve/blog-zh.html) · [Run a provider](online/README.md)

![A controlled pre-signing edit. The customer got 8. The committed model would choose 7. The full reply still passes the FL2 per-reply rule.](blog/assets/token.png)

We deliberately changed **7** to **8** before our test gateway signed the reply. The signature was valid. The 140-token reply passed [FlashProve 2’s per-reply rule](https://github.com/anthropics/FlashProve/blob/c0b901329435f3060a9b98720529ef1d5575ae69/client/src/road/rule.rs) as *consistent*. At the disputed position, the proof established **7** without revealing the 129 private reasoning tokens. The verifier never does arithmetic.

The experiment uses open models on our own infrastructure. We didn’t test OpenAI, Anthropic or any commercial API. A proof checks the committed model’s choice at the supplied prefix. It cannot identify the backend that generated the original reply.

## Try it locally

**No account, API key or GPU required.** [Start in desktop Chrome](https://s-jol.github.io/FlashProve-Serve/demo/index.html#verify) or download [verify.html](https://github.com/s-JoL/FlashProve-Serve/releases/download/v1.0.0/verify.html), open it locally and click **Verify locally**. It replays 256 signed calls, checks the selected proofs and opens the edited answer first.

Compare [58 matched receipts](https://s-jol.github.io/FlashProve-Serve/demo/comparison/index.html#matched) or [40 paired prompts](https://s-jol.github.io/FlashProve-Serve/demo/comparison/index.html#routing) online. To run your own copy, use Node.js 24+ from the repository root.

```sh
node demo/serve.mjs 18745
```

1. Open [58 matched receipts](http://127.0.0.1:18745/comparison/index.html#matched). Inspect `877ae415`, then filter by **Whole positive + body exact**.
2. Choose **40 paired prompts · 80 calls**. Each question went to the advertised 8B model and to a smaller 3B backend from the first token.
3. Run `node demo/standalone.mjs verify.html` to build the offline sampling verifier. To keep both comparisons offline, run `node demo/standalone.mjs compare.html --comparison` and open the resulting file in Chrome.

### Recompute the results

Use Python 3.12 and Node.js 24+. The verifier checks the signed responses and proofs. The harness supplies routing, edits, sampling logs and wall times.

```sh
python3 -B online/compare_study.py > report.json && diff -u online/comparison.json report.json
python3 -B online/reproduce.py > trial.json      && diff -u online/metrics.json trial.json
python3 -B online/serving_cost.py report
node demo/live/controls.mjs
```

See [the study guide](online/STUDIES.md) for a native cross-check and replay with the original Rust rule.

## How it works

```text
Your app          Customer adapter          Provider gateway          vLLM
    │                     │                       │                    │
    ├── one API call ────►├──────────────────────►├──── generate ─────►│
    │◄── stream ──────────┤◄── signed receipt ────┤◄───────────────────┘
                          │                       │
                    Save and select               │
                          ├── challenge by ID ───►├── search and prove
                    Verify locally ◄──────────────┘
```

1. **Save the receipt.** The provider signs the completed stream and commits to the private context. The customer adapter verifies and stores it, then selects receipts randomly or accepts a later challenge by ID.
2. **Look for a disagreement.** A teacher-forced prefill pass nominates a visible position. This search took 2.07 seconds over 58 recordings versus 44.60 seconds for regeneration. The search supplies a candidate. Only a verified proof can settle the question.
3. **Check the evidence.** With no candidate, Serve checks the full visible body. A zero bound certifies every ordinary visible token. A positive bound leaves the result unresolved. With a candidate, Serve checks two different tokens at the same signed prefix. A zero bound on the alternative proves a mismatch. The bound on the delivered token determines whether to alert or leave it for review.

In these studies, **9 of 82** body checks without a nominated dispute were unresolved. A receipt without visible text also receives no body assurance.

## Evaluation Against FlashProve 2

We compare against the unmodified FL2 0.20.0 per-reply function (`rule::reply` at commit `c0b9013`) on identical signed receipts using `DeepSeek-R1-Distill-Llama-8B` at `temperature = 0`:

| Study & Cohort | FL2 Over Limit | FL2 Too Short | Whole `K > 0` *(baseline)* | Serve Mismatch | Serve Alert |
|---|---:|---:|---:|---:|---:|
| **Matched receipts** — Changed body (`13`) | 2 | 0 | 12 | **13** | **12** |
| **Matched receipts** — Untreated control (`43`) | 0 | 0 | 0 | 3 | **0** |
| **Matched receipts** — Unchanged continuation (`2`) | 0 | 0 | 0 | 0 | **0** |
| **Full routing** — Routed to 3B (`40`) | 30 | 10 | 40 | **34** | **31** |
| **Full routing** — Advertised 8B control (`40`) | 0 | 0 | 0 | 1 | **0** |

*Two separate controlled studies (no commercial API was tested; edit and routing labels are supplied by our test harness):*

- **Edits that passed FL2.** Eleven of 13 changed replies — including all seven single-digit edits — passed FL2's per-reply rule as *consistent*. Serve certified a different model choice on all 11 and escalated 10.
- **Short routed replies.** Ten 3B-routed replies were too short for FL2's per-reply rule. Serve certified a visible disagreement on 8 of those 10 and alerted on 6.
- **A useful baseline.** Retrospectively screening FL2's existing `K` upper-bound field matched all 12 alerts on changed answers and flagged all 40 routed calls with zero control flags. A positive upper bound cannot prove a deviation occurred or show which token the committed model would have chosen.
- **Control mismatches.** BF16 output can differ from the integer reference. The proof cannot assign a cause (`3 / 43` untreated controls and `1 / 40` 8B routing controls had certified local mismatches, all held in review with `0` alerts; the 95% Wilson upper bound for `0 / 40` is `8.8%`).

FL2’s over-limit and too-short outcomes make no accusation. The whole-reply rule already provides useful triage. The additional statement can establish a specific incompatible token choice.

![Counts for 13 changed replies and 43 untreated controls across five checks.](blog/assets/matched.png)

![Outcomes for 40 full-request 3B routes and 40 advertised 8B controls.](blog/assets/routing.png)

---

## Serving Overhead & Proving Time

Measured on a single **NVIDIA RTX PRO 6000 (96 GiB)** where generation and proving run in separate phases:

- **Direct vLLM vs. signed SDK (`80 + 80` paired calls):** `0.933 → 0.868` req/s (`−7.0%`), `216.3 → 210.5` generated tok/s (`−2.7%`), p95 latency `9.68 → 9.89 s` (`+2.1%`; `46 / 80` pairs matched output length).
- **Enabling 5% post-selection (`80 + 80` calls):** Observed throughput changed by `−3.4%` (`0.889 → 0.859` req/s) relative to signing alone.
- **Proof latency:** In the sampling study, median time from signed receipt to completed verification was **~17 minutes** (`1,019 s`), including deferred single-GPU proving and recovery from a 51-receipt packing failure. These measurements cannot be added into a production SLA; concurrent proving on a dedicated pool remains future work.

---

## Repository Structure

| Path | Contents |
|---|---|
| [`paper/`](paper/) | 7-page technical report (`main.pdf`, `main.tex`, `references.bib`, vector figures) |
| [`blog/`](blog/) | Illustrated research posts in [English](blog/README.md) and [Chinese](blog/zh.md) |
| [`demo/`](demo/) | Browser & Node WebAssembly verifiers (`comparison/` and `live/`), proof bundles, and standalone builder |
| [`online/`](online/) | Reproduction scripts (`compare_study.py`, `reproduce.py`, `serving_cost.py`), live answer-audit adapter/worker, and study guide |
| [`provider/`](provider/) | Full provider toolkit: vLLM gateway & sampler, customer adapter wheel (`1.0.0`), single-GPU Blackwell `sm_120` & Qwen3 QK-Norm FL2 patches, 964-byte SP1 PLONK `hidden-zk` (flat + multi-turn nested), and 120-theorem Lean 4 proof suite (`provider/lean/`) |

---

## Trust Model & Limitations

- **What is proved:** Conditional consistency of the visible tokens with a pinned greedy (`temperature = 0`) integer reference for `DeepSeek-R1-Distill-Llama-8B`, given the private system prompt and reasoning prefix committed by the provider.
- **What is *not* proved:** Backend or hardware identity, factual accuracy, reasoning quality, cache discounts, billing fairness, or any unsampled/unresolved request. Identical visible text can yield different verdicts under different private prefixes.
- **Experimental key status:** The single-GPU 1K FL2 key used here is **`unkept`** — meaning its parameter schedule has not been certified by upstream FL2's Lean 4 checker — and GPU ECC was disabled during proving. The included Lean 4 suite checks our protocol split and accounting properties under stated assumptions, not the GPU binary or key.
- **Provider cooperation:** Fresh proofs require an opt-in provider ([provider/INTEGRATION.md](provider/INTEGRATION.md)), independently authenticated model commitments, and retained private openings. Read [SECURITY.md](SECURITY.md) before deploying.

---

## License & Attribution

Original code is licensed under [Apache 2.0](LICENSE). See [NOTICE](NOTICE) and [THIRD_PARTY.md](THIRD_PARTY.md) for upstream FlashProve 2, Rust, and model attributions. Built with Llama.
