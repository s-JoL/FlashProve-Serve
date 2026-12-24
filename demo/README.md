# FlashProve Serve · Offline replay

**Can a customer check a model API response without receiving the provider’s private reasoning?** This archive contains recorded DeepSeek-R1-Distill-Llama-8B BF16 traffic and two real proof verifiers. It makes no inference calls. No provider account, GPU, model weights, Python environment or npm install is required for the JavaScript replay.

## Try it

Use Node.js 24 or newer. In the extracted folder, run the following command and open [the local page](http://127.0.0.1:18745/lab.html). Stop it with Ctrl+C.

```sh
node serve.mjs 18745
```

Click **Verify locally**. The first visible answer begins with 552 minutes. Change its first 552 to 553. The receipt still has a valid signature. The client detects that the visible token commitment differs. Restore it, increase the bill by one token, or drop the HiddenZK proof. A wrong count yields REJECTED. Absent evidence yields FAULT_OR_UNSETTLED. Each control starts from a fresh copy. The displayed text hides leading and trailing whitespace, while verification uses the recorded bytes.

Open the multi-turn page to replay four linked requests. Change the first user message in the last request. The client checks the original first three turns and rejects the altered fourth request.

## Run without a browser

```sh
node replay.mjs --case 1 --pin b3231b55aec0d10ce9652cde0a2977a956793aa5015d1b473ea881fbaae0db05
node replay.mjs --case long
node replay.mjs --chat dialog --pin 09a12d0cc5654ba18e13d5d8c6c290ebe8c5c5946ece7c3e3f40087ba4c0e77b
node replay.mjs --chat history
node replay.mjs --all
```

The first command checks one original and its three controls. The last checks every manifest entry and all included cases. Exit zero means original verdicts and control results match the stated expectations. A mismatch or a missing required file stops the run. The trusted copy of this software and its pins must come through a channel you trust. A checksum delivered by the same site detects accidental changes only.

For independent native verification run `python3 unpack.py 1 first` and follow the instructions in the included [provider kit](../provider/README.md). The client needs a native FL2 verifier with client exports and nested depths, plus fl2hz. An unmodified FL2 verifier can check the setup and batch proofs, but the client also has to check its own request and HiddenZK binding.

## What is included

* Cases 1–5 are the full uniform draw from a 100-call private trial. The customer verified signed receipts for all 100 responses, then selected five without replacement. One FL2 proof of 11,761,762 bytes and one 964-byte PLONK proof cover the selected statements together. Two scores are exact and three are approximate. The archive contains the five selected records. The request-level report includes summary rows for the other 95. No proof claim applies to them.
* Case 6 is a separate 48-token limit example with zero visible answer tokens. It was recorded under a separate pinned profile.
* The separate long request used a pinned 8K profile with a service limit of 8,162 tokens. It contains 7,207 public input, 83 system, 447 private reasoning and 54 visible tokens. Total 7,791. The model had no swapped IDs in this request. Its whole-reply score is approximate, [2516, 0, 1]. The FL2 proof is 14,739,802 bytes. FL2 took 475 seconds including initial self-checks. HiddenZK took 222 seconds. The elapsed time from challenge to the first full check was 62 minutes 59 seconds, including resource queues. Gateway, prover and first client shared a host. The later native and WebAssembly checks ran on another machine. The synthetic system instruction and private reasoning are omitted.
* For this long response, the operator deliberately signed three alternative claims using the real receipt key. The same model proof stays in place. The first claims 448 reasoning tokens and has a matching bill, but the FL2 score is invalid for that length. The second shifts one token into the visible reply, contradicting its frames. The third changes the system commitment. All three signatures pass and all three audits fail. These are controlled fixtures, not customer invoices. Run the long case to check all three without a server.
* The four-turn sensor conversation uses a second version of the HiddenZK guest. All four turns match the later model key, with 0, 288, 384 and 448 shared positions. This is a retrospective check only. The original signed profile lacks the model key. The ordinary audit with that profile is unresolved. The later external pins are checked separately. The longest turn is 844 tokens. The final reply incorrectly states a shipping time of three to four weeks. The shared proof and the count do not establish answer correctness. The demonstration system text was synthetic and is available in the research repository. Gateway, prover and first verifier ran on one host. These independent rechecks use customer-side files.
* [First long-chat attempt](results/chat-not-provable.json) records four signed turns of 4,995, 5,040, 4,780 and 5,061 tokens. The original model vocabulary and proof key disagree on token IDs 2822 and 3775. The provider refused the batch. The client outcome is FAULT_OR_UNSETTLED. This report contains aggregate counts and receipt digests only. No original failed proof exists to replay.

## A fresh conversation with a corrected tokenizer

The new document chat used a new profile, pinned at 10:12:28 UTC. Inference ran around 10:45 UTC. The challenge started at 10:45:58 UTC and the first complete check finished at 11:22:01 UTC. The service profile allows 8,162 tokens per turn. All four replies received approximate scores.

| Turn | Public prompt | System | Reasoning | Visible | Total | Shared proof positions | Score |
|---|---:|---:|---:|---:|---:|---:|---|
| 1 | 4,190 | 83 | 357 | 60 | 4,690 | 0 | [2180, 0, 1] |
| 2 | 4,266 | 83 | 426 | 59 | 4,834 | 4,256 | [2452, 0, 1] |
| 3 | 4,343 | 83 | 489 | 68 | 4,983 | 4,320 | [2740, 0, 1] |
| 4 | 4,424 | 83 | 301 | 48 | 4,856 | 4,416 | [1908, 0, 1] |

The 19,363 tokens include repeated history. Of these, 12,992 share proof positions. The provider reported 12,928 cached tokens. Proof sharing does not establish a cache hit or a billing discount. The shared FL2 proof is 14,735,898 bytes. The shared HiddenZK proof is 964 bytes. FL2 took about 204 seconds with self-checks and the PLONK prover reported 219.191 seconds. Queueing and other work contribute to the elapsed time. The provider, prover and first verifier shared a host.

The key numbers “No” and “ fail” differently from the checkpoint. FL2 checks IDs, so customers must independently approve the mapping to text. For new calls, the provider kit checks the SHA-256 of the corrected tokenizer.json, 7d2e3d8f7aec4b3f7d8ef32d819adae213474f27087c534d18b324c0fd59a658. Old profiles remain available for reproducing the original evidence. Never use an old profile to check a new deployment.

The public recordings omit the local service address from customer metadata. Signed receipts, HTTP request bodies, response streams and proof bytes are unchanged.

## What runs locally

The client checks the recorded request, nonce, seed, Ed25519 signature and system commitment. It reconstructs public prompt tokens from the fixed template and rebuilds reply tokens from the recorded stream’s byte boundaries. The verifier checks both setup commitments and the FL2 batch. It reconstructs the public statement using the FL2 export, checks its membership and verifies the SP1 PLONK proof under the pinned HiddenZK program. For a nested batch the client checks the earlier messages, layout depths and the second guest’s request blocks. Every successful export is compared with the digest of the native verifier’s export. The index points to content-addressed evidence, so repeated files are stored once.

Bill controls use a copy of the signed usage fields, not a commercial invoice. Cached counts are provider claims. A verified response is consistent with the pinned reference computation and sampling rule under its score. A nonzero score permits deviations over the full reply, including reasoning. The result cannot certify the actual machine, the model’s internal thought process, output quality or price. Lengths, public prompts, visible replies and commitments are disclosed. The pilot used an unkept setup and a single RTX PRO 6000 with ECC disabled. FL2’s own audit reports the following bits for the combined client dependencies. These keys are outside the Lean-kept guarantee.

| Room | Per round | Combined | Without proof of work |
|---|---:|---:|---:|
| 1K | 129.12 | 121.28 | 100.05 |
| 4K | 129.04 | 121.17 | 99.88 |
| 8K | 129.12 | 121.17 | 99.90 |

The separate [Blackwell compatibility report](results/blackwell-tests.json) covers 12 small FL2 test cases with byte-identical GPU and CPU outputs. It also records 23 upstream GPU tests. These are implementation checks, separate from the 8B measurements.

See [the trial report](results/README.md), [the retry log](results/prover.json), [the separate provider trial](results/provider.json), and [the license notices](notices/NOTICE.txt). Built with Llama. This independent engineering preview has no affiliation with the model or verifier authors.
