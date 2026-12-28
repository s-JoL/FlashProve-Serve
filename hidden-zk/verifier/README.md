# Verify the private part of a reply

This verifier checks one component of a [customer audit](../../client/README.md). The client also checks the signed delivery and the batch proof against the selected model profile.

This build reads the single-request private record. For a multi-turn audit, check that your verifier understands the version 2 span list and that you have the matching program key. The [client instructions](../../client/README.md) describe the difference.

The `fl2hz` command is the customer’s verifier for [HiddenZK](../PROTOCOL.md). It reconstructs the public inputs from the customer’s record, then verifies the PLONK proof with SP1 and the program key in [PINS.json](../PINS.json).

Build from this directory with Rust and the `wasm32-unknown-unknown` target installed.

    ./build.sh          # target/release/fl2hz and fl2hz.wasm; needs Rust with the wasm32-unknown-unknown target

The tool is compiled for the processor it is built on, because the scan of the vocabulary needs its vector instructions.

    fl2hz block  --record R.json --export E.json
    fl2hz scalar --record R.json --export E.json
    fl2hz digest --digests LIST.json --digest HEX --index I
    fl2hz verify PROOF --record R.json --export E.json --digests LIST.json --index I
    fl2hz verify PROOF --public-values HEX
    fl2hz bench  PROOF --public-values HEX --runs 100

`verify` and `bench` take `--program-key 0x...` for a program other than the pinned one. One line of JSON goes to stdout.

| verdict | exit code | meaning |
|---|---|---|
| ACCEPT | 0 | every check held |
| REJECT | 1 | a check failed |
| FAULT | 2 | an input is missing or malformed, so nothing was checked; never read it as ACCEPT |

- `R.json` is what the client recorded: [example.record.json](example.record.json). `score` is FlashProve 2's `[G, K, E]` (its
  spec/ENDS.md, section 3). Without a hidden system prompt or hidden reasoning, that part's start, length and commitment
  are zero.
- `E.json` is what FlashProve 2's verifier writes after its YES with `patches/flashprove2/0002`.
- `LIST.json` is the list of the request digests that one proof covers, or an object with that list as `digests`.

In JavaScript, `load()` from [fl2hz.mjs](fl2hz.mjs) returns one function from an object to an object with a `verdict`:

| op | fields | answer |
|---|---|---|
| `block` | `record`, `export` | `batch_block`, `request_block`, `batch_digest`, `digest`, `scalar_public`, `value` |
| `scalar` | `record`, `export` | `scalar_public`, `value` |
| `digest` | `digest`, `digests`, `index` | `public_values` |
| `verify` | `proof`, and `public_values` or `record`, `export`, `digests`, `index`; `program_key` if not the pinned one | `public_values`, `digest`, `program_key` |
| `commit` | `kind`: `system` or `think` with `salt`, `tokens`; `visible` with `tokens`; `context` with `bytes` | `commit` |
| `pins` | | `pins`, `plonk_vk_sha256` |

Bytes are hex, and field elements are 16 bytes in little-endian order.

Tests: `cargo test --release --locked` here and in `../tests`, then `./build.sh` and `node --test ../tests/wasm.mjs`.
