# engine/blackwell/r1-distill-8b/: one key for DeepSeek-R1-Distill-Llama-8B on one card

One class and one commitment of the weights serve three rooms. Each room takes 16,384 tokens a batch, and nests the turns of a chat.

| room | slots x tokens | card, 2 GB spare included | batch proof, planned (at most) |
|-|-|-|-|
| `to1K` | 16 x 1,024 | 51.00 GB | 11,758,460 bytes (11,805,858) |
| `to4K` | 4 x 4,096 | 58.62 GB | 14,853,545 (14,911,426) |
| `to8K` | 2 x 8,191 | 72.00 GB | 14,738,185 (14,792,538) |

FL2 has no more than 2 slots of 8,191 tokens on one card, so equal batches mean 16, 4 and 2. The key was planned once. Card figures are those of the dry run (`results/fits.jsonl`).

| File | |
|-|-|
| `dense-8b.model`, `.constants`, `.constraints`, `onecard.par` | the class, what a proof must say, and the key |
| `r1.safeguard/` | the safeguard's question, in the model's tokens |
| `prepare.sh` | conversion, key, the site's steps ahead of its commitments, dry runs of all programs |
| `commit_site.sh`, `words.sh`, `key.sha256` | the GPU steps. `../../qknorm/` uses the same script with its own words and digests |
| `turn.py` | FL2's `--turn`: takes the lock, samples card, container and disk by `../../measure.py`, writes `gpu.jsonl` and `samples.jsonl` |
| `capped.py` | runs a command and kills it above a limit of memory |
| `bits.py` | FL2's audit of a key by program and room, cut to two decimals |
| `score_ahead.py` | FL2's step `scored` by itself, ahead of the commitments' disk |
| `one-card-rooms.patch` | `run/long/setup.py` asks for the disk and the cards that a key of one card needs, not for eight cards' |
| `ecc-off.patch` | the prover takes a card without ECC if `PROVE_WITHOUT_ECC` is set. Without it nothing changes |
| `results/` | the raw figures |

## Bits

By FL2's own `plan/audit`, which passed for all, cut and not rounded. FL2 asks for 128 a round and 119.5 in all.

| program | a round | in all | without work |
|-|-|-|-|
| `to1K` batch | 129.12 | 121.33 | 100.12 |
| `to4K` batch | 129.04 | 121.21 | 99.94 |
| `to8K` batch | 129.12 | 121.21 | 99.96 |
| one-time proof of the weights | 133.03 | 126.60 | 106.03 |
| one-time proof of the safeguard | 133.01 | 128.72 | 106.28 |
| links of further copies: weights, safeguard | 133.03, 133.03 | 130.50, 130.60 | 106.88, 106.94 |
| five indexes, each | 185.25 | 185.25 | 185.25 |
| **all that a client of `to1K` relies on** | **129.12** | **121.28** | **100.05** |
| **`to4K`** | **129.04** | **121.17** | **99.88** |
| **`to8K`** | **129.12** | **121.17** | **99.90** |

**The key is `--unkept`**: FL2's Lean demands eight cards and knows no nested layout, so no theorem covers these bits.

## Nearness

Against PyTorch in float32, bf16 of the same rows in brackets. FL2's own scorer on the card and a torch evaluation print the same figures. The integers ahead of the head are equal between the two at all
16 x 1,024 places, and the torch evaluation equals `reference/int_general.py` after each layer on 40 tokens.

| rows | tokens | gap, 99.5th percentile | KL x 10^5 | other first choice |
|-|-|-|-|-|
| all of 1,024 | 16,368 | 0.0326 (0.0379) | 32.7 (43.9) | 0.89% (1.10%) |
| chat | 6,138 | 0.0222 (0.0240) | 25.0 (33.9) | 0.86% (1.14%) |
| prose | 4,092 | 0.0406 (0.0459) | 33.1 (47.1) | 0.86% (0.78%) |
| code | 4,092 | 0.0282 (0.0354) | 29.9 (43.4) | 0.86% (1.27%) |
| languages | 2,046 | 0.0416 (0.0439) | 60.9 (68.9) | 1.12% (1.27%) |
| one row of 8,190 | 8,189 | 0.0787 (0.0396) | 113.8 (46.4) | 1.83% (1.00%) |
| its second half | 4,095 | 0.1026 (0.0449) | 183.1 (59.2) | 2.54% (1.05%) |

FL2 calls both sets NEAR: a gap of up to twice bf16's, a KL of up to three times. **The long row passes narrowly**, 0.0787 where 0.0792 is the most. It is texts joined to fill the room, and far into it the integers
are clearly farther from float32 than bf16 is. Single long chats weren't measured.

The model is converted without `qknorm/0004-factor-by-group`. That patch gives slightly nearer weights (KL 29.1), but the GPU prover of v0.20.0 takes only one factor besides the first
(`functions/ints/neurons.cu`), and so computed another function: 69.61% other first choices. FL2's step `scored` found it before any commitment. `qknorm/0005-factors-on-the-card`
has since mended the prover. The weights here stayed as they were, since they are near enough.

## Memory and disk

`prepare.sh dry`, no card used. The prover's allocator counts these, and the driver's own share comes on top. At most 0.62 GB of the host is pinned.

| step | program | card | written |
|-|-|-|-|
| `keep` | weights: master, setup | 46.35 GB each | 4.43 and 17.72 GB |
| | safeguard: master, setup | 64.81 GB each | 8.86 GB each |
| `index` | `to1K`, `to4K`, `to8K` | 77.26, 77.26, 76.49 GB | 8.86 GB each |
| | proofs of the weights, of the safeguard | **84.57**, 62.63 GB | 8.86 GB each |
| `unchecked` | the two one-time proofs, each made twice | 73.57, 8.10 GB | |
| `to1K.first` ... | a batch in each room | 51.00, 58.62, 72.00 GB | |

That is 84.2 GB on disk, and setup wants 87 GiB free. FL2 usually makes a second copy of the commitment at once, 26.6 GB more. One copy lasts for the key's 1,000 proofs, less a small reserve,
so `commit_site.sh` leaves the copy and the walk through all routes out. `WALK=1` puts both back.

The steps before the card, as measured: key 1,339 s and 31.33 GB of RAM with two planners, `ahead` 554 s and 42.04 GB, conversion 21 GB of disk, site 8.1 GB, key 3.6 GB.

## Run

    ./prepare.sh convert index ahead dry       # TREE, CONVERTER, B and R name the places. Only "convert" uses the card
    TREE=... ./commit_site.sh check            # is all there?
    TREE=... ./commit_site.sh                  # commitments, one-time proofs, a first batch in each room

TREE has the merged patches, the `sm_120` port and the two patches of this folder, and `./build.sh verifier proved road` has run in it. Its planner is the one that made the key.
Build `build/dry` with `ARCH=120` after `build/prove`, since FL2 otherwise builds it anew for another card. A newer build makes the fits again, about 2 minutes.

A call that breaks off is called again: it clears what the broken step left and goes on behind the last whole one. `UNTIL=index` and the like end ahead of a step.
If the prover leaves `private/HALTED`, the script stops until a person has read it and removed it.

Tried on the card with a toy key of one room (`../../toy_site.py`): its prover was killed in the first batch, and the calls behind it went on from there to the end. In a tree without the clients' programs the
batch was proved and held back, so `check` now asks for them. With this key only the steps ahead of the commitments have run.

## Not claimed

- **No batch had been proved with this key when this was written.** Above are plan, audit, conversion, scores and dry runs. The proofs' receipts go to `benchmarks/`.
- The card has no ECC. A flipped bit can spoil a proof, which the check behind each one finds. It could also reach a secret, which nothing here would find.
- The safeguard's question keeps empty places quiet. Nothing here shows that it filters.
