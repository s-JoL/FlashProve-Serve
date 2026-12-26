# Did the API match the evaluated model?

A model vendor can keep the weights private and publish a commitment to them. An evaluator can check replies against that commitment. A customer can later ask whether a particular delivery agrees with the same reference.

Try this with two signed answers to **What is 3 plus 4?** The test gateway deliberately edited one reply before signing. Both signatures verify. The committed greedy choice at the disputed position is **7**, even for the receipt that says **8**.

**Scope.** This is a CPU replay with simulated roles. The original public lab run used DeepSeek-R1-Distill-Llama-8B and vLLM. We assigned different archived batches to evaluator and customer after collection. No independent evaluator, fresh inference, fresh proof generation, external deployment or commercial API is involved. The three example tasks illustrate the mechanics and cannot estimate model quality.

## Open the offline demo

Download [FlashProve-Serve-Preview.html](https://github.com/s-JoL/FlashProve-Serve/releases/download/v1.1.0-preview.1/FlashProve-Serve-Preview.html) and open the saved file in desktop Chrome. Select **Verify evaluation**, choose a receipt, then select **Check reply**. Switch IDs or change the evidence to exercise a control. **Save report** exports the selected finding and evaluator inputs. The JSON alone cannot replace the proofs.

## Use the SDK

With Node.js 24+ on PATH, run the following from the unpacked SDK kit or the source tree. The Python example uses uv with Python 3.12 and the OpenAI SDK. Only dependency installation needs network access. No API key or GPU is needed.

```sh
uv run --no-project --python 3.12 demo/preview/sdk.py --pick ask
```

The example starts a temporary provider on loopback. The SDK sends ordinary streaming chat requests with a fixture selector in a header. The simulated provider matches the request fields, restores the recorded handshake metadata and returns the archived SSE bytes. The evaluator checks the first batch. The customer receives four streams. The server then shuts down. Choose an ID or press Enter for all four. Node compares the captured requests and streams with the archived records and rechecks both batches offline.

To pin a report digest before the customer calls, supply an expected SHA-256 obtained from the evaluator. This example uses the digest of the bundled [evaluation.json](https://github.com/s-JoL/FlashProve-Serve/releases/download/v1.1.0-preview.1/evaluation.json).

```sh
uv run --no-project --python 3.12 demo/preview/sdk.py --pick 877ae415 --out my-report.json \
  --expect 18dbe22f7062f7f7854875681f06839f08c6b0c441a3a7780279e8a927cced0c
```

Try another digest. The client stops before making the four customer calls. For a real evaluator, authenticate the report and verifier independently. An alias, a digest provided solely by the API or a matching signature alone cannot establish which model was evaluated.

## Reproduce offline with Node alone

```sh
node demo/preview/cli.mjs evaluator > my-evaluation.json
node demo/preview/cli.mjs test > my-checks.json
node demo/preview/build.mjs my-offline-demo.html
```

The evaluator writes compact UTF-8 JSON without a final newline. Compare its SHA-256 with the value above. The test checks all four orders, a changed evaluator digest, an invalid order selection, profile change under the same name, altered usage, missing evidence, a damaged proof and recovery. The builder requires a new output filename.

| Request ID prefix | Verified behavior | Trimmed text equals the example answer |
|---|---|---|
| 877ae415 | A different token is certified at visible body offset 7. The signed text says 8. | No |
| 625a06b0 | Every ordinary visible token matches the greedy reference, including 7. | Yes |
| 95d66fa7 | All ordinary visible tokens match, even though the reply failed to return CLOUD. | No |
| a0a34ea2 | A positive upper bound leaves exact agreement unresolved. | No |

## Evidence and assumptions

[Original public archive](https://github.com/s-JoL/FlashProve-Serve/tree/8c988464c2ad5dfccdce7574a9c6b99e03ecfcfa/demo/live/records) · [Original operator guide](https://github.com/s-JoL/FlashProve-Serve/blob/8c988464c2ad5dfccdce7574a9c6b99e03ecfcfa/provider/INTEGRATION.md) · [FlashProve 2](https://www.anthropic.com/research/progress-on-flashprove)

- The pinned profile binds the weight and safeguard commitments, tokenizer, declared template and receipt key. Both batches use the same verifier key and nested private proof program. The selected requests use temperature zero and a 640-token limit. The original operator vouches for the model label. The FL2 key is unkept and ECC was disabled. See the supplied SECURITY.md.
- The verifier checks every required slot in batches 1 and 2 and all their corresponding signed records, FL2 setup and batch proofs, and HiddenZK proofs. Four customer examples are displayed. Switching IDs reuses the verified batch. The original sampling history is fixed. Other archived requests only support replay and have no new claim here.
- Each comparison uses its own signed context, including commitments to private spans. Matching the profile binds a reference. The proof separately tests the visible body or a specific position against that reference. A mismatch does not establish its cause. A matching result cannot identify the original machine, prove use of a particular backend, or certify an unexamined response.
- The SDK example checks request fields and captured SSE bytes against public fixtures. It cannot attest to the original transport, request freshness or the timing of the published selection. Task grading is a local, reproducible string comparison. The proofs cover inference statements, not the scoring code.

Independent project. Built with Llama. See LICENSE, NOTICE, THIRD_PARTY.md and the notices in demo/fl2 and demo/notices.
