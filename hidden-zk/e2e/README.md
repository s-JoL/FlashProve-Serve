# One real FlashProve 2 batch, end to end

FlashProve 2 v0.20.0 proves a batch on the CPU with none of its files changed. Its verifier has `patches/flashprove2/0002`, which writes the public values
of the client's equation after a YES. The model is a toy that speaks DeepSeek-R1's vocabulary and says one scripted answer by its own argmax.

**A toy proves nothing to a client.** FlashProve 2's own audit of this key leaves it about 12 bits of soundness, and the verifier marks each YES `TOY UNCERTIFIED`.

Needs x86-64 Linux with AVX2, FlashProve 2's route 3 (g++ 13, make, torch, its pinned Rust) and 18 GB of free memory:

    make -C FlashProve 2/cpu -j                                             # an unmodified checkout
    (cd PATCHED && ./build.sh verifier)                            # another one, with 0002
    python toy.py plan FlashProve 2 KEY deepseek_toy.json TOKENIZER.json    # once, about 5 minutes; every batch reuses KEY
    export FL2SERVE_FL2=FlashProve 2 FL2SERVE_KEY=KEY FL2SERVE_VERIFIER=PATCHED/verifier/target/release/verifier
    python prove_batch.py REQUESTS.jsonl OUT                       # about 2 minutes a batch; what a gateway's audit worker calls

`python prove_batch.py --help` lists the fields of a request and the files of OUT, and which of those are private. A key has one size: here at
most 4 requests a batch, each of at most 125 tokens. Any tokens can be proved, but only the toy's own words score near 0.

`closure.py` plays four clients around that: a plain request, a hidden system prompt, 48 hidden thinking tokens with no visible one, and both.

    python closure.py ask MODEL KEY WORK
    python prove_batch.py WORK/requests.jsonl WORK/proved
    python closure.py pack MODEL KEY WORK OUT                      # with WORK/proved/hidden.plonk, if ../prover has made it from hidden.hzin
    python closure.py check VERIFIER OUT [HOST FILE]               # anywhere the verifier runs: each client's checks, and 16 changes to the guest's input

FILE gets the result as JSON; `closure_receipt.json` is one, with the prover's times.

`reference.py` is a second implementation of the hidden statement, from PROTOCOL.md and FlashProve 2's `spec/ENDS.md`, in plain Python.
`python reference.py X.hzin` checks a guest's input and prints the digest that the guest must commit.

## Through the services

`audit_round.py` runs the same through the gateway: 40 requests by the client's SDK with the seed handshake, `fl2serve choose` for 5% of their tokens,
the challenge, both provers behind the gateway's pool, `fl2serve audit` and `fl2serve bill`. `toy_vllm.py` stands in for vLLM and serves the toy's own words.

    python audit_round.py serve WORK SETUP.json &                  # toy_vllm.py, and the gateway with its pool; SETUP is described in the file
    python audit_round.py ask WORK SETUP.json                      # then audit, then bill
    python audit_round.py flagship WORK AUDIT                      # {profile, record, bundle} of the 48/0 request, for demo/build.py
    python attack_matrix.py run MATRIX.json benchmarks/adversarial_matrix.json
    python record_closure.py CLOSURE.json benchmarks/e2e_closure.json

`prove_over_ssh.sh` is the gateway's `prove` when FlashProve 2's prover is on another machine. `attack_matrix.py` needs a round of its own (its `requests` are
in the file) with the provider's private files kept, since the provider lies in it with all that it knows and signs its lies.
