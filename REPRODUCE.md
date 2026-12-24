# Reproduce the checks

Run these commands at the top of the extracted release. Use a clean copy for checksum verification. On macOS, use `shasum -a 256 -c SHA256SUMS`. On Linux use `sha256sum -c SHA256SUMS`. The checksums detect changes relative to the bundle you received. Obtain trusted software and profile digests independently for real audits.

## Verify the signed alternatives

With Node.js 24 or later, no package install or GPU is required.

```sh
node demo/replay.mjs --case long --pin d7fd433cc0e701e5774c02a200e505685c2d503ab716b178f2b5bf78239ee179
```

The original 7,791-token record should verify with score [2516, 0, 1]. Read the signature and failed step for each alternative. The provider signed each one separately. The added reasoning token fails the score check. The other controls move one token to the visible span or change the private system commitment. See [the case notes](demo/README.md) for the full breakdown.

```sh
node demo/replay.mjs --chat dialog --pin 09a12d0cc5654ba18e13d5d8c6c290ebe8c5c5946ece7c3e3f40087ba4c0e77b
node demo/replay.mjs --all
```

The document conversation has four verified turns. Changing history in its final request must fail. The full replay also checks a historical conversation with only a retrospective match, the five selected calls and a budget-limited response. Exit zero means that all expected outcomes, including the failures, matched. The two newer two-host records have separate commands below.

## Check both two-host responses

```sh
pin=05eabf8a3ac5cc435cb0abf957680792bfecdb376d78d900b3c48d1b05184643
node demo/split/offline.mjs demo/split/sdk.json "$pin"
node demo/split/offline.mjs demo/split/browser.json "$pin"
node demo/split/controls.mjs demo/split/browser.json
```

Expect VERIFIED twice. Check the SDK score [0, 0, 1] and browser score [1612, 0, 1]. The controls test a signature alone, a changed question, a changed answer, modified usage fields and missing proof data. They operate in memory. To examine both original records visually, run `node demo/serve.mjs` and open [the two-host replay](http://127.0.0.1:18745/split.html). Wait for the button to become active before disconnecting.

## Build a second verification path

The following path uses Python 3.12, Git, a Rust toolchain, a native linker and network access to fetch dependencies. It builds CLI verifiers separately from the WebAssembly files in the replay. The build helper checks out upstream revision `c0b901329435f3060a9b98720529ef1d5575ae69` in a disposable clone and applies the client patches there.

```sh
work=$(mktemp -d)
git clone https://github.com/anthropics/FlashProve.git "$work/upstream"
bash provider/patches/flashprove2-v2/check.sh "$work/upstream"
bash provider/build-verifiers.sh "$work/upstream" "$work/native"
python3.12 -m venv "$work/env"
. "$work/env/bin/activate"
python -m pip install provider/dist/*.whl
python demo/unpack.py long "$work/long"
fl2serve verify --profile "$work/long/profile" \
  --profile-sha256 d7fd433cc0e701e5774c02a200e505685c2d503ab716b178f2b5bf78239ee179 \
  --fl2-verifier "$work/native/verifier" --fl2hz "$work/native/fl2hz" \
  "$work/long/record" "$work/long/bundle"
```

Check for the same verdict, score and 447 private reasoning tokens. The original response is approximate. See [the client guide](provider/README.md) for another record, Python package rebuild and adapter tests. The tests use an upstream fixture and require tokenizer assets. The [Lean audit](provider/lean/audit.py) runs with `python3 -B provider/lean/audit.py` and the toolchain specified in [lean-toolchain](provider/lean/lean-toolchain). It checks the formal statements in this tree. It does not verify the complete serving implementation.

## Build the technical report

Run `tectonic paper/main.tex` from the repository root. The [source](paper/main.tex) uses TeX Gyre Heros and Termes. The [PDF](paper/main.pdf) contains links to the statements, code and evidence.

## Generate new evidence

The archive has no model weights, secret keys or private token traces. To generate fresh proofs, follow [provider setup](provider/DEPLOY.md) and [customer integration](provider/INTEGRATION.md). Start with a new test profile and a private replica. Keep failed selections in the denominator. Distinguish an exact score, an approximate score, a signed response awaiting evidence, and a rejected claim. See [measurements](MEASUREMENTS.md) for the workloads and [security assumptions](SECURITY.md) for their limits.
