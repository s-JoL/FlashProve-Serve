# Replay the trial locally

[Compare whole replies and individual tokens](comparison/index.html) via the local server below. [Study guide](https://github.com/s-JoL/FlashProve-Serve/blob/8c988464c2ad5dfccdce7574a9c6b99e03ecfcfa/online/STUDIES.md).

Open the [browser replay](https://s-jol.github.io/FlashProve-Serve/demo/index.html#verify) or download [verify.html](https://github.com/s-JoL/FlashProve-Serve/releases/download/v1.0.0/verify.html) and choose **Verify locally** in desktop Chrome. The standalone file contains the proof data and two WebAssembly verifiers. It also works offline. For a source-based run, use Node.js 24 or newer from the [original repository root](https://github.com/s-JoL/FlashProve-Serve/tree/8c988464c2ad5dfccdce7574a9c6b99e03ecfcfa) or the root of the gh-pages branch.

```sh
node demo/live/offline.mjs > verified.json
node demo/live/controls.mjs
node demo/serve.mjs
```

The last command serves this directory at http://127.0.0.1:18745/ until stopped. To rebuild the standalone file, use `node demo/standalone.mjs /tmp/verify-local.html` with a new output name. The proof inputs are also available in [records](live/records/). Use [the native client](https://github.com/s-JoL/FlashProve-Serve/blob/8c988464c2ad5dfccdce7574a9c6b99e03ecfcfa/online/README.md) for a second implementation.

## What runs

1. Check the pinned profile, tokenizer, key material, stream signatures and recorded selection list.
2. Reconstruct the visible body from the signed token sequence. Retain each private span at its signed location. Never infer token boundaries by re-encoding the displayed string.
3. Check the FL2 batch and setup proofs. Match every score, slot and private opening to the corresponding receipt. Require both sides of a comparison at the same position.
4. Release outcomes only after all evidence checks. Attach the lab labels for navigation. A deliberately altered input in [the controls](live/controls.mjs) must produce no result.

The compact output of the display folds leading whitespace. The verified token sequence retains it. Positions count from zero after the reasoning delimiter. A filter separates alert, review, exact, unresolved and unsampled records. See [verification and trust](https://github.com/s-JoL/FlashProve-Serve/blob/main/SECURITY.md).
