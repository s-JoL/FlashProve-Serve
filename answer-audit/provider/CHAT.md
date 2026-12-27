# Multi-Turn Nested Audit Guide

The customer can bind sequential calls to one conversation and request a single audit after delivery. This is a separate, opt-in endpoint for a provider that has enabled a **nested profile**. It uses targeted group audits. Keep the 1–5% sampling adapter and its ledger on their own port.

## Requirements

The provider must serve a profile with a real FL2 key that supports shared rows, the nested HiddenZK guest key, a matching tokenizer and chat template, and a configured nested proving command. Follow [the gateway settings](gateway/README.md) for hide_nested, slot_tokens, batch capacity and challenge budget. The single-turn provider example does not set these up. Give the customer the public kit, model files, profile hash and authenticated gateway access before the first request. The sum of all turns may exceed the burst limit of a short-context service.

For a fresh customer database, set the same variables as in [the integration guide](INTEGRATION.md), including the two different credentials. Set CHAT_MODEL to the folder containing the tokenizer pinned by this nested profile. It can differ from a stock model download. Use a separate directory for every pin.

```sh
umask 077
mkdir -p private
fl2serve pin --url "$GATEWAY" --model "$CHAT_MODEL" --fl2-key "$KIT" --sha256 "$PIN" private/chat-profile
flashprove-serve dialogue --gateway "$GATEWAY" --profile private/chat-profile --pin "$PIN" \
  --state private/conversations --fl2 "$VERIFIER" --fl2hz "$FL2HZ" --port 8183
```

## Prepare the 8K replica

Start from the proof host environment in [INTEGRATION.md](INTEGRATION.md) with the numbered sampler already running on the inference replica. The 8K context tier (`to8K`, up to 8,162 tokens per request) needs its own committed site and verifier kit. Use a new directory for each profile. Adjust the paths below to the deployment. `H` must contain the `nested-guest` binary, `PINS.json`, and `prove_chat.sh`. The nested runner takes the GPU lock itself. The gateway serializes its host memory use with `ram.lock`. Inspect absolute paths, permissions, scratch storage and the ECC option before starting.

```bash
export LIVE="$BASE/chat-service" PORT=8125 ROOM=to8K TOKENS=8162
export H="$BASE/hiddenzk" SP1="$BASE/sp1" LOCK="$BASE/locks/gpu.lock"
export THREADS=32
P="$LIVE/private/online"
bash engine/live/live.sh online pin
"$BASE/vllm-uv/bin/flashprove-serve" configure --template "$P/gateway.toml" \
  --config "$P/provider.toml" --lock "$LOCK" --port "$PORT" \
  --nested "$PWD/engine/live/hide_nested.sh" --vllm http://127.0.0.1:8000
"$PY" -m fl2serve profile "$P/provider.toml" | head -c -1 | sha256sum
"$BASE/vllm-uv/bin/flashprove-serve" start --config "$P/provider.toml"
```

Distribute the **final** profile digest from the command above. The pin script runs before the second guest is configured. The gateway allows 32,768 tokens per burst, 8,162 tokens per request including history and private spans, and a 21,600-second proof timeout. A request can meet the context limit and still exceed the remaining challenge budget. Use separate state, pin and port for single-call 8K audits. For that profile omit the --nested argument and use the ordinary client.

This installation path uses a tested template and local configuration tests. The GPU experiment used the research operator script and the native client. The full wheel deployment still needs an independent live test on the operator's own infrastructure.

## Send, inspect, challenge

In a second terminal with `FL2SERVE_LOCAL_TOKEN` and the same Python environment, start a fresh conversation.

```sh
python example_chat.py "A parcel left on Monday." "What day follows that?" "And the next day?"
```

Copy the conversation name printed on the first line into CHAT. The first command below reads the list of signed request IDs. The second seals the conversation and spends proof budget. Repeating the second command with the same name reads the original job. Use the first command to check progress after a timeout.

```sh
python example_chat.py --chat "$CHAT"
python example_chat.py --chat "$CHAT" --audit --wait 7200
```

In an existing SDK app, use base URL http://127.0.0.1:8183/v1 and add `extra_headers={"X-FP-Chat": name}` to each call. Pick a fresh opaque name of 1–64 letters, digits, underscores or hyphens. Send the entire history, including exact assistant whitespace. Alternate user and assistant messages and end on a new user message. Set one explicit reply budget. With streaming, wait for the final completion marker before relying on the receipt.

The local adapter checks the history against prior signed streams. It rejects concurrent or altered continuations and closes the conversation when an audit is requested. GET /v1/chats/{name} returns status and request IDs. POST /v1/chats/{name}/audit seals the roster. Both require a local bearer token. The worker stores audit IDs across restarts and checks the shared evidence against each turn. If interrupted while submitting a challenge, it leaves the outcome unresolved. A refused challenge, missing evidence or an expired job stays visible. Local polling ends after 24 hours. Do not send confidential prompts to a trial server.
