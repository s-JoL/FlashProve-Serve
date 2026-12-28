# From a signed API delivery to a verified score

Before delivery the customer pins the model profile and verification material. The gateway signs the streamed reply. The customer retains that record, chooses whether to audit it, then checks the provider’s proof locally. These steps are shared across supported models. [Adapting a profile](EVIDENCE.md#model-adaptation) can change how tokens and numerical operations are represented.

[Follow a single request](#3-one-request) or start below with the scoring equation. This example includes private tokens and a billing check. The [wire specification](../hidden-zk/PROTOCOL.md) defines the byte format for the private proof. The reference implementation is FlashProve 2 v0.20.0 (commit `c0b90132`).

## 1. The problem in one equation

FlashProve 2 turns a batch of requests into one proof. Each request is a *tape*: the prompt's tokens and the reply's tokens in one row. The provider first hashes each tape into a
*seal* and commits to all seals of the batch by the root of a Merkle tree. The proof gives one field element for each request, its *value*. The client accepts its own request if
the seal of its tape lies under that root and its value equals

    mask + k0·G + k1·K + Σ_t r[t]·( k2·x[t] + k3·x[t+1] + k4·judged[t] + k5·end[t] + k6·S[t] )

`x` is the tape, `G` bounds the sum of clipped gaps after seeded noise and tie breaking, `K` bounds how many gaps exceed the clip, `E = 1` certifies a last gap below half a nat (the client checks stop tokens separately), and the `k` and `r` are random coins that a hash gives after the provider has committed to the tape. `S[t]` runs
over the whole vocabulary and ties each reply token to FlashProve 2's sampling noise. (A key with a safeguard adds one more public term.)

For the seal and for that sum, FlashProve 2's client needs every `x[t]`. A commercial API keeps two spans of the tape to itself: its system prompt and the model's
reasoning. So its customers can't run the check, and the bill for those spans rests on trust.

## 2. The split

No term of the equation contains two tokens. A hidden token `v = x[t]` touches it in three places: as itself in row `t`, as "the next token" in row `t-1`,
and, if it is part of the reply, inside `S[t-1]`. Collected:

    hidden(t) = k2·r[t]·v  +  k3·r[t-1]·v  +  k6·r[t-1]·( Σ_{u<v} w[u]  −  Ω·N(t-1, v) )        Ω = Σ_u w[u]

(The last bracket is absent for a token of the prompt.) All that is left of `S[t-1]` is `Σ_u w[u]·N(t-1, u)`, which depends on the seed and the position
and not on the token. That is the expensive part, one hash for every 16 words of the vocabulary, and the customer can compute it for a row whose token it will
never see. So the sum falls in two:

    value = scalar_public  +  mask + Σ_{hidden t} hidden(t)
            the customer      the provider, in zero knowledge

A toy case with small numbers, as a program that runs:

```python
p = 97                                             # FlashProve 2's field has p = 2^128 - 9*2^32 + 1
V, k2, k3, k4, k5, k6 = 4, 5, 7, 11, 13, 17        # vocabulary and coins
r = [2, 3, 5, 8, 13, 21]                           # row weights
w = [4, 9, 6, 1]                                   # vocabulary weights
N = lambda t, v: (3 * t + 5 * v + t * v) % 10      # stands for the noise

#    start | system prompt | question | two thoughts | </think>
x = [0,      3,              1,         2, 2,          3]
P, E, hidden = 3, 1, {1, 3, 4}
n, mask, G, k0, K, k1 = len(x), 60, 2, 19, 0, 23
judged = lambda t: P - 1 <= t <= n - 2
end = lambda t: E * (t == n - 2)
nxt = lambda t: x[t + 1] if t + 1 < n else 0
scan = lambda t: sum(w[u] * N(t, u) for u in range(V))       # the part of S[t] without a token
own = lambda t, v: sum(w[:v]) - sum(w) * N(t, v)             # the part of S[t] that the next token adds

# FlashProve 2's client, which holds every token
value = mask + k0 * G + k1 * K + sum(
    r[t] * (k2 * x[t] + k3 * nxt(t) + judged(t) * (k4 + k5 * end(t) + k6 * (scan(t) + own(t, nxt(t))))) for t in range(n))

# my client: the score, the scan of every judged row, and the terms of the tokens that it holds
term = lambda t, v: k2 * r[t] * v + (k3 * r[t - 1] * v if t else 0) + (k6 * r[t - 1] * own(t - 1, v) if t >= P else 0)
scalar_public = k0 * G + k1 * K + sum(r[t] * (k4 + k5 * end(t) + k6 * scan(t)) for t in range(n) if judged(t))
scalar_public += sum(term(t, v) for t, v in enumerate(x) if t not in hidden)

# my guest: the terms of the hidden tokens
secret = sum(term(t, x[t]) for t in hidden)
assert (value - scalar_public - mask - secret) % p == 0
print(value % p, scalar_public % p, secret % p)              # 88 91 34
```

`mask` is a random field element that FlashProve 2 already puts into every sealed request, to hide it from the other customers of the batch. It serves here
unchanged: what the customer can compute, `value − scalar_public`, is uniformly random whatever the hidden tokens say.

## 3. One request

```mermaid
sequenceDiagram
    participant C as Customer
    participant G as Gateway
    participant V as vLLM
    participant P as FlashProve 2 prover and HiddenZK
    C->>G: ask for a fresh seed commitment (a "hand")
    G-->>C: commitment to the server's half of the seed
    C->>G: request and nonce
    G->>V: token numbers: start, hidden system prompt, question
    V-->>G: tokens
    G-->>C: visible tokens as SSE, with byte lengths
    G-->>C: signed receipt: lengths, commitments, seed, six counts
    Note over C: rebuilds the visible tokens, checks the receipt
    Note over C: later, draws 1% to 5% of its tokens
    C->>G: challenge
    G->>P: the drawn requests, batched with others
    P-->>G: FlashProve 2 batch proof, one PLONK proof
    G-->>C: bundle
    Note over C: runs both verifiers, computes scalar_public, checks the invoice
```

**Seed.** The reply depends on the seed. If the provider chose it alone it could redraw until it liked the reply, and if the customer chose it the customer could
steer the sampler. The server commits to its half first, so neither picks.

**Visible tokens.** The bill counts tokens and the stream carries text. Tokenizing the text again can give another count, so each chunk carries the byte length
of each token, or the number of a control token that has no text. The customer cuts the bytes at these lengths and looks the pieces up in its own copy of the
vocabulary.

**Receipt.** By signing, the provider fixes the lengths of both hidden spans, a salted commitment to each, the visible tokens, the seed and the counts, before it
knows whether anybody will ask for a proof. The receipt is ready when the reply ends. No proof has been made at that point, and for most requests none will be.

**Draw.** The customer draws after the fact, each request with a probability proportional to its tokens. Splitting false counts over many requests
doesn't make them harder to hit.

## 4. What the proof says, and what the customer adds

The PLONK proof covers a program, the *guest*, that runs these checks on every hidden request of a round and stops at the first failure:

1. The spans lie where the public part of the statement says, with those lengths.
2. No hidden token is on the list forbidden for its span: `</think>` and the stop tokens in reasoning, and all role, turn and stop tokens in a system prompt.
3. The hidden tokens open the two commitments of the receipt.
4. FlashProve 2's own seal of the whole tape, hidden tokens and mask included, lies under the batch root at this request's number.
5. The equation of section 2 holds.

The customer builds the public part itself, from its own record and from what FlashProve 2's verifier writes out after a YES. From the provider's bundle it takes only the request's
number, its score and the safeguard's hash, and the proof fails if one of them is false. It then
checks what the guest can't know: that the public token right behind the hidden reasoning really ends it, that a reply cut for its length is as long as the
customer's own limit, that the system prompt's commitment was published beforehand, and that the score is one that the key lists.

Neither half is enough. Take a reply with 48 hidden tokens and none visible, and a provider that bills 47 and 1 and shows the last thought as the visible word. That
statement is true of the tape, so an honest prover would prove it. The customer refuses it, since the public token behind the span is no end of reasoning.

One proof covers any number of requests, because its last step costs the same for one as for a hundred. It commits to a list of digests. Each customer finds its own
digest there, and the others are hashes over seeds and receipts that it doesn't know.

## 5. The bill

| field | for the request above | who can check it |
|-|-|-|
| `prompt_public` | 11 | the customer, from its own request and the public chat template |
| `hidden_system` | 13 | the proof |
| `hidden_reasoning` | 48 | the proof |
| `visible` | 0 | the customer, from the stream |
| `cached` | 16 | nobody. It is a signed claim. It changes no count, but a provider that states too little of it withholds a discount |
| `total` | 72 | the sum of the first four |

This is the request of the [browser demo](../demo/README.md), answered by a toy model that recites one scripted text. `fl2serve bill` compares an invoice with the receipts row by row and says for each row whether a receipt
or a proof stands behind it.

Each check ends in one of three verdicts, and the client keeps them apart. `VERIFIED`: everything ran and passed. `REJECTED`: a check ran on complete, authentic
material and failed. `FAULT_OR_UNSETTLED`: something is missing, late, cut or unknown. A proof that got lost is no evidence of fraud, and it is no pass.

## 6. What VERIFIED does not say

- **Which model it was.** FlashProve 2's proof names weights by a commitment. Somebody has to vouch that they are the weights of the named model.
- **That the model wrote these tokens.** VERIFIED is about counts. The audit prints FlashProve 2's score beside it, and FlashProve 2 lists a grade that every reply meets, so a provider
  could seal junk as reasoning and take that grade. The client marks such a score as saying nothing. Evidence about the model comes from good scores over a group of
  at least 30 replies under the group rule. A server using 8-bit weights or altering only a few replies can still pass.
- **That the visible reply is as good as the score.** FlashProve 2 gives one score to the whole reply, hidden reasoning included. Long honest reasoning can cover for a short
  false answer. A hidden system prompt takes no share of the score, because prompt tokens aren't scored.
- **That the reasoning was needed.** A provider can let the right model think longer than it has to.
- **`cached`.**

## 7. What the proof rests on

*Soundness.* FlashProve 2's theorem bounds a false score by about q/2^128 + 2^-119 a request after q hash queries, and its authors note that the prover's own proof of work
leaves at most 97.6 bits behind a batch. The theorem is about FlashProve 2's verifier in Lean, which a second theorem ties to the Rust verifier that FlashProve 2's clients run. My client runs FlashProve 2's
other one, the direct verifier, with an option that writes out the public values. FlashProve 2 tests that one and has no theorem about it. Requests with hidden spans rest on SP1 as
well: on its inner proofs, which use a curve of their own in the memory argument, and on its last step, PLONK over the curve BN254. [Published estimates](https://doi.org/10.1007/s00145-018-9280-5) put that
curve near 100 bits. On 6 December 2026 the [Ethereum Foundation](https://blog.ethereum.org/2026/12/06/bn254-security-warning) went further and advised to treat it as insecure, without showing an attack. Whoever breaks it could
forge the hidden half. FlashProve 2's own proof has no curve in it.

*Privacy.* The customer sees the lengths of the hidden spans, the score, which covers the hidden reasoning too, salted commitments, a uniformly masked difference, and a PLONK proof made with gnark's option for
statistical zero knowledge, which I enabled in the SP1 v6.10.0 wrapper. Repeated system commitments can link requests. FlashProve 2's seal opening would let the customer test
guesses, so for a request with hidden spans the provider keeps it.

*What leaks anyway.* The customer knows the seed. If the weights are public and there is no hidden system prompt, anybody can run the model again and read the same
reasoning. The pause before the first visible token shows about how long the model thought. A model can be talked into repeating its system prompt.

*Machine-checked.* The algebra of section 2, the uniqueness of the counts, the byte framing and the sum of the bill are theorems in [lean/](../lean/FlashProveServe).
That the Rust and Python code compute what the theorems speak of is tested on FlashProve 2 batches of toy models, and not proved.

## 8. Where each part lives

| step | code |
|-|-|
| statement and its split | `hidden-zk/core/src/check.rs`, `client.rs` |
| guest, prover, verifier | `hidden-zk/guest`, `prover`, `verifier` (native and WebAssembly) |
| stream, receipt, audit pool | `gateway/fl2serve` |
| FlashProve 2's noise in vLLM | `gateway/vllm_noise` |
| record, draw, verdicts, invoice | `client/fl2serve_client` |
| public values after FlashProve 2's YES | `patches/flashprove2/0002-export-client-equation-inputs.patch` |
| the same check in a browser | `demo/` |

Two kinds of FlashProve 2 keys are outside version 1, and the export refuses them: keys whose requests share parts of a chat (`depths`), and the long keys in bf16, whose requests
are cut into pieces with coins of their own.
