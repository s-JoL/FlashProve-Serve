# Run a CPU audit with a toy model

This small example isolates private verification. For the complete delivery workflow, [replay the signed API records](../../demo/README.md).

This example uses the unmodified FlashProve 2 prover and a verifier with [patch 0002](../../patches/flashprove2/README.md). The model uses the DeepSeek-R1 vocabulary and produces a scripted reply. Its key provides only about 12 bits of soundness in the upstream audit. The verifier marks successful checks `TOY UNCERTIFIED`.

Use x86-64 Linux with AVX2 and 18 GB of free memory. Follow the upstream CPU build instructions for version 0.20.0 (g++ 13, Make, PyTorch and the pinned Rust toolchain).

From the repository root, set the three paths below. Use separate source directories for the clean prover and patched verifier. The tokenizer must match the toy configuration. Choose a new output directory for the key.

```sh
UPSTREAM="/path/to/clean/FlashProve"
PATCHED="/path/to/patched/FlashProve"
TOKENIZER="/path/to/tokenizer.json"

cd hidden-zk/e2e
make -C "$UPSTREAM/cpu" -j
(cd "$PATCHED" && ./build.sh verifier)
export FL2SERVE_FL2="$UPSTREAM"
export FL2SERVE_KEY="$PWD/KEY"
export FL2SERVE_VERIFIER="$PATCHED/verifier/target/release/verifier"
python toy.py plan "$UPSTREAM" "$FL2SERVE_KEY" deepseek_toy.json "$TOKENIZER"
```

Reuse the key for subsequent batches. With a [request file](prove_batch.py) and a new output directory, run the same command the gateway worker uses.

```sh
python prove_batch.py REQUESTS.jsonl OUT
```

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
