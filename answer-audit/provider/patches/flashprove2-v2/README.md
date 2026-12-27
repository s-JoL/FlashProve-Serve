# Engine patches for FlashProve 2 v0.20.0 (c0b9013)

    git clone FL2 TREE && git -C TREE checkout c0b9013
    ./apply.sh TREE                       # v1 (../flashprove2), blackwell, qknorm, nested, in this order
    ./apply.sh TREE qknorm                # or some of the sets
    ./check.sh FL2                        # git apply --check of each set alone and of all together. It only reads FL2

| Patch | What it changes | Who needs it |
|-|-|-|
| `blackwell/0002-one-card-keys` | Planner, limits and setup take `cards = 1` with full security, in frames of int_general at a context of 1,024 or 8,191. Tiles and codes are laid for the memory of one 96 GiB card. Two sum-checks that made honest one-card proofs fail are mended | whoever proves on one card |
| `blackwell/0003-dry-run-cuda-12.8` | `build/dry`, the prover's allocator without a card, runs under CUDA 12.8 | whoever fits a key to a card there |
| `qknorm/0001-types-qwen2-qwen3` | The converter takes the types qwen2 and qwen3. The same as v1's 0001, so `apply.sh` passes over it on a tree with that one | Qwen 2.5 and 3 |
| `qknorm/0002-converter-norms-by-head` | Mends two faults of the converter in models with norms on q and k by head | Qwen 3 |
| `qknorm/0003-source-words-qwen3` | `python -m statement.source` writes the text of a Qwen 3 checkpoint | Qwen 3 |
| `qknorm/0004-factor-by-group` | The converter gives each group of plain neurons its own factor | Qwen3-4B, which is too far from its floats without it, and also wants a text of d_model 4,608. It changes how other dense models are converted too |
| `qknorm/0005-factors-on-the-card` | The GPU prover takes any factors by group. Upstream's kernel knows one, and a louder group behind which only padding comes. For others it computes a wrong stream | whoever proves a model converted with 0004 on a card |
| `nested/0001-export-depths` | The verifier's `--export-client-inputs` also works on nested batches, and writes how many spans each request shares. Wants v1's 0002 | clients of hidden requests |
| `nested/0002-share-common-text` | `nest()` shares the longest common beginning of two turns in whole spans, but no more than the earlier turn's key `common` allows | chats whose template drops earlier reasoning, and hidden requests |
| `nested/0003-chats-in-a-class` | Nested chats in frames, for int_general without attention windows | multi-turn chats |
| `nested/0004-batching-nested` | `batching = nested` in the parameter file, and `chats` in `shown` | the same |
| `nested/0005-prove-chats` | `run/prove.py` nests the turns of one verifier's chats | the same |

`blackwell/0001`, the port of the GPU prover to `sm_120`, is applied first once its file is there. Until then the GPU prover's code is upstream's.
The sets blackwell and qknorm stand alone on a clean tree. nested wants v1's 0002 first.

The norm by head is FL2's own (spec, rules, kernels, audit). The qknorm patches make its converter take Qwen 3, and 0005 lets the GPU prover compute what 0004 converts.

## What stays as it was

Verifier: only the export (v1's 0002, `nested/0001`) and the build for WebAssembly (v1's 0003) differ from upstream. `proved/`, `lean/`, `client/` and `cpu/`
have no change. FL2's 28 listed plans and five of its example classes (hidden, hidden-8K, hidden-128K, maverick-public, nemotron-public) derive the same records
in a clean tree and in this one.

`ROOMY` in `plan/taped.py`, the size of a first trial of the verifier circuit, goes from 200 to 400 units for all keys, since a one-card key of 4,096 or 8,191 tokens doesn't fit
200. The trial only counts records. On an eight-card key (dense 8B text, 64 slots of 1,024) both values led to the same fitted sizes.

## Tested on the merged tree

v1's patches and all of the above but `qknorm/0005` in order on c0b9013, without `blackwell/0001`. No GPU was used. 0005 has its own tests, below.

| Check | Result |
|-|-|
| `check.sh` | each set applies alone (nested behind v1's 0002) and all together |
| `tests/` required, takes, host, catalog, formats, spec, pinned, nest, head_norm, look; `run/tests/fill.py` | ok |
| toy of one card, CPU prover, plain dense model | YES, 689,690 bytes; also in the class with 2,048 rows, 906,946 bytes, and in one with three key lengths (64, 128 and 256 tokens), 715,346 |
| the same, Qwen 3 with norms on q and k | YES, 2,688,858 bytes, logits 1.01% off |
| the same, nested chats (`tests/menu_chats.py`, 7 turns) | each turn gets what it gets alone, 1,027,930 bytes. Changed tokens, another chat's history or place, a missing history and forged layouts are refused |
| a verifier built from clean c0b9013 | says YES to the plain toy, Qwen 3 and the nested chats, and NO to a flipped bit in each |
| dense 8B text, full security, one card, nested, three keys together | passes `plan/audit`, below |

The three keys, from FL2's audit and `plan.size`. The indexer took 33 minutes and 33.0 GB of RAM with `PLANNERS=1`:

| key | bits a round | in all | without work | batch proof |
|-|-|-|-|-|
| 1,024 tokens, 8 slots | 129.12 | 121.25 | 99.92 | 10,795,824 bytes |
| 4,096 tokens, 4 slots | 129.04 | 121.17 | 99.88 | 14,853,545 bytes |
| 8,191 tokens, 2 slots | 129.12 | 121.17 | 99.90 | 14,738,185 bytes |

These are plans: the bytes are what the planner expects, and no proof was made with the keys. A key of 4,096 tokens lives in the context of 8,191, since FL2 has none of 4,096.

0004 of qknorm got one more paragraph of documentation after these runs. The code is what was tested.

### `qknorm/0005`, on the card

On one RTX PRO 6000, behind all sets and the port to `sm_120` as it was on 24 December, whose file isn't here yet.

| Check | Result |
|-|-|
| `tests/counts.py`: a dense model and one with experts, both in a one-card class and in frames. Their halves have 2 to 16 groups with up to 9 different factors in mixed order, in each model one with at least 4. In the class some are 0 | the CPU prover's proofs get YES, and the GPU prover writes the same 793,882, 795,194, 3,217,842 and 3,215,122 bytes, whether padding is worked or skipped |
| the same without 0005 | the class's dense model ends in a division by zero, the frame's in "the verifier would refuse this proof". The other two weren't tried |
| the usual toys for one card: the two models in frames, `ten`, `class` and `turns` of `tests/row.py`, Qwen 3 | the CPU prover's bytes, as before |
| Qwen3-4B on 24 rows by FL2's `functions/menu/score.py` | NEAR, with the KL of the evaluation in torch to its last digit. Without 0005 TOO FAR: 23% other first choices |
| the card's time in the neurons of a batch | unchanged for a layout with one louder last group (741.2 ms of 741.4, 16 x 1,024 tokens of an 8B model). Qwen3-4B's 1,002 runs of equal factors take 2.72 s for 36 x 1,024, where the one pass that got them wrong took 1.28 s |

The time grows with the runs of equal factors, so it tells about how often they change along a layer.

## Not claimed

- **Keys are unkept.** FL2's Lean demands eight cards and knows no nested layout, so the indexer wants `--unkept`, and the bits above are those of FL2's own audit
  (`plan/audit`), not of a theorem. Clients check with the Rust verifier, not with `klv`.
- The plans above need no GPU and say nothing of speed or of memory on a card. Real proofs have their own receipts in `benchmarks/`.
- One card is taken for int_general alone: no bf16, no int_transformer, nothing past 8,191 tokens.
- Nested turns share one batch, and all clients of that batch see which requests are turns of one chat and where they part, to 32 tokens.
  `run/service.py` doesn't nest.
- A toy has 15 bits of security a round. It shows that honest proofs are accepted, and nothing about soundness.
