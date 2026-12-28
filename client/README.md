# Audit a reply as a customer

Use the same client workflow for each supported model. Pin the deployment’s profile, keep the signed stream, select a retained request and verify the returned evidence. Changing checkpoints requires a new profile and compatible tokenization and verifier material. [What changes across models](../docs/EVIDENCE.md#model-adaptation)

To inspect a saved example without a provider, use the [offline replay](../demo/README.md). For your own requests, agree on the reference and verifier before delivery. Use a [participating gateway](../gateway/README.md).

**Chat compatibility.** Multi-turn records need a verifier that accepts version 2 spans. The [single-request verifier](../hidden-zk/verifier/src/lib.rs) reads a different record format. Check compatibility before relying on a live chat audit.

The Python package `fl2serve-client` installs the `fl2serve` command. Use it to pin a model profile before a call, save the signed stream and choose a request to audit later. The client reconstructs the public tokens from your record and checks the [provider’s evidence](../hidden-zk/PROTOCOL.md).

Run the example from the repository root and substitute your service URL, key material, local model directory and request IDs.

    pip install './client[prompt,fast]'      # fast = numpy, for the second computation of scalar_public

    fl2serve pin   --url https://provider --model DeepSeek-R1-Distill-Llama-8B --fl2-key KIT --sha256 HEX pinned/
    export FL2SERVE_API_KEY=...
    fl2serve chat  --url https://provider --profile pinned --records records --max-tokens 2048 "Where is my refund?"
    fl2serve choose --profile pinned --records records --rate 0.05
    fl2serve audit --url https://provider --profile pinned --records records --fl2-verifier VERIFIER --fl2hz FL2HZ REQ_ID...
    fl2serve bill  --profile pinned --records records --column hidden_reasoning=reasoning_tokens invoice.csv

`--model` points to a local directory with the matching tokenizer and template files. For a first audit, arrange enough `burst_tokens` (e.g. 8,192 for a request totaling at most 8,192 tokens) and use the recorded request ID. A random draw can return no IDs. At the default 5% hard quota with zero burst, a first request totaling 1,000 tokens earns 50 and costs 1,000 to challenge. The gateway can return HTTP 429 even for a selected request. Save the selection, admission and verdict separately. A bill marked `VERIFIED` with `evidence=receipt` confirms agreement with the signed counts even if an audit is outstanding.

`VERIFIER` is FlashProve 2's verifier with `patches/flashprove2/0002`, `FL2HZ` the program of `hidden-zk/verifier`. `verify RECORD BUNDLE` checks a
bundle that is already on disk, and `check RECORD...` a receipt, both without a network. In Python:

```python
from fl2serve_client import Client

with Client("https://provider", profile="pinned", records="records", api_key=key) as client:
    stream = client.chat.completions.create(messages=[{"role": "user", "content": "Where is my refund?"}], stream=True, max_tokens=2048)
    for chunk in stream:
        ...
    stream.report.verdict, stream.stage1.receipt["usage"]
```

**Chats.** Name the chat and count its turns, and the provider can prove the turns together:

    fl2serve chat --chat refund ... "Where is my refund?"      # begins the chat; the same line with another question goes on with it
    fl2serve audit-chat ... --fl2-verifier VERIFIER --fl2hz FL2HZ refund

In Python these are `create(..., chat="refund", turn=0)` and `ChatAudit`. Each turn is checked against its own record as any request is; FlashProve 2's
verifier and the PLONK check run once for each proof file. The chat is `REJECTED` if one of its turns is, or if a turn names a system prompt that the
profile does not publish. It is `VERIFIED` only if all turns are there, all are `VERIFIED`, and all ran under the same hidden system prompt. Otherwise
it is `FAULT_OR_UNSETTLED`. The reasons name the turn: `turn 2: digest_not_listed`. How many tokens a turn shares with earlier ones (`shared_tokens`) comes
from this client's own run of FlashProve 2's verifier and never from the provider. It has no effect on the bill, which is the sum of the turns' six fields.
A provider audits a chat whole, so `choose` draws whole chats. The profile needs `nested_program_key`, and the verifier also
`patches/flashprove2-v2/nested/0001`. Past reasoning that stays in a later prompt as a hidden span (tool loops of Qwen3) is not supported.

**Verdicts and exit codes.** `VERIFIED` (0): every check ran and passed. `REJECTED` (1): a check ran on complete material and failed.
`FAULT_OR_UNSETTLED` (2): something is missing, late, cut or unknown. A missing proof is always the third.

**What you must bring yourself.** The model's folder, FlashProve 2's verifier key and the digest of the profile. A profile taken from the provider
alone pins only that the provider does not change it later. `fl2serve key-digest KIT` prints the digest that a profile must have.

**What no verdict says.** `cached` is a signed claim. FlashProve 2's score bounds how far the replies are from the pinned model, and hidden reasoning shares
that score with the visible tokens, so a long hidden part can cover for a short visible one. A hidden system prompt takes no share of it.

**Tests.** `python -m pytest tests` runs against a tiny provider with stand-ins for both verifiers. `tests/test_real_tools.py` runs the real
ones if `FL2SERVE_VERIFIER`, `FL2SERVE_FL2`, `FL2SERVE_FL2HZ` and `FL2SERVE_REAL_AUDIT` are set. The last line counts both kinds.

### Reading invoice results

Use `match_status` on the invoice and each finding. `RECEIPT_MATCHED` means the counts match the signed receipt. `PROOF_VERIFIED` also requires a recorded successful audit. `MIXED` means the invoice contains both kinds of matches. A rejection or unresolved row takes precedence over successful matches. The existing `verdict` and exit code describe reconciliation only.

The CLI reads local audit reports. The Python caller supplies the verified request IDs in `proved`. Neither path reruns a proof when comparing invoices. Cache hits remain signed claims even for proved rows. Retain challenge history to track outstanding audits.
