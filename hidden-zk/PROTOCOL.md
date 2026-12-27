# HiddenZK wire protocol, version 1

Normative for `hidden-zk/`, `gateway/`, `client/` and `demo/`; [docs/PROTOCOL.md](../docs/PROTOCOL.md) explains the reasons. The reference for the scoring rule is FlashProve 2 `v0.20.0` (`c0b90132`), unmodified.
Integers are little endian. `F` is FlashProve 2's field, p = 2^128 - 9·2^32 + 1; an `F` is 16 bytes and must be `< p`.
`H(b)` is the first 32 bytes of plain BLAKE2b-512(b), as in FlashProve 2. `FH(b; tag)` is FlashProve 2's tagged hash (`spec/MACHINE.md`).

## 1 Tape

A request of FlashProve 2 is a prompt of `P` tokens and a reply of `R` tokens; `n = P + R` and `x_0 … x_(n-1)` is their concatenation.

    x = [ start | sys_hidden | prompt_public | ahead | hidden_think | visible ]
          \________ prompt, P tokens ______/ \_______ reply, R tokens _______/

- `sys_hidden = x[sys_start .. sys_start + sys_len]` lies inside the prompt and `sys_start >= 1`: the first token (BOS) is always public.
- `hidden_think = x[think_start .. think_start + think_len]` lies inside the reply. `ahead` is usually empty.
- Mode A has `think_len = 0`, mode B has `sys_len = 0`, mode C has both. Both lengths 0 is invalid: such a request uses plain FlashProve 2.
- All positions and lengths are public. Every token outside the two spans is public.

**Six billing fields** (all from the tape except `cached`):

| field | value |
|-|-|
| `prompt_public` | `P - sys_len` (BOS and template tokens included) |
| `hidden_system` | `sys_len` |
| `hidden_reasoning` | `think_len` |
| `visible` | `R - think_len` (`ahead` and the control tokens `</think>` and EOS included) |
| `cached` | a signed claim of the provider, `<= P`; a subset of the prompt; no proof covers it |
| `total` | `prompt_public + hidden_system + hidden_reasoning + visible` |

## 2 FlashProve 2's client equation

After verifying the batch proof the verifier holds, for request `number` of `count`: the batch root, the value, coins
`k[0..8]` (7 without a safeguard), row weights `r[t] = rh[t / 32]·rl[t % 32]` and vocabulary weights `w[v] = wh[v / W]·wl[v % W]`, `W = |wl|`.
FlashProve 2 accepts the request iff its receipt leads to the root and

    value = mask + k0·G + k1·K + close + sum over rows t of r[t]·( k2·x_t + k3·x_(t+1) + k4·judged_t + k5·end_t + k6·S_t )

    judged_t = 1 for P-1 <= t <= n-2;   end_t = E at t = n-2, else 0;   x_t = 0 for t >= n
    S_t      = sum_v w[v]·(N(t,v) - N(t,x_(t+1)) + [v < x_(t+1)])   for judged t, else 0
    close    = k7·(1 + 2·marked)·r[closing row], only with a safeguard: the last judged row plus the export's closing_lag.
               marked = 1 if the export's line is marked and the seed is 32 bytes 0xff, else 0

Sums over `v` or `u` run over the vocabulary, also where `|wh|·|wl|` is larger.

`N` is FlashProve 2's Gumbel noise (`spec/ENDS.md` section 2). With shared slots `r[t]` reads `r[row0 + t]`. A request may fill its slot to the end:
`row0 + n` may be one more than the number of rows, and the row that the last token lacks counts as `r = 0`.
Outside this version are keys whose requests share spans with other requests (`depths`, chats in `spec/ENDS.md` section 7) and the long keys in bf16, whose requests
are cut into pieces with coins of their own. The export of patch 0002 refuses both.

**The split.** The equation is a sum with one group of terms for each token. For a hidden token `v = x_t`:

    hidden(t) = k2·r[t]·v + k3·r[t-1]·v + [t >= P]·k6·r[t-1]·( sum_{u<v} w[u] - (sum_u w[u])·N(t-1,v) )

Everything else, with the term `sum_u w[u]·N(t-1,u)` of each hidden reply row, is `scalar_public`. The client computes it on
its CPU from public tokens, the score and the seed. The full-vocabulary scan stays outside the zkVM. The client also makes FlashProve 2's other
checks of a request, which concern public values alone: `n` fits the rows, `x_0` is the key's start token, score and temperature are listed.
The guest proves

    scalar_public + sum over hidden t of hidden(t) + mask = value.

`mask` is a uniform one-time pad that FlashProve 2 already commits in the seal, so `value - scalar_public` tells nothing of the hidden tokens.

## 3 Public blocks

`vec F` and `vec u32` are a `u32` length and the items. FlashProve 2 draws randomness separately for each input line. A *batch block* contains the inputs shared by the requests on that line. A batch with multiple lines produces multiple blocks. A *request block* holds the rest.
The client rebuilds both from its own record and its own run of FlashProve 2's verifier. Bytes sent by a provider are never used as a block.

Batch block:

| field | type | |
|-|-|-|
| magic | 8 bytes | `FL2HZB01` |
| count | u32 | requests in the batch |
| batch_root | 32 | exported by FlashProve 2's verifier after a YES |
| k2, k3, k6 | F, F, F | |
| vocabulary | u32 | |
| rh, rl, wh, wl | vec F, four times | the length of `rl` is 32 |
| forbidden_sys | vec u32 | strictly increasing |
| forbidden_think | vec u32 | strictly increasing |

Request block:

| field | type | |
|-|-|-|
| magic | 8 bytes | `FL2HZR01` |
| batch_digest | 32 | `H("fl2serve.coins" \| batch block)` |
| number | u32 | place in the batch |
| row0 | u32 | 32 · (first span of the request); 0 without shared slots. Row t of the request has weight `r[row0 + t]` |
| lid | 32 | FlashProve 2's safeguard leaf hash; the client requires 32 zero bytes if the key has no safeguard |
| value, scalar_public | F, F | |
| temperature | u32 | 256ths, `<= 320` |
| seed | 32 | |
| P, R | u32, u32 | |
| sys_start, sys_len | u32, u32 | `0, 0` if absent |
| think_start, think_len | u32, u32 | `0, 0` if absent |
| public_tokens | vec u32 | all tokens outside the spans, in order |
| sys_commit | 32 | zero if absent |
| stream_commit | 32 | zero if absent |
| context | 32 | `H("fl2serve.context" \| stage-1 receipt bytes)`; binds the proof to one receipt |

**One proof for many requests.** The PLONK wrap costs the same for one request as for hundreds, so a proof covers any number `m >= 1` of requests,
of one or more FlashProve 2 batches and of any clients. The guest commits exactly 32 bytes:

    H("fl2serve.proof" | m u32 | d_1 | … | d_m),    d_j = H("fl2serve.request" | request block j)

A client gets the list `d_1 … d_m` with the proof, recomputes the digest of its own block and finds it at its index. The other digests hide their
blocks, since each block holds a `seed` and a `context` that only its own client and the provider know. The client learns `m`.

The guest's input is a sequence of byte strings: `u32 batches`; then for each batch its batch block, `u32 requests`, and for each request its request
block and its secret block. The `d_j` are in input order.

**Domains.** Every string `fl2serve.…` that opens a hash here is padded with zero bytes to exactly 16, also those above.

**Commitments:**

    sys_commit    = H("fl2serve.system" | salt[32] | count u32 | tokens u32…)
    stream_commit = H("fl2serve.think"  | salt[32] | count u32 | tokens u32…)
    visible_commit = H("fl2serve.visible" | count u32 | public reply tokens u32…)

`sys_commit` is published ahead of any request, one for each deployed version of the system prompt, with its salt reused for that version.
`stream_commit` has a fresh salt for each request and is signed in the stage-1 receipt.

## 4 Secret block

`name[32] | salt[40] | mask[16] | blind[60] | sys_salt[32] | think_salt[32] | vec u32 sys tokens | vec u32 think tokens | path (32·k bytes)`.
The first four and the path come from FlashProve 2's receipt, which the provider withholds from the client for a request with hidden spans.

## 5 What the guest checks

For every request. Any failure aborts, so no proof exists.

1. The blocks are well formed, `batch_digest` is that of the batch block above it, spans lie as in section 1, `|public_tokens| = P + R - sys_len - think_len`, secret lengths equal `sys_len`, `think_len`.
2. Every token is `< vocabulary`. No system token is in `forbidden_sys`, no think token in `forbidden_think`.
3. `sys_commit` and `stream_commit` open to the hidden tokens (absent spans have zero commitments).
4. FlashProve 2's seal of the whole tape, seed and temperature, with `name` and `lid`, leads by `path` to `batch_root` at `number` of `count`, with nothing left over; `blind` ends in 20 zero bytes, as FlashProve 2's verifier wants.
5. The equation of section 2.

The client fixes `forbidden_think ⊇ {</think>, every stop token}` and `forbidden_sys ⊇ {all role, turn, think and stop tokens}` from its pinned model profile.
So a hidden span cannot contain the end of the reasoning, the end of the reply, or a fake turn.

The guest bounds a hidden span from inside. These checks of the client on public tokens bound it from outside, so that the counts have one lawful value:

- `ahead` is empty or the profile's fixed opening of the reasoning.
- The public token right behind `hidden_think` is `</think>` or a stop token, or the tape ends there. Else a provider could hide a shorter span and call the rest visible.
- A stop token stands at the reply's last place alone. It stands there iff `finish_reason` is `stop`.
- `finish_reason` `length` needs `R = min(the client's own limit, max_context of the profile - P)`. A client that sent no limit can't settle this.

## 6 Pins

`hidden-zk/PINS.json` fixes the SP1 version, the guest's program key, the SHA-256 of the guest ELF, of the noise table and of `plonk_vk.bin`.
A proof is 964 bytes: SP1's PLONK encoding. The public value digest is SP1's, over the 32 committed bytes of section 3.

**What the proof rests on.** PLONK over the curve BN254, which estimates put near 100 bits, and SP1's inner proofs, whose memory argument uses a second curve
over KoalaBear's extension of degree 7. On 6 December 2026 the Ethereum Foundation advised to treat BN254 as insecure, also against classical attackers. It published no
attack, and we know of no practical one. Who could break the curve could forge the statement of section 5, and with it the whole check of a request with hidden spans. Two things would not fall: the hidden tokens stay hidden, since the wrap is
statistically zero knowledge, and FlashProve 2's own proof, which is hash-based and all that a request without hidden spans needs. SP1 has announced a wrap over
BLS12-381. A change of curve changes the pins and nothing else here.

**Profile.** What a client fixes before its first request: a JSON object, encoded as a receipt is, whose SHA-256 stands in every receipt. Its keys:

    v: 1, id, served_model, vocabulary, start_token, max_context, temperatures (256ths), tokens {stop, think_end},
    forbidden_sys, forbidden_think, tokenizer {file, sha256}, template {…}, system_prompts {version: sys_commit},
    fl2 {key, key_digest, commitments {weights, safeguard}, …}, hidden_zk {program_key, …}, receipt_keys {key_id: Ed25519 public key}

`fl2.key` names FlashProve 2's kit beside the profile. `key_digest = H("fl2serve.fl2key" | u32 files | for each, in order of names: u32 length | name | SHA-256)`.

## 7 Stage-1 receipt

A JSON object without floats, encoded as `json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=True)`.
`sig` is Ed25519 over `"fl2serve.stage1\0" | encoding without the key sig`; the receipt bytes of `context` are that encoding too.

    v: 1, req_id, created (unix s), key_id, model (profile id), profile_sha256,
    request_sha256 (raw HTTP body), client_nonce, server_seed, server_seed_commit, seed, temperature (256ths),
    prompt_len, sys_start, sys_len, sys_commit, reply_len, think_start, think_len, stream_commit, visible_commit,
    framing ("bytes-v1" | "unsupported"), finish_reason,
    usage: {prompt_public, hidden_system, hidden_reasoning, visible, cached, total}, sig

    server_seed_commit = H("fl2serve.hand"  | server_seed[32]), given to the client before it sends client_nonce
    seed               = H("fl2serve.seed"  | server_seed[32] | client_nonce[32] | request_sha256[32])

So neither side picks the seed. `finish_reason` is `stop`, `length`, `cancelled` or `error`; the last two close a receipt that no audit takes.
`profile_sha256` is the SHA-256 of the bytes that `GET /v1/fp/profile` serves. All 32-byte values are lowercase hex.

`GET /v1/fp/hands?n=` gives `{"hands": [{hand_id, server_seed_commit, expires}]}`, each good for one request.
`POST /v1/hands` gives one such object by itself. A request names its hand and nonce in the headers
`X-FP-Hand` and `X-FP-Nonce`, or in the body as `"fp": {"hand_id", "client_nonce"}`. Without a hand the nonce is 32 zero bytes, and the provider alone chose the seed.
`framing` is `unsupported` only for clients without a hand, which get U+FFFD in place of bytes that are no UTF-8.

## 8 Stream

Chunks are ordinary `chat.completion.chunk` objects. A chunk with public reply tokens carries `"fp": {"b": [...]}`, one integer for each token in order:
`L > 0` is a text token of `L` raw bytes, `-(id + 1)` is a control token that has no text. The client takes the latter only for ids that its profile
lists as control tokens, so no text token is billed unseen. If a token ends inside a character, its bytes are carried into the next chunk. From the
first byte that can never be sent as UTF-8 on, all bytes of the reply wait and are sent once, as `"x": base64` in `fp` of the last chunk, so the order holds. The client cuts the byte stream at these lengths and looks each piece up in its pinned vocabulary.
The last chunk before `[DONE]` has `choices: []`, `usage` and `"fp_receipt"`.

## 9 Audit bundle

An uncompressed tar file, chosen by `?req_id=` if the audit has several requests. A request without hidden spans has `digests: []` and `index: 0`;
its `fl2/receipt` is one JSON line with number, score, bits, receipt and opening.

    bundle.json     {v, audit_id, req_id, number, count, score [G,K,E], lid, digests: [d_1 … d_m], index, files: {name: sha256}}
    stage1.json     the receipt, byte for byte
    fl2/            FlashProve 2's own files for the batch: proof, keep/, layout if any; the verifier key is pinned by the client, not taken from here
                    A yes on a batch counts only beside its commit proofs, keep/{weights,safeguard}.proof. The client checks these too,
                    under the kit's programs, and that they name the profile's commitments
    hidden.plonk    the PLONK proof; absent for a request without hidden spans, which has FlashProve 2's receipt line `fl2/receipt` instead

## 10 Verdicts

- `VERIFIED`: every check ran and passed.
- `REJECTED`: a check ran on authentic, complete material (a proof of 964 bytes, for one) and failed: bad signature, bad proof, wrong commitment, or counts that contradict the bill.
- `FAULT_OR_UNSETTLED`: a proof is missing, late or truncated, the network failed, a tool is absent, a pin is unknown, or a bill has no row or several
  for the request. It is neither a pass nor an accusation.

## 11 Version 2: the turns of a chat

This section describes the historical research build. The public snapshot includes the nested statement, guest source and a native fixture test. Its bundled Rust/WASM verifier targets version 1. The historical version-2 verifier, complete FlashProve 2 provider patches and keys are outside this package.

FlashProve 2 can lay the turns of a chat in one slot, so that a turn reads the spans of 32 tokens that it has in common with earlier turns and has rows for the rest alone.
Version 1's equation is wrong for such a turn. Version 2 changes the equation's rows, the request block and how secrets are packed. The batch block, all domains,
the commitments, the 32 committed bytes and sections 7 to 10 stay, with the additions named here. Its program is `hidden-zk/nested`.

**Two ways to go on.** A reasoning model's template takes earlier thoughts out of the history.

- *strip*, used in the recorded chats: each turn hides the system prompt and its own thought. It shares only the prompt of the turn before, since the thought behind that prompt is gone.
- *keep*: earlier thoughts stay in the prompt and are hidden there too, as in a tool loop. The research guest can represent this case. The rest is **not built**: a receipt
  that says where the past thoughts lie, and a gateway that puts them back. No client can check such a turn today.

### The equation

`x`, `P`, `R` and `n` are of the turn's whole history and its reply. `o = row0` is its first own row, and it shares `H = 32·h` tokens, in whole spans of 32.

    row(t) = t            for t < H     a shared token has the weight of the row at its position
             o + t - H    for t >= H    an own token has that of the row where it lies

    value = mask + k0·G + k1·K + close
          + sum_{t<n} r[row(t)]·( k2·x_t + [t >= H]·k3·x_(t+1) + k4·judged_t + k5·end_t + k6·S_t )

    close = k7·(1 + 2·marked)·r[row(n-2) + closing_lag]

A shared row has no term for its next token. `judged`, `end`, `S_t` and the noise `N(t,v)` go by the position `t` in the turn's own text. FlashProve 2 wants `H <= o`, `H < P` and
`o + n - H <= rows + 1`, so no shared row is judged, and a turn's score is of its own reply. A hidden token `v = x_t` adds

    hidden(t) = k2·r[row(t)]·v + [t > H]·k3·r[row(t-1)]·v + [t >= P]·k6·r[row(t-1)]·( sum_{u<v} w[u] - (sum_u w[u])·N(t-1,v) )

wherever its span lies: under shared rows, across their end, or in own rows. With `H = 0` all of this is section 2.
[NestedSplitEquivalence.lean](../lean/FlashProveServe/NestedSplitEquivalence.lean) proves the split.

### Blocks

Request block:

| field | type | |
|-|-|-|
| magic | 8 bytes | `FL2HZR02` |
| batch_digest | 32 | |
| number | u32 | |
| row0 | u32 | 32 · (number mod spans) |
| shared | u32 | `H`; 0 for a turn that shares nothing |
| lid | 32 | |
| value, scalar_public | F, F | |
| temperature | u32 | |
| seed | 32 | the turn's own |
| P, R | u32, u32 | |
| spans | u32 count; for each: kind u32, start u32, len u32, commit 32 | in the order of the tape |
| public_tokens | vec u32 | all tokens outside the spans, shared ones too |
| context | 32 | of the turn's own stage-1 receipt |

| kind | span | commit |
|-|-|-|
| 1 | the system prompt | the published `sys_commit` |
| 2 | an earlier thought in the prompt (keep) | the `stream_commit` of that turn |
| 3 | the turn's own thought | its own `stream_commit` |

Hidden text: `kind u32 (1 system, 3 thought) | salt[32] | vec u32 tokens`.
Secret block: `name[32] | salt[40] | mask[16] | blind[60] | vec u32 texts | path`. `texts` gives for each span the place of its text in the list of hidden texts.

The guest's input is `u32 texts` and each hidden text; then as in version 1: `u32 batches`, and for each its batch block, `u32 requests`, and for each the request block and the secret block.
A proof covers any turns, of any chats, and the guest opens the commitment of a text once, however many turns hold it. The magic keeps the digests of the two versions apart.

### What the guest checks

1. Each hidden text is well formed and not empty.
2. The blocks are well formed, and `batch_digest` is that of the batch block above.
3. There is a span. Each has a token, they lie in order, apart, and behind token 0. Their kinds do not fall, and 1 and 3 occur once at most. Kinds 1 and 2 end inside the prompt, and 3 lies inside the reply.
   `|public_tokens|` is `P + R` less the spans.
4. `row0` and `shared` are multiples of 32, `shared <= row0`, `shared < P`, `row0 - shared + P + R <= 32·|rh| + 1`, `number < count`, `temperature <= 320`.
5. Each span names a text of its kind (2 takes a thought) and length that opens its commitment.
6. Every token is `< vocabulary`, no system token is in `forbidden_sys`, and no token of any thought is in `forbidden_think`.
7. The seal of the turn's whole tape, with its seed, temperature, `name` and `lid`, leads to the root at `number`, with nothing left over; `blind` ends in 20 zero bytes.
8. `scalar_public + sum over hidden t of hidden(t) + mask = value`.

Not checked, and why that is enough:

- *That the shared tokens are what the earlier rows hold.* FlashProve 2's proof fixes the value, and that value is made of the tokens in those rows. Another token, or another `H`, changes the sum in 8, but for a
  negligible chance over FlashProve 2's coins.
- *That `shared` is the batch's.* The client writes it into the block, from its own run of FlashProve 2's verifier.
- *That the system prompt is the published one, and the same in every turn.* The client writes the published commitment into every turn's block, and a commitment opens to one text.
- *That turns belong to one chat.* The guest proves each turn by itself. A turn's prompt is the client's own record of the history.

### What the client does

Once for a batch: FlashProve 2's verifier, with both patches of the export, and the PLONK proof under **version 2's** program key. For each turn, from its own record:

1. Section 7's receipt, prompt, counts and commitments, as for any request.
2. `row0 = 32·(number mod spans)` and `shared = 32·depths[number - first]`. The export's `depths` say how many spans each number shares. Whether they are there is a matter of the
   key: one that nests always exports the list, with zeros in a batch that shares nothing, and one that does not nest exports `null` and takes version 1. Version 1 also holds under a key that nests for a request that shares no rows,
   since its place is then that of a flat one; a provider whose profile names version 1's program key alone sends such requests only. No depth, row or program key is taken from the provider.
3. `scalar_public`. By section 2's formula it is that of the whole history as one flat request with `row0 = 0` under the row weights `rh[..h] ++ rh[o/32..]`,
   less `k3·r[t]·x_(t+1)` for each `t < H` whose next token is public.
4. The request block, its digest, and that digest at its index. The bounds from outside in section 5 hold for the own thought.

`fl2hz` does 2 to 4. Given the record, it picks the program key by the magic of the block that it has built from it; a caller that gives the 32 public bytes alone names the key.
A proof of version 1 is none of a turn in version 2, nor the reverse.

A chat is `REJECTED` if one of its turns is, `VERIFIED` if all are, and else `FAULT_OR_UNSETTLED`, also if a turn is missing. Of a turn that was not checked nothing is said.

### What the gateway does

A request names its place with `"fp": {"chat", "turn"}`. This decides how requests are laid and not what is proved. In a line of FlashProve 2's requests two keys ask for the layout:

- `chat`: an id, the same for all turns of a chat. A request of no chat gets one of its own.
- `common`: how many leading tokens the next turn may share. It is `P` less the tokens that the template writes only to open a reply, such as `<think>`.

The patched `nest()` lets the next turn share the longest common beginning of the two prompts, at most `common`, in whole spans of 32, and always leaves it a token of its own.
So a turn never shares a row of an earlier thought. If the prompts have no whole span in common, or the slot is full, the turn stands alone with `h = 0`.
It also stands behind the last spans of a short earlier turn: that one's end and the safeguard's question keep their own rows, so `h` is at most its spans less `1 + ceil(extra/32)`, where `extra` is the number of tokens of that question.

`common` matters to the provider. A client writes the next prompt, and `h` tells it how far that prompt agrees with the rows before it. Without the bound, a client that puts a guess at
the hidden thought into its next prompt would learn from `h` whether the first 32, 64, ... tokens are right. The gateway reads `depths` too and fails a batch in which a turn shares
more than the turn before it allowed (`fl2_shares_too_much`), before anything of it is released. This catches builds that omit the sharing limit. The limit must still be enforced because clients can observe that a round failed.

FlashProve 2 shows everyone in a batch the length of each request, in spans, and which of them share. **A batch that nests a chat therefore holds requests of one client only.**

`bundle.json` has `v: 2` if the request's block is of version 2. The profile pins both programs: `hidden_zk.program_key` and `hidden_zk.nested_program_key`.

### Cost

[Measured chat layouts](../benchmarks/blackwell_history.json) share FlashProve 2 rows. The guest still hashes and weighs each turn's tape. All turns in a chat share one outer proof.
