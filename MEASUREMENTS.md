# What we measured

These are separate experiments with DeepSeek-R1-Distill-Llama-8B and synthetic prompts. The profiles, prompts and hardware arrangements differ. Proof checks can be repeated offline. Timing, energy, queuing and machine placement come from experiment logs.

## Can vLLM keep serving during a proof?

Yes, in a private two-host pilot on December 24, 2026. The inference host ran vLLM 0.35.0 with BF16 weights, a 16 GiB RTX 4070 Ti SUPER and about 4 GiB of CPU offload. The proof host used an RTX PRO 6000 Blackwell Server Edition with 96 GiB of VRAM. The application limit was 996 tokens, including private spans. The customer selected each of these two responses explicitly after delivery.

| Observation | SDK request | Browser request |
|---|---:|---:|
| Recorded visible answer, abridged | 180 seconds | 42 |
| Public prompt / system / reasoning / visible incl. controls | 20 / 28 / 80 / 13 | 17 / 28 / 271 / 4 |
| Request to signed receipt | 31.685 s | ~94 s |
| Challenge to customer verdict | 1,668.761 s | ~1,702 s |
| FL2 process including self-checks | 101.891 s | 106.172 s |
| HiddenZK proof phases | 248.979 s | 254.516 s |
| FL2 proof bytes | 11,763,490 | 11,751,714 |
| PLONK proof bytes | 964 | 964 |
| GPU energy in those two intervals, summed | 15.0386 Wh | 15.2021 Wh |
| Whole-reply score [G, K, E] | [0, 0, 1] exact | [1612, 0, 1] approximate |

The first audit spent 1,317.891 seconds outside the two measured proof intervals. This includes lock contention, startup, export, transfer and client handling. The second audit waited behind the first one. The energy figures exclude inference, CPU energy, networking and queueing. Neither observation estimates fully batched throughput or price.

The customer sent 22 additional SDK requests during the first audit. All 22 returned visible text and signed receipts. The median first visible text took 17.831 seconds. The median signed response took 20.478 seconds. **Only one** request fell entirely within the first FL2 process, and another overlapped it partially. The rest demonstrate availability while the audit was outstanding. These counts use conservative margins for clock resolution. See the [request timeline](demo/results/first-timeline.json) and the [native result](demo/results/first-report.json).

### A separate paired check

We alternated direct vLLM calls and gateway calls from the same provider host. The eight pairs used the same questions and system prefix, temperature zero, concurrency one and a 96-token generation budget. We excluded one warm-up per path. Every pair had matching prompt and reply lengths. Three signed calls completed entirely within the first HiddenZK proving interval.

| Path | Completed | Generated tokens | Median wall time | Reached budget |
|---|---:|---:|---:|---:|
| Direct vLLM | 8 | 761 | 32.919 s | 6 |
| Signed gateway | 8 | 761 | 31.677 s | 6 |

Both paths used the same running replica with the sampler installed and FL2 sampling inactive. The direct path used token IDs and the signed path included the handshake, recording and signature checks. This small experiment cannot establish zero overhead, a speedup, or the cost of nonzero-temperature sampling. Four signed replies had no visible tokens. Count a signed empty response separately from a usable answer.

[Workload](demo/results/paired-plan.json) · [Timing rows](demo/results/paired.jsonl) · [Summary](demo/results/pairs1-summary.json) · [Harness](provider/pilot/paired.py)

## Can the customer pick the sample?

In an earlier single-GPU pilot, the customer collected 100 signed, nonempty answers, then selected five uniformly without replacement. All five verified, two with exact scores and three with approximate scores. They accounted for 1,664 of 39,686 tokens. The other 95 had receipts only. The time from draw to all five checks was 829.943 seconds, including three failed attempts. vLLM was stopped to let the proof service take the GPU.

See the [experiment report](demo/results/README.md), [100 calls](demo/results/canary1.json) and [retry log](demo/results/prover.json). The adapter also supports one or two selections per 100 requests. The five-selection run and the following one-selection run use different generation budgets and hardware.

### One random selection on separate hosts

We used the same 100 synthetic questions, four concurrent requests per wave, temperature 0.7 and a 256-token generation limit. We observed 100 signed responses, 34 at the limit and 73 with nonblank text. All 27 empty responses reached the limit. Median time to first nonblank text was 42.667 seconds among the 73. Median time to receipt across all 100 calls was 76.194 seconds. We separately counted a signed empty response and a usable reply.

The customer selected one response after the full window closed. That response accounted for 248 of 24,037 tokens. The completed audit returned an approximate score in 476.491 seconds. The [aggregate results](demo/results/window-100.json) omit the live ledger, request IDs and contents. They record an observation and cannot independently establish the draw or verify its proof. Neither 100-call window estimates the effects of the sampling rate in isolation.

## What about longer requests?

The [two-receipt demo](demo/README.md) uses a separate recorded 7,791-token request. The original had 7,207 public prompt, 83 private system, 447 private reasoning and 54 visible tokens. The operator supplied a signed 448-token test claim and a matching usage record. The same FL2 score fails the schedule for the longer claim. This is a controlled example and does not imply every discrepancy fails at that particular check.

A separate four-turn chat used 4,690, 4,834, 4,983 and 4,856 tokens. The sum includes repeated history. The proof shared 12,992 positions across the batch. Shared proof positions do not establish a cache hit. An earlier attempt [could not be proved](demo/results/chat-not-provable.json) because of a token numbering mismatch. A new conversation ran under a corrected profile. See the [full record and limits](demo/README.md).
