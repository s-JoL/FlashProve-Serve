# FlashProve Serve

**Your API provider signed a receipt for 448 private reasoning tokens. How would you know if there were only 447?**

We tried it. We served a real DeepSeek-R1-Distill-Llama-8B response through vLLM and deliberately signed two receipts for the same answer. Both signatures validate. Only the original count of 447 fits the proof. You can check this on a laptop without seeing the private reasoning.

[Technical report](paper/main.pdf) · [Watch the 20-second replay](media/one-extra-token.mp4) · [Run a private vLLM pilot](provider/DEPLOY.md) · [Read the measurements](MEASUREMENTS.md) · [中文](README.zh-CN.md)

[![A local verification of two signed receipts. Both signatures are valid. The original 447-token claim verifies and the 448-token control is rejected.](media/receipts.png)](media/one-extra-token.mp4)

## Try the signed receipts

From the repository root, with Node.js 24 or newer, run

```sh
node demo/serve.mjs
```

Open [127.0.0.1:18745](http://127.0.0.1:18745/) and click **Verify both receipts**. Expand the details to see the prompt, the exact answer and each check. The page runs two WebAssembly verifiers on your CPU. Once loaded, you can disconnect from the network. No account, GPU, model weights or package install is needed.

The test uses a recorded 7,791-token request. We changed the private count, updated the usage fields and had the operator sign again. The visible answer and original proof stayed fixed. The score encoded in that proof is invalid for the newly claimed length. The test demonstrates a discrepancy we introduced ourselves. It makes no allegation about any API vendor.

Three more experiments run on the same local server.

| Open | What to try |
|---|---|
| [Edit an answer](http://127.0.0.1:18745/lab.html) | Change 552 to 553. The signature still validates, but the response no longer matches its committed tokens. Remove a proof to see an unresolved audit. |
| [Two-host trial](http://127.0.0.1:18745/split.html) | Verify two responses selected after delivery. One scored exactly and one approximately. The inference server kept serving during proof generation. |
| [Multi-turn](http://127.0.0.1:18745/chat.html) | Choose **Long history**. Change a character of an earlier question in the final request. Check which of the four turns fails. |

Prefer a terminal? Run `node demo/replay.mjs --case long` to check the original and three signed controls. [Reproduction instructions](REPRODUCE.md) cover the other runs, profile hashes, source builds and tests.

## How an API call becomes auditable

FlashProve Serve is an independent serving layer built on [Anthropic’s FlashProve 2](https://github.com/anthropics/FlashProve/tree/c0b901329435f3060a9b98720529ef1d5575ae69). A cooperating provider runs a gateway, a vLLM replica and a proof service. The customer controls which signed responses to audit.

1. **Before inference**, the customer pins the reference model profile, including commitments, tokenizer and keys. The provider commits to its share of the sampling seed before the customer supplies a random nonce.
2. **During inference**, the customer sends an OpenAI-compatible Chat Completions request. The local adapter saves the exact request and stream, then checks the signed receipt. The provider retains the private tokens needed to produce proofs.
3. **After delivery**, the customer can request a proof for a specific response or let the adapter draw a random sample of signed responses. The two policies are tracked separately.
4. **On the customer’s device**, the client checks the recorded bytes and counts, runs the FL2 verifier and uses a second proof, HiddenZK, to bind the private spans to the same computation. The customer learns their lengths without receiving their contents.

The [technical report and LaTeX source](paper/) give the construction, measurements and limitations. The [protocol](provider/hidden-zk/PROTOCOL.md) describes the statements and byte formats. The [patches](provider/patches/flashprove2-v2/README.md) cover the single-card Blackwell prover, shared chat history and model support. The original FL2 repository stays separate.

## Connect an existing application

This developer preview supports a private, single-account canary. The [operator guide](provider/DEPLOY.md) starts from a prepared FL2 site. The [integration guide](provider/INTEGRATION.md) provisions the customer profile, gateway credentials and local adapter. Once running, an application can use the ordinary OpenAI Python SDK.

```python
import os
from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:8181/v1",
                api_key=os.environ["PILOT_TOKEN"], max_retries=0)
reply = client.chat.completions.create(
    model="ds-r1-8b",
    messages=[{"role": "user", "content": "How many seconds are in three minutes?"}],
    temperature=0.7,
    max_tokens=650,
)
print(reply.id, reply.choices[0].message.content, reply.usage)
```

Later, from a terminal with the same local credential, use the returned ID to request a proof.

```sh
flashprove-serve query --id "$ID" --audit --wait 3600
```

The [customer adapter](provider/flashprove_serve/) keeps a local ledger across restarts. Its default draw is one receipt in each complete window of 100 signed requests. A missed or refused proof remains unresolved. Protect the ledger and exported files as customer data. The included replays use test prompts.

## What passed, and what remains open

- In a **100-call pilot**, the customer drew five receipts after delivery. All five verified, with two exact scores and three approximate scores. The remaining 95 had signatures only. That deployment stopped vLLM to reuse its GPU for proving.
- In a **separate two-host pilot**, the customer got a signed answer while the FL2 process was running. The two targeted audits took about 28 minutes each, including queueing. Their measured proof phases took about six minutes each. Browser replay uses precomputed proofs.
- In a **second 100-call window** on separate hosts, all 100 responses had signed receipts. Only 73 had nonblank text with a 256-token generation limit. The one randomly selected audit verified with an approximate score in 476.491 seconds. See the [aggregate results](demo/results/window-100.json).
- In a **four-turn conversation**, one FL2 proof and one HiddenZK proof covered 19,363 tokens summed across calls, including repeated history. This was an 8K profile. The [first failed conversation](demo/results/chat-not-provable.json) is retained alongside the corrected run.

A signature authenticates a claim. A successful audit checks consistency with a pinned reference computation and sampling rule across the whole reply, including private reasoning. A nonzero score allows deviations. Even an exact score cannot establish the real execution path, factual accuracy, reasoning quality, cache use or price. A provider can decline a proof. It sees the customer's prompt.

These experiments used unkept model keys and disabled ECC. The replay trusts the supplied profile and verifier files. Real customers must obtain trusted commitments independently before calling the service. Review [limitations and security assumptions](SECURITY.md) before using it.

## License

Original FlashProve Serve code is licensed under [Apache-2.0](LICENSE). [Notices](NOTICE) and [third-party terms](THIRD_PARTY.md) apply to bundled components. **Built with Llama.** No model weights or private signing keys are distributed. This project is independent of Anthropic, DeepSeek and Meta.
