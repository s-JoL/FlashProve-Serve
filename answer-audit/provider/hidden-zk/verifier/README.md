# fl2hz

The client's side of FL2-HiddenZK ([PROTOCOL.md](../PROTOCOL.md)): it rebuilds the public blocks of a request from the
client's own record, and checks the PLONK proof with SP1's verifier under the pinned program key: that of [PINS.json](../PINS.json) for version 1, and
that of [nested/PINS.json](../nested/PINS.json) for a turn of a nested chat, version 2.

    ./build.sh          # target/release/fl2hz and fl2hz.wasm; needs Rust with the wasm32-unknown-unknown target

The tool is compiled for the processor it is built on, because the scan of the vocabulary needs its vector instructions.

    fl2hz block  --record R.json --export E.json
    fl2hz scalar --record R.json --export E.json
    fl2hz digest --digests LIST.json --digest HEX --index I
    fl2hz verify PROOF --record R.json --export E.json --digests LIST.json --index I
    fl2hz verify PROOF --public-values HEX
    fl2hz bench  PROOF --public-values HEX --runs 100

With a record, `verify` takes the key of the version whose block it has built from that record. `--public-values` tells no version and means version 1: **for version 2, add
`--program-key` with the key of `nested/PINS.json`.** `verify` and `bench` take `--program-key 0x...` for any other program too. One line of JSON goes to stdout.

| verdict | exit code | meaning |
|---|---|---|
| ACCEPT | 0 | every check held |
| REJECT | 1 | a check failed |
| FAULT | 2 | an input is missing or malformed, so nothing was checked; never read it as ACCEPT |

- `R.json` is what the client recorded: [example.record.json](example.record.json). `score` is FL2's `[G, K, E]` (its
  spec/ENDS.md, section 3). Without a hidden system prompt or hidden reasoning, that part's start, length and commitment
  are zero.
- A record of version 2 has the list `spans` in place of `sys_start`, `sys_len`, `sys_commit`, `think_start`, `think_len` and `stream_commit`. Each span is
  `{"kind": 1, "start": 1, "len": 38, "commit": HEX}`, where kind 1 is the system prompt, 2 an earlier thought and 3 the turn's own. Prompt and public tokens are
  those of the whole history. How many tokens the turn shares is read from the export. A record may have it as `shared`, and if the two differ the answer is REJECT.
  [case.json](../tests/data/nested_toy/case.json) has 14 such `records`.
- `E.json` is what FL2's verifier writes after its YES with `patches/flashprove2/0002`, and for nested chats with `patches/flashprove2-v2/nested/0001-export-depths.patch` too.
  A record of version 1 for a turn that shares tokens is a FAULT.
- `LIST.json` is the list of the request digests that one proof covers, or an object with that list as `digests`.

In JavaScript, `load()` from [fl2hz.mjs](fl2hz.mjs) returns one function from an object to an object with a `verdict`:

| op | fields | answer |
|---|---|---|
| `block` | `record`, `export` | `batch_block`, `request_block`, `batch_digest`, `digest`, `scalar_public`, `value` |
| `scalar` | `record`, `export` | `scalar_public`, `value` |
| `digest` | `digest`, `digests`, `index` | `public_values` |
| `verify` | `proof`, and `public_values` or `record`, `export`, `digests`, `index`; `program_key` as above | `public_values`, `digest`, `program_key` |
| `commit` | `kind`: `system` or `think` with `salt`, `tokens`; `visible` with `tokens`; `context` with `bytes` | `commit` |
| `pins` | | `pins`, `nested_pins`, `plonk_vk_sha256` |

Bytes are hex, and field elements are 16 bytes in little-endian order.

Tests: `cargo test --release --locked` here and in `../tests`, then `./build.sh` and `node --test ../tests/wasm.mjs`.
