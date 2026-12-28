# Did you get the model you paid for?

On a version-sorting task, my API wrote the same Python function twice. Both copies passed the tests. When I checked the complete replies against the same 8B reference, one passed and the other exceeded the limit. On the next example a program with a real bug passed the audit.

I built [FlashProve-Serve](https://s-jol.github.io/FlashProve-Serve/) to let customers check a reply they already received. The provider must participate when it serves the request. A customer can then choose a saved delivery for audit after the provider changes its deployment.

## Two tasks from the same run

I ran the same ten programming tasks with greedy decoding (temperature 0). The original BF16 model stayed within the limit ten times. The smaller-model route exceeded it ten times. With 4-bit weights only T06 exceeded it. Both T06 replies contained this function.

```python
def sort_semver(versions):
    return sorted(versions, key=lambda x: [int(part) for part in x.split('.')])
```

[T06](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06) puts `1.2.9` before `1.10.0`. What differs is the rest of the reply. The original used 1,432 hidden reasoning tokens and received grade 1. The 4-bit reply had 572 hidden tokens and 64 public tokens including controls. It received grade 6.

In [T08](https://s-jol.github.io/FlashProve-Serve/compare.html#Q08), the 4-bit program counted Alice twice. The test caught it. The certified ceiling for the reply was 57,536, exactly the allowed limit for 771 tokens. Equality counts as a pass.

## What the customer keeps

[FlashProve 2](https://www.anthropic.com/research/progress-on-flashprove) supplies the inference prover and the scoring rule. Its client normally needs every token in the request it checks. An API can withhold the system prompt and reasoning, so I split the final check between the customer and a private proof.

Before a call the customer pins a profile digest covering tokenization, decoding rules, commitments and keys. The vLLM gateway signs the request and exact streamed token boundaries, including commitments to private spans. The customer saves the stream and receipt, then chooses which request IDs to audit. The provider can queue proof jobs separately.

In this run ten requests shared a 964-byte PLONK proof of the private terms alongside **five FlashProve 2 batch proofs of about 14.7 MB each**. [Remove the private proof](https://s-jol.github.io/FlashProve-Serve/remove.html). The signature and batch proof still verify. The individual score remains unresolved until you restore the proof.

## What changed on the smaller-model route

The smaller-model route included an extra token conversion. These results compare complete service paths. See the [proxy steps and controls](EVIDENCE.md#what-the-recorded-results-can-establish).

### T07. A clamp that passes its tests

```python
# Clamp values, from the smaller-model route
def clamp_values(nums, lo, hi):
    return [max(lo, min(num, hi)) for num in nums]
```

[Check the T07 pair](https://s-jol.github.io/FlashProve-Serve/compare.html#T07). Both programs work. The original grade-1 ceiling was 4,752 against a limit of 76,032. The smaller route received grade 6, with a ceiling of 2,069,760 against 55,232. Grade and length determine both discrete ceilings. Their ratio tells you nothing about the ratio of actual gaps.

### T01. The return value hides a mutation

```python
log = [[1, 3], [3, 5]]
print(merge_outages(log))  # [[1, 5]] in both cases
print(log)                 # What happened to the source?
```

Both return `[[1, 5]]`. The smaller route modified a shared inner list, leaving `[[1, 5], [3, 5]]` in the caller’s log. [Replay the mutation](https://s-jol.github.io/FlashProve-Serve/compare.html#bug).

## How LinearSplit moves the vocabulary scan to the CPU

In the flat layout the client checks this equality over a prime field. Here `m` is a mask, `G` and `K` bound the clipped gap sum and far-token count, and `c` is the optional public safeguard term. The verifier supplies coefficients `k` and row weights `r_t`. Row `t` contains token `x_t`. The flag `j_t` selects judged rows and `e_t` marks the final judged row when the ending flag is set.

```math
a_{\text{val}} = m + k_0 G + k_1 K + c + \sum_{t=0}^{L-1} r_t \big(k_2 x_t + k_3 x_{t+1} + k_4 j_t + k_5 e_t + k_6 j_t S_t\big)
```

For a sampled reply, `N(t,v)` is the seeded noise for candidate `v` and `w_v` its verifier weight. Computing the sampling term directly takes 8,016 BLAKE2b compressions for a vocabulary of 128,256 tokens.

```math
S_t = \sum_{v=0}^{|V|-1} w_v \big(N(t,v) - N(t, x_{t+1}) + \mathbf{1}[v \lt x_{t+1}]\big)
```

Collecting the terms that use the selected token gives

```math
S_t = \underbrace{\sum_{v=0}^{|V|-1} w_v N(t,v)}_{\text{does not depend on } x_{t+1}} + \sum_{u \lt x_{t+1}} w_u - \left(\sum_{u=0}^{|V|-1} w_u\right) N(t, x_{t+1})
```

The first sum only needs public inputs. The client computes it even for a hidden position. Inside the zkVM, the selected token needs just one noise block. Greedy decoding skips the noise calculation. [Run the sampled example](https://s-jol.github.io/FlashProve-Serve/bill.html) or [read the derivation](PROTOCOL.md).

A fresh uniform mask hides the private sum in the isolated scalar equation. The protocol still reveals lengths, scores and commitments. Repeated system commitments link requests. With public weights, the seed and a known prompt, a customer may be able to reproduce the reasoning.

![Architecture and LinearSplit](../paper/figures/fig_arch_split.png)

## What I checked in the implementation

Move one token from hidden to visible and the full sequence stays the same while the bill changes. The guest checks forbidden tokens inside private spans. The client checks terminators, stop tokens and the generation budget. Five counts follow from the tape. Physical KV cache hits remain a signed claim.

With the provider’s signing key, I ran [60 adversarial and fault cases](EVIDENCE.md#adversarial-and-fault-tests) on a toy model. **All 60 behaved as expected, with zero false accepts.** The checks rejected 54 altered claims. The client returned `FAULT_OR_UNSETTLED` for six cases involving missing or truncated proofs or untrusted profiles or keys. It withheld acceptance without treating missing evidence as fraud.

The SP1 v6.10.0 PLONK wrapper omitted `WithStatisticalZeroKnowledge()`. The tested gnark fork already blinds L, R, O and Z. My [wrapper patch](../hidden-zk/prover/patches/gnark_stat_zk.patch) adds statistical blinding to the quotient H. In a [controlled comparison](../benchmarks/hidden_zk_zk_option.json) with scripted randomness, both proofs verified and H differed by exactly the added blinding terms.

The stream carries token byte lengths and control IDs because different token sequences can decode to the same text. At concurrency 64 the gateway retained 99.5% of native generated-token throughput (3,563.3 vs. 3,582.7 tokens/s). Native vLLM also loaded the idle sampler. Only one of 1,024 gateway requests emitted a visible first token before the 256-token cap. Proving ran separately.

For Qwen3-4B I also had to fix how the GPU grouped neurons with different scales. Across 24,552 positions the top-token disagreement rate against float32 fell from 23.27% to 0.5661%. Two live requests verified under that separate profile.

## Five serving configurations, 50 verified replies

![Ten coding tasks under five configurations](../paper/figures/fig_antinerf_5arm.png)

| Service configuration | Programs passing tests | Replies outside the limit | Grades observed |
|---|---:|---:|---|
| Original 8B | 10/10 | 0/10 | 1 |
| 4-bit weights | 9/10 | 1/10 | 4–6 |
| Smaller-model route | 6/10 | 10/10 | 6 |
| Changed system prompt | 9/10 | 0/10 | 1–4 |
| Reasoning capped at 128 tokens | 10/10 | 0/10 | 1–3 |

On one H800 I audited T01 through T10 under each configuration. All 50 records verified. Proving ten averaged 11.2 minutes and offline CPU checks averaged 0.71 seconds per reply. The [run log](../benchmarks/h800_8k_5arm/results.json) also includes inference without proofs for `quant_fp8` (30 tasks) and `user_tamper` (five).

Across the four altered paths, 29 of 40 replies met the rule. Of ten W4A16 replies, one received grade 4, eight received grade 5 and one received grade 6. The single-reply limit admits grade 5 at these lengths.

A separate [float32 proxy study](../benchmarks/score_t07.json) used a different quantizer and 30-reply groups. At temperature 1 all eight BF16 and all eight INT8 groups passed. None of the eight NF4 groups passed (seven `not passed`, one `ALARM`). These are proxy scores on repeated prompts, without full proofs.

## Dilution, sampling, and fleet cost projections

![How private reasoning affects the score of a short visible answer](../paper/figures/fig_boundaries.png)

At temperature 179/256 I tried short visible tails of at most 48 tokens after varying amounts of original reasoning. Across 47 long examples with a 3B tail, adding 960 reasoning tokens took the pooled price from 28.0 to 5.58. It crossed below the 7.75 threshold. Only the separate far-token check rejected those groups.

NF4 tails started below 7.75. Adding reasoning let them meet the minimum average length of 64 tokens. With full reasoning, original BF16 and NF4 tails had identical outcomes across resampled groups (98.4% pass, 1.6% no verdict, 0% fail). In a [different study](EVIDENCE.md#whole-replies-and-individual-tokens), 11 of 13 edited greedy replies passed the whole-reply rule despite a local token disagreement.

The [GPU projections](../benchmarks/fleet_cost.json) combine two H100 vLLM prefill baselines (A conservative, B higher throughput) with measured RTX PRO 6000 HiddenZK time at an assumed 1:1 GPU-second conversion. The table uses 64 requests per private proof.

| Workload | Base A @ 1% | Base A @ 5% | Base B @ 1% | Base B @ 5% |
|---|---:|---:|---:|---:|
| Single-turn 1K | +6.1% | +28.4% | +10.8% | +52.1% |
| Single-turn 8K | +9.2% | +44.3% | +15.4% | +75.0% |
| Single-turn 32K | +11.4% | +54.8% | +17.1% | +83.6% |

A 30-turn Agent projection including decoding gives +61.3% GPU time at 1% coverage and +304.7% at 5%.

In [two separate sampled 8B chats](EVIDENCE.md#sampled-8b-chats) at temperature 179/256, both proof layers verified across 16 and 32 turns. For the longer chat, prefix sharing cut warm FlashProve 2 proving from 166.4 to 59.7 seconds. HiddenZK alone took 282.6 seconds in the service trace. Measuring LinearSplit’s GPU savings requires a separate comparison.

The proof bounds deviation from a commitment. Customers need independent evidence linking it to the advertised weights. Neither the backend’s historical identity nor answer correctness follows from that bound.

## Run the checks locally

Extract the [v2.0.4 replay archive](https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0.4/FlashProve-Serve-replay.zip) and enter `FlashProve-Serve/`. Use Node.js 22.12+ and Python 3.

```sh
node demo/verify.mjs T06 T08
node demo/verify.mjs
python3 demo/replay.py
```

I’m looking for LLM research or research engineering roles across pre-training, post-training, agents, safety and verifiable inference. I’m also open to collaborations on verifiable serving. [Contact me](mailto:sl12160010@gmail.com).
