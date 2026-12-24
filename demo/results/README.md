# A customer-selected audit on a live 8B endpoint

**24 December 2026 · private engineering pilot.** The client recorded 100 streamed calls, drew five after signature checks, and independently verified all five. The provider stopped vLLM before proving on its only GPU. A CPU process served a separate call during the proof. This trial cannot establish uninterrupted GPU serving, production throughput or a long-term service level.

[Request-level results](canary1.json) · [FL2 resource and retry log](prover.json)

## Setup and observed results

The service ran DeepSeek-R1-Distill-Llama-8B BF16, with a 996-token context cap, FL2 sampling at 179/256 and a private system prefix. The Mac used OpenAI Python SDK 3.76.1 through the local adapter and an SSH tunnel. The profile was pinned before inference. The client fixed 100 short bilingual synthetic prompts, a 650-token reply budget and a uniform five-of-100 request draw. The schedule used waves of eight, with no replacements. Plan and profile digests are in the results. This exploratory run did not compare matched native-vLLM traffic.

| Observation | Result |
|---|---|
| SDK completion, signed receipt, nonblank text | 100 of 100 on all three measures. 99 stopped and one reached its limit |
| First nonblank text, p50 / p95 | 2.602 / 4.684 seconds, measured from SDK dispatch |
| Complete response, p50 / p95 | 2.954 / 5.109 seconds. The 100-call window took 66.068 seconds |
| Usage | 1,881 public prompt, 11,700 hidden system, 22,527 hidden reasoning and 3,578 visible tokens, totaling 39,686. The 7,488 cached tokens are a declared subset |
| Client selection | 5% of calls, 1,664 tokens or 4.19% of the window. All five passed, 95 unselected |
| Whole-reply scores | Two exact scores, three approximate. The three reported upper bounds on mean gap were 0.0056, 0.0059 and 0.0085 nats |
| Shared evidence | One 11,761,762-byte FL2 proof and one 964-byte PLONK proof. Downloaded bundles totaled 80,977,004 unpacked bytes across the five requests |
| First draw to all five verified | 829.943 seconds, including failures, retry, download and verification |
| Queue probe outside the window | The 101st request completed on vLLM in 1.830 seconds after challenge acknowledgement, before the operator drained vLLM |
| Active-proof probe outside the window | The 102nd call completed on the same BF16 weights on CPU in 51.576 seconds. A separate targeted audit passed in 358.765 seconds with an exact score |

The five successful proof checks do not cover the remaining 95 answers. A score concerns the reference computation over a whole sequence. It does not establish actual hardware execution, the quality of the visible answer, or whether external tools ran. The 102nd call adds a separate diagnostic and never enters the original sample.

## What failed

The first two proof attempts treated independent calls as a single conversation with a shared prefix of 96 tokens. The single-turn statement excludes this layout. The gateway now assigns independent calls distinct conversation IDs. The third attempt passed the model check but could not start the hidden proof because another process occupied GPU memory. The fourth attempt verified the same five selections with the same signed records and model profile. Its FL2 phase took 100.50 seconds and PLONK took 233.2 seconds. All three failures count toward the reported elapsed time.

The upstream verifier checked both setup proofs and batch heads. The extended client checked the customer records and HiddenZK statements. The GPU was an RTX PRO 6000 with ECC disabled and an unkept key. The CPU probe took place after the inference GPU had been released. No requests tested the handover interval.

## Separate operator deployment

The [provider integration](provider.json) used a second receipt key, a separately pinned profile and the actual shared GPU and memory locks. The vLLM startup probe checked 32 sampled tokens against the reference rule, observed seven non-greedy choices and confirmed that an unsupported temperature was refused. A normal, non-streaming OpenAI SDK call asking for Japan's capital returned Tokyo. The customer adapter signed off on the receipt after 2.004 seconds. The customer requested a proof for that ID about 21 minutes later, after vLLM had stopped. This request belongs to a different ledger and does not count toward the random sample.

The targeted audit completed on its first challenge in **2,419.065 seconds** (40 minutes 19 seconds) under contention. FL2 waited 527.75 seconds for the shared lock and took 100.2 seconds to compute. The remaining time included the second resource queue, hidden proving, download and customer verification. The proof had an exact whole-reply score. The exported evidence passed offline replay and an independent check of the two setup commitments and FL2 batch using the unmodified verifier. A single observation cannot establish a percentile or availability guarantee.
