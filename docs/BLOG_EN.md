# Did you get the model you paid for?

Yesterday’s reply may have come from a different deployment than today’s. Repeating the prompt gives you a new observation. How do you check what the provider delivered the first time?

I built **FlashProve-Serve** as verifiable inference infrastructure for LLM APIs. A gateway signs streamed replies. Customers keep their records, choose which ones to challenge later and verify the evidence on their own machines. The protocol stays the same when the model changes. Each deployment needs a profile that specifies its model commitment, tokenization, decoding rules and verification keys.

I tested the workflow with DeepSeek-R1-Distill-Llama-8B and Qwen3-4B. [Follow the implementation](https://s-jol.github.io/FlashProve-Serve/engineering.html) or [run a recorded audit](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06). The check measures agreement with the reference model. A reply alone cannot identify which backend ran.

## The same Python code, two different audit results

I tried two ways to downgrade my API on the same ten coding tasks. All ten replies from the smaller model exceeded the original model’s audit limit. Quantizing the weights to four bits weakened all ten grades, but only one reply crossed the limit. All ten original replies met the limit.

[Compare the three runs](https://s-jol.github.io/FlashProve-Serve/compare.html#ten) or [verify the hidden token count](https://s-jol.github.io/FlashProve-Serve/hidden.html). Here’s what happened on the one 4-bit reply that exceeded the limit.

I asked my coding API to sort version numbers. Then I switched the model to 4-bit weights and asked again. Here’s the Python it wrote **both times**, down to the last space.

```python
def sort_semver(versions):
    return sorted(versions, key=lambda x: [int(part) for part in x.split('.')])
```

Both put 1.2.9 before 1.10.0. Both passed the [tests](../eval/tasks.py#L410). Suppose you paid for the original service. What could you ask the provider to show you about that particular reply?

[Verify the two replies](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06). The explanations differ. One reply included 1,432 hidden reasoning tokens, the other 572. Both cryptographic proofs verify. Only the original reply met the promised model’s audit limit.

**I picked this example because it was the only one.** On the other nine tasks, the 4-bit replies stayed within the limit. [One of those programs](https://s-jol.github.io/FlashProve-Serve/compare.html#Q08) even listed Alice twice when the prompt asked for unique users. The proof checks how closely the whole sequence followed the agreed model’s token choices. It can neither identify the backend nor tell you if the code works.

## How do you audit a reply from yesterday?

I built FlashProve-Serve on Anthropic’s FlashProve 2. A participating API commits to a model and signs the response when it streams it to you. Pick the request later. The provider can bring back the original model to score it, but a fresh answer won’t match your receipt.

FlashProve 2’s standard client needs every token of the customer’s own request to finish its check. **The 4-bit reply exposed 64 tokens including controls. The score covers 636.** I split the calculation. Your computer handles the public part. The provider proves that the private part matches the commitments in the signed record, without disclosing the system prompt or the 572 reasoning tokens.

[Remove that extra proof](https://s-jol.github.io/FlashProve-Serve/remove.html). The signature and batch proof still verify. Now you can’t verify this particular score. Put it back and the same reply verifies again, still over the limit.

## What a downgrade looks like when the code still works

I kept the same 8B reference on the receipts and routed requests to a smaller model. The log labels it 1.5B. Its chat template and token handling also differed, so this compares two serving routes. The number of tasks it passed fell from **27 out of 29 to 16**.

The result that surprised me was a program that worked.

```python
# Clamp values, from the smaller-model route
def clamp_values(nums, lo, hi):
    return [max(lo, min(num, hi)) for num in nums]
```

It passed every test. So did the 8B version.

[Check the two T07 proofs](https://s-jol.github.io/FlashProve-Serve/compare.html#T07) on the replay site or extract the replay archive and run `node demo/verify.mjs T07`. Both proofs verify. Only the first provides a useful guarantee of closeness. The proof can’t identify which model ran. We know that from our log.

**How can a customer check yesterday’s answer?** A participating provider commits to 8B in advance and signs the reply. Your client saves the request, response and receipt. Later you pick the request ID. The provider brings back 8B and feeds it the exact sequence you received. At each step, how much did it prefer its top token over the one you got?

FlashProve 2 certifies an upper bound on the accumulated, capped gaps across the whole reply, including hidden reasoning. On T07 the bounds were 4,752 and 2,069,760. Both replies use [FlashProve 2’s published rule](https://github.com/anthropics/FlashProve/blob/c0b901329435f3060a9b98720529ef1d5575ae69/client/src/road/rule.rs#L40-L53). For these lengths, multiply the number of reply tokens plus 128 by 64. That gives limits of 76,032 and 55,232. These ten greedy examples don’t measure false alarms during sampling. The second bound is too loose to tell us how close that reply was. A different answer generated today won’t match yesterday’s receipt.

Only the first ten tasks have audit proofs. In the wider [29-task comparison](../demo/data/paired.json), twelve tasks broke, one improved, fifteen passed both ways and one failed both ways. We excluded T11 on both sides because the substitute failed the receipt check.

## A correct result can hide a bug

Here’s a minimal input for the two actual programs from T01. The original test also used a longer, unsorted list.

```python
log = [[1, 3], [3, 5]]
print(merge_outages(log))  # [[1, 5]] in both cases
print(log)                 # What happened to the source?
```

The 8B version leaves the source alone. The smaller model’s program changes it to `[[1, 5], [3, 5]]`. It sorted the outer list, then updated a row it still shared with the caller. If you try again with two disjoint intervals, the failure disappears. [Replay the bug](https://s-jol.github.io/FlashProve-Serve/compare.html#bug).

Anthropic’s FlashProve 2 gives a provider a way to prove how far a reply’s token choices deviated from a reference model. FlashProve-Serve brings that research to a streaming API. A participating provider commits to a profile in advance. Keep the request, reply and signed receipt. Within the retention period, pick a request and ask for its proof. Verify it offline without downloading weights or reading private instructions or hidden reasoning. No proof means the dispute remains unresolved.

We audited the first ten tasks. In the outage example, the 8B reply scored grade 1 and the substitute scored grade 6, above the single-reply limit. The code test tells you what broke. The proof authenticates the deviation score. We know who wrote each answer from our experiment log. That score alone cannot name a model, determine intent or measure intelligence.

All ten substitutions exceeded the limit, including six that passed their tests. Only one out of ten 4-bit replies did. That difference matters when deciding what this tool can catch.

---

## How do you check a token you can’t see?

FlashProve-Serve uses the core prover of [Anthropic’s FlashProve 2](https://www.anthropic.com/research/progress-on-flashprove). It handles GPU inference proofs, interactive serving, random seeds and the rules for scoring individual replies and groups. The obstacle for commercial APIs is privacy: the standard client needs every token of the specific request it checks, even though FlashProve 2 accepts commitments for other requests, so it cannot verify replies with proprietary system prompts or private reasoning.

Moving the entire check into a zero-knowledge virtual machine (zkVM) would repeat a vocabulary scan inside the proof for each scored token. The client works over a 128-bit prime field ($p = 2^{128} - 9\cdot 2^{32} + 1$). It checks a weighted sum across the request:

$$a_{\text{val}} = m + k_0 G + k_1 K + c + \sum_{t=0}^{L-1} r_t \big(k_2 x_t + k_3 x_{t+1} + k_4 j_t + k_5 e_t + k_6 j_t S_t\big)$$

On every judged reply row ($j_t = 1$), $S_t$ scores token $x_{t+1}$ against FlashProve 2's BLAKE2b Gumbel noise across the entire vocabulary ($|V| = 128{,}256$):

$$S_t = \sum_{v=0}^{|V|-1} w_v \big(N(t,v) - N(t, x_{t+1}) + \mathbf{1}[v < x_{t+1}]\big)$$

Inside a zkVM, that costs **8,016 BLAKE2b compressions per sampled reply token**.

Expand $S_t$, and the expensive part falls out:

$$S_t = \underbrace{\sum_{v=0}^{|V|-1} w_v N(t,v)}_{\text{does not depend on } x_{t+1}} + \sum_{u < x_{t+1}} w_u - \left(\sum_{u=0}^{|V|-1} w_u\right) N(t, x_{t+1})$$

**The verifier can compute the entire $O(|V|)$ vocabulary noise scan on its own CPU without knowing what the hidden tokens are.** That sum depends on the public vocabulary weights, seed and position $t$. Because the equation has no cross-token terms and the vocabulary weights $w_v = w^h_{\lfloor v/W\rfloor} w^l_{v \bmod W}$ are rank-1, we split the equation (**LinearSplit**):

- Your CPU computes all public terms plus all $O(|V|)$ vocabulary noise scans.
- The program running in the SP1 virtual machine (`hidden-zk/core/src/check.rs`) proves only the hidden tokens, salted commitments, forbidden-token rules, and Merkle membership into FlashProve 2's batch root.

The public scan still runs on the client. Inside the zkVM, computing sampling noise for one hidden reasoning token takes **one BLAKE2b compression** compared with 8,016 for a full scan. The greedy replay above skips this term entirely. Separate execution measurements give the instruction counts (2,493 RISC-V instructions/token, 404 for greedy reasoning and 234 for hidden system prompts). Products over $p = 2^{128} - 9\cdot 2^{32} + 1$ accumulate in four 128-bit limbs (`Sum([u128; 4])`), reducing at 32-row boundaries and span end. In the isolated scalar calculation with fixed independent coins, FlashProve 2’s mask $m$ is uniform and used once, so $a_{\text{val}} - s_{\text{pub}}$ is uniform. The full protocol still discloses lengths and scores.

---

## What can go wrong between the model and the customer?

![Architecture and LinearSplit](../paper/figures/fig_arch_split.png)

A valid proof can coexist with a misleading bill, a privacy leak or a missing audit. Here are four checks we made while building the service.

1. **Where does private reasoning end?** Moving a token across the boundary preserves the tape but changes the bill. The guest excludes terminators from hidden reasoning. The client requires a public reasoning terminator or stop immediately afterwards, or a reply that exhausted its budget. The 120 Lean theorems include boundary, framing, split and accounting properties of the specification. Five token counts are bound by the audit. Cache hits remain signed claims.
2. **A privacy setting that verification alone cannot confirm.** SP1's inner STARK is not zero-knowledge; privacy rests on the outer `gnark` PLONK wrap. While auditing SP1 v6.10.0, we found stock `sp1-recursion-gnark-ffi` did not pass `WithStatisticalZeroKnowledge()`. Both default and patched proofs verify under the exact same `plonk_vk.bin` and both randomize across runs, so neither test confirms the privacy setting. We patched the wrapper and confirmed under scripted randomness that random field draws rise from **12 to 14** and the quotient commitment $H$ shifts by exactly the two blinding terms (`benchmarks/hidden_zk_zk_option.json`).
3. **Token boundaries in server-sent events (SSE).** Two BPE token sequences can decode to the same UTF-8 string, and multi-byte characters split across SSE chunks. Instead of asking the client to re-tokenize text, our `bytes-v1` frame attaches raw token byte lengths and negative allowlisted control-token IDs (`"fp": {"b": [4, 3, -128015]}`), reconstructing the exact token tape losslessly.
4. **Sampling and audit coverage.** A noise mismatch can change the chosen token. The Triton microbenchmark took 102.4 μs at batch 64 and temperature 179/256. Greedy requests bypass this sampler. The gateway retained 99.5% of generated-token throughput at concurrency 64 without inline proofs. Every load request hit its 256-token cap. Selection is also separate from admission. An over-quota challenge can be refused, and a bill can match a signed receipt while an audit remains unresolved.

On a toy-model protocol harness where the attacker holds the provider's signing key (`benchmarks/adversarial_matrix.json`), **60/60** attacks were handled (54 `REJECTED`, 6 `FAULT_OR_UNSETTLED`, 0 accepted), and flipping every byte of the 964-byte proof and 32-byte public values (996 positions × native and WASM = 1,992 checks) rejected 100%.

---

## Ten coding tasks, five configurations, 50 verified replies

![Ten coding tasks under five configurations](../paper/figures/fig_antinerf_5arm.png)

From a 30-task suite we obtained 30 reference replies, 30 quantized replies, 29 substitutions (T11 rejected at receipt checking), 10 prompt changes and 15 reasoning cuts. We audited T01–T10 in every condition with an 8,162-token context limit and greedy decoding. The 50 bundles share 25 FlashProve 2 batch proofs and five hidden-span proofs. Each ten-request round took about 11.2 minutes to prove (67.4 s per request amortized). Offline verification averaged 0.71 s per request.

In this study grade 1 gives the tightest bound. Grades 1 through 5 meet the single-reply rule. Grade 6 gives no useful bound. The number printed for a grade is an upper bound on the deviation. It does not tell us the exact gap.

| Service configuration | Programs passing tests | Replies outside the limit | Grades observed |
|---|---:|---:|---|
| Original 8B | 10/10 | 0/10 | 1 |
| 4-bit weights | 9/10 | 1/10 | 4–6 |
| Smaller-model route | 6/10 | 10/10 | 6 |
| Changed system prompt | 9/10 | 0/10 | 1–4 |
| Reasoning capped at 128 tokens | 10/10 | 0/10 | 1–3 |

**Quantization changed every grade.** The original earned grade 1 on all ten tasks. With 4-bit weights one reply earned grade 4, eight earned grade 5 and one earned grade 6. A yes-or-no decision hides most of that change. Ten examples do not tell us how well a threshold would work on new traffic.

**The score and the program tests disagreed in both directions.** The [version sorter](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06) passed its tests and exceeded the limit. The [role lookup](https://s-jol.github.io/FlashProve-Serve/compare.html#Q08) counted Alice twice and met the limit.

Across the four modified configurations, 29 of 40 replies met the single-reply rule. The prompt-change experiment scored replies against the original prompt. Separately, all ten capped replies recorded 128 reasoning tokens. A count alone cannot explain why generation ended there. The [study data](https://github.com/s-JoL/FlashProve-Serve/blob/main/benchmarks/h800_8k_5arm/results.json) include all 50 scores. The first three rows have complete public replays.

---

## What can a passing score miss?

![How private reasoning affects the score of a short visible answer](../paper/figures/fig_boundaries.png)

**A separate sampling study.** The [historical experiment](../benchmarks/score_t07.json) used a floating-point approximation on an RTX PRO 6000. At temperature 1 the compiled FlashProve 2 rule passed all eight groups of 30 original replies and all eight INT8 groups. The prompts repeat across seeds. These proxy scores cannot establish a false alarm rate for sampled proofs.

**How much can hidden reasoning dilute a visible change?** In a separate float32 proxy study at 179/256, we changed only the last 48 or fewer public tokens to NF4. Adding 960 honest reasoning tokens lowered the group score (a weighted measure of deviation) from 2.955 to 1.067 on 89 long examples. On 237 examples, including all available reasoning lowered it from 4.769 to 1.334. Under our extended thresholds, **98.4%** of resampled groups of 30 then passed. The short tail alone was below the minimum length for a verdict. An early prototype separately re-proved eight intervals on two synthetic calls. Short-span calibration remains open.

## What would audits cost a provider?

We projected the extra GPU time using the published H100 rates for FlashProve 2 (`benchmarks/fleet_cost.json`, `fastest`, 64 req/proof; no live fleet measured):

| Workload | Base A @ 1% | Base A @ 5% | Base B @ 1% | Base B @ 5% |
|---|---:|---:|---:|---:|
| Single-turn 1K | +6.1% | +28.4% | +10.8% | +52.1% |
| Single-turn 8K | +9.2% | +44.3% | +15.4% | +75.0% |
| Single-turn 32K | +11.4% | +54.8% | +17.1% | +83.6% |

For a 30-turn agent, serving time includes decoding. At FlashProve 2’s 60× proof-to-serving ratio the projection is +61.3% (1% audit) and +304.7% (5%). Using its 163× ratio from a 133-turn trace while retaining the 30-turn HiddenZK workload gives +165.8% and +826.9%. This extrapolation uses a different baseline from A and B.

Our research setup took 67.4 seconds per request on average. In a separate 32-turn chat, reusing shared prompt rows cut warm proving time from 166.4 to 59.7 seconds. This saves repeated work. It does not certify what the server kept in its key–value cache.

**Trust assumptions.** The outer proof uses BN254. Migrating the wrapper would require a compatible implementation, new verification material and validation. With public weights and a known prompt, customers may reconstruct reasoning from the seed. Physical KV-cache use remains outside the proof.

---

## Run the checks locally

Run `node demo/verify.mjs` from the replay archive to verify all 30 replies across three configurations. Both archives support `python3 demo/replay.py` for T06, T08, T07 and T01. The source-only copy omits the large proof files.

```bash
python3 -m http.server -d demo 8000     # open http://localhost:8000/index.html
python3 -B lean/audit.py                # audit all 120 Lean 4 theorems (0 sorry)
```
