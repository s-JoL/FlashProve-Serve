# Sign vLLM replies and answer audits

The gateway separates API delivery from later audit jobs. It uses a [model-specific configuration](fl2serve/model.py) so customers can keep the same audit workflow across deployments. Test each checkpoint, tokenizer and verification key together before serving it. [Model adaptation](../docs/EVIDENCE.md#model-adaptation)

The gateway signs a streamed reply so a customer can choose it for audit later. A provider also needs a model profile, retained records and a separate proof worker to settle that audit. Start with the [customer workflow](../client/README.md) or inspect the [recorded example](../demo/README.md).

The `fl2serve-gateway` service exposes an OpenAI-compatible API in front of vLLM. It converts the prompt into token IDs and streams the public reply. The signed receipt binds that reply to commitments to the private system prompt and reasoning. The [customer client](../client/README.md) can challenge a saved receipt later.

## Gateway commands

Run these commands from the repository root. The configuration below describes the external model, keys and prover required for live audits. Key rotation is a separate administrative operation.

    pip install -e gateway -e client             # client/ builds the public half of each witness for the audit pool
    fl2serve-gateway serve gateway.toml          # workers and the audit pool under one parent; or: cd gateway && python -m fl2serve serve ...
    fl2serve-gateway profile gateway.toml        # the public profile, for clients to pin by SHA-256

To rotate the signing key, run `fl2serve-gateway rotate-key gateway.toml`. Workers pick up the new Ed25519 key within seconds. Existing receipts retain their original key. See the [wire protocol](../hidden-zk/PROTOCOL.md) for the signed fields.

vLLM needs `--generation-config vllm --enable-prompt-tokens-details`, and for temperatures above 0 the sampler of `vllm_noise/`
(`--logits-processors fl2_noise.processor:FL2Sampler`). The external vLLM launch scripts and prepared model directory are operator inputs.

## Choose a proving setup

- For the self-contained gateway integration test, install the [test dependencies](../docs/EVIDENCE.md#reproduce-the-checks) and run `(cd gateway && python -m pytest tests/test_run.py)`. It uses stand-ins and checks that the profile command, HTTP response and receipt agree on the same bytes.
- For FlashProve 2’s CPU **toy** key, follow the [toy batch guide](../hidden-zk/e2e/README.md). Its `prove_batch.py` expects `toy.json`. It cannot prove an 8B deployment.
- For a real profile, supply a compatible proving site, model files, signing state, key material and a validated guest. The following TOML is an **interface template**. Replace the example paths, commands, model limits and pins. The site-specific FlashProve 2 executable shown below is external. The interface accepts request and output paths as shown in the [audit worker](fl2serve/audit.py).

## Configuration

The gateway avoids reusing idle engine connections by default. A fresh connection costs a handshake and can increase socket pressure. Measure both before rollout. To pool connections, set `upstream.idle_reuse_s` to a positive number below the shortest idle timeout along the path. This cannot eliminate a race with an engine disconnect. The gateway refuses inference redirects and does not replay POSTs. The SSE heartbeat `server.keepalive_s` is independent.

Unknown keys are errors. Paths are relative to the file. `fl2serve/config.py` has every key with its default.

```toml
[server]
port = 8100
workers = 2
state = "state"                      # signing keys, private.db, rounds, bundles; all 0600, never on a shared disk
keepalive_s = 10

[upstream]
url = "http://127.0.0.1:8000"
idle_reuse_s = 0                    # opens a new upstream connection per request
model = "ds-r1-8b"                   # vLLM's --served-model-name
swap = []                            # two tokens that the FlashProve 2 key numbers the other way round (external site preparation); [model] folder must number them that way, and vLLM has FL2_SWAP

[model]
id = "deepseek-r1-distill-llama-8b@1"   # the profile's; receipts name it
name = "ds-r1-8b"                    # what clients ask for
folder = "../models/DeepSeek-R1-Distill-Llama-8B"
max_context = 8192                   # no more than the FlashProve 2 key and vLLM take

[hidden_system]                      # leave it out if there is none
active = "v1"
versions = { v1 = "system_v1.txt" }  # the file's exact text; old versions stay listed, so that their receipts can be checked

[access]
clients = { acme = "<sha256 of the bearer token, hex>" }   # empty lets everybody in
passthrough = false                  # true lets X-FP-Mode: passthrough reach vLLM unchanged, not beside a hidden system prompt

[audit]                              # without prove a challenge gets a 503; without hide only requests that hide nothing can be proved
rate = 0.05                          # of each client's tokens in window_s, 0.01 to 0.05
burst_tokens = 0                     # extra allowance, e.g. 8192 for a first audit up to 8192 tokens
# dispatch = "round_robin"           # optional with named accounts
batch_requests = 8                   # no more than the key's slots
round_batches = 4                    # FlashProve 2 batches that share one HiddenZK proof
prove = ["/opt/site/prove", "{requests}", "{out}"]  # operator adapter for this site and key
hide = ["python", "-m", "fl2serve.node", "--ssh", "gpu-node", "--base", "/opt/hidden-zk/prover", "--elf", "hidden-guest", "--key", "{program_key}", "{input}", "{proof}"]
hide_nested = []                     # the same with version 2's guest, for a key that nests chats (below)
slot_tokens = 0                      # of one slot of such a key; 0 stands for max_context. A batch takes batch_requests times that
check = ["fl2hz", "verify", "{proof}", "--public-values", "{public_values}", "--program-key", "{program_key}"]

[profile]
temperatures = [0, 179, 256]         # in 256ths, the ones whose thresholds the FlashProve 2 key lists

[profile.fl2]                        # passed on as it is: key, key_digest, commitments, toy (PROTOCOL.md, section 8)

[profile.hidden_zk]
program_key = "0x..."                # hidden-zk/PINS.json
# nested_program_key = "0x..."       # supply a validated nested guest key separately for chat batches
```

The remote `--base` directory must contain `run_node.py` and the configured guest ELF (or use an absolute ELF path). The CLI writes canonical profile bytes without a trailing newline. Hash the saved file and compare it with the profile obtained over HTTP.

Commands in `[audit]` run in the folder where the service was started, so give absolute paths there.

## Endpoints

| | |
|---|---|
| `GET /v1/fp/profile[/SHA256]` | canonical JSON; receipts carry the SHA-256 of these bytes |
| `GET /v1/fp/hands?n=8` | `{"hands": [{hand_id, server_seed_commit, expires}]}`; each hand works once |
| `POST /v1/hands` | one such object, which is what `client/` asks for |
| `POST /v1/chat/completions` | with `X-FP-Hand` and `X-FP-Nonce` (32 random bytes, hex), or both in the body as `"fp": {"hand_id", "client_nonce"}`; a turn of a chat adds `"chat"` and `"turn"` there |
| `GET /v1/fp/receipts/REQ_ID` | the signed receipt, including for a request the client cancelled |
| `POST /v1/audits/challenge` | `{"items": [{"req_id"}], "client_token"?, "idempotency_key"?}`; 202, or 200 if repeated, 409, 422 for a part of a chat, 429 over budget |
| `GET /v1/audits/ID`, `.../bundle?req_id=` | state of each request; then a tar file with the same bytes at every call |
| `GET /health`, `GET /metrics` | the latter from the machine itself only |

A request without a hand takes the same path, but its seed is the provider's own choice and an audit says less about it. What FlashProve 2 does not
prove (`top_p`, penalties, `tools`, `n > 1`, ...) is refused with a 400 that names the parameter.

While a model reasons in secret the stream has only the comment `: keep-alive`, every `keepalive_s` from the start of the stream whatever the
model does. The time until the first visible token still shows about how long the reasoning took, and the receipt says how many tokens it had.

## Chats

Each turn of a chat repeats the prompts before it. With a FlashProve 2 key that supports nested requests (`spec/ENDS.md`, section 7) such rows are proved once,
and PROTOCOL.md section 11 says what a client then checks. The gateway takes a key for one of these if the profile has `nested_program_key`. All
hidden requests of a round are then proved with version 2's program, by `hide_nested`, and their `bundle.json` says `"v": 2`.

- **What makes a chat.** The client says so in its request: `fp.chat`, a name of up to 64 letters, digits and `_.:-`, and `fp.turn`, counted from 0. A
  request without them is flat. The names of two clients never meet. A wrong name or order costs the provider rows, and changes no statement.
- **Whole or not at all.** A challenge that names a part of a chat gets a 422, `chat_incomplete`, with the `missing` requests. All queued turns go into
  one round and one FlashProve 2 batch, and fail together. If the chat goes on after an audit, the next challenge names all turns again; those that were proved
  keep their proofs and are not charged again. A chat longer than a slot becomes several trees. One that no batch can take fails and is not torn apart.
- **One client a batch.** The layout of a batch shows how its chats are built, so a batch with a chat of several turns has no other client's requests.
- **What is shared.** The chat templates of R1 and Qwen3 drop earlier reasoning between user turns, so a turn shares the earlier turn's *prompt*, in whole
  spans of 32 tokens, and not its reply. `prove` gets two more keys a line: `chat`, and `common`, the length of the prompt less the tokens that the
  template writes only to open a reply (2 for R1). FlashProve 2's `nest()` shares the smaller of `common` and what both prompts begin with. A turn whose prompt
  begins otherwise shares less, or is a root. The witness takes the shared rows from the verifier's export, as the client does. Ignoring `common` would let a client test guesses about private reasoning. If any turn shares too many rows, the gateway rejects the round with `fl2_shares_too_much`. Disable chat audits on that build until the limit is enforced.
- **The bill** is that of version 1: six fields a turn, and the chat's bill is their sum. Nesting changes what a proof costs the provider and not what the
  client pays.
- **Not built:** templates that keep earlier reasoning in the prompt, as Qwen3's does within a tool loop. Version 2's program can prove such spans, but
  receipts have no fields for them. Nor does a chat keep the hidden system prompt that it began with: if `active` changes in the middle, each turn
  still passes, and the client's verdict on the whole chat is `FAULT_OR_UNSETTLED`.

## Provers

`prove` gets one FlashProve 2 batch as lines of `{prompt, reply, seed, temperature, stops}` and leaves in the new folder `{out}`: `proof`, `keep/`, `layout`
if there is one, `receipts` (FlashProve 2's private lines) and `export.json` (of patch 0002). `hide` turns the `.hzin` file `{input}` into the proof file
`{proof}`, one for all hidden requests of a round. `check` must exit with 0 or the proof is not released. All three may print whatever they like;
it stays in `state/rounds/*/private`, which is erased when the round succeeds and otherwise after the retention time.

FlashProve 2's receipt line opens the seal over a request's text. For a request that hides anything it never leaves that folder: files are copied
to the public side by name, and each is searched for the seal's secrets and the hidden tokens first.

## Modules

`run` processes · `server` HTTP and one request's life · `chat` what may be asked · `model` tokenizer, template, control tokens · `upstream` vLLM ·
`reply` spans and framing · `wire` hashes and encodings · `keys` receipts, hands, rotation · `store` private.db · `audit` rounds and bundles ·
`witness` the guest's input · `node` HiddenZK on a GPU node · `metrics`

## Tests

    cd gateway && python -m pytest tests         # DeepSeek's vocabulary from tmp/models or $FL2SERVE_MODEL, else that part is skipped
    python tests/microbench.py --tokens 400      # cost per token and per receipt, against a stand-in for vLLM
