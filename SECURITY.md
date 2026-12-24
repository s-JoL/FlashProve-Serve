# Trust and deployment boundaries

This is experimental software for a private canary. The operator must opt in. An arbitrary API response captured in the past lacks the commitments, randomness and witness needed to create this audit.

## What the customer needs to trust

- Obtain the reference checkpoints and commitments, token mapping, template, verification keys, program identity, sampling policy and profile digest from trusted sources **before** sending a request. A verifier and hash supplied together by the same untrusted party cannot authenticate each other.
- Keep the client's request bytes, nonce and received stream. Check the receipt against those local records. The customer chooses the sample after delivery. A provider can withhold evidence. Preserve all missed selections and failed attempts.
- The reference score covers the entire generated sequence, including private spans. An approximate score permits deviations. It gives no separate guarantee for a particular visible token. A score with no useful bound must be reported as such. A verified reply does not establish which hardware or executable generated it.
- The FL2 key audit for the experimental 1K room reported 121.28 combined bits and 100.05 without proof of work. For the 8K room the corresponding values were 121.17 and 99.90. These are FL2 key estimates, not an end-to-end security rating. See the [room table](demo/README.md). ECC was off. The tested single-card keys were unkept. The [Lean proofs](provider/lean/) check mathematical statements about the protocol. They do not certify those keys, GPU code, the deployed service or every software dependency.

## Data handling

The service sees questions and model outputs and must keep private witness data for later proofs. The customer learns usage counts and sees timing and visible text. A model can disclose sensitive content in its own answer. Protect operator state, backups, logs and exported records. The public examples contain only test requests. Never put a live signing key, bearer credential, private witness, user transcript or operator database into the demo directory.

Use a private authenticated connection between the gateway and inference service. Keep the local adapter, proof tools, control routes and databases off the public internet. Review retention and deletion on each host, per-customer authentication, authorization, quotas, concurrency and proof capacity before expanding the deployment. The current pilot has one account and requires a pre-provisioned proof host.

## Interpreting failures

A signed receipt records a claim. An audit result of `VERIFIED` means the selected checks passed under the pinned assumptions. `REJECTED` means a check failed. `FAULT_OR_UNSETTLED` includes missing or unreadable evidence. Do not silently resample or attribute a timeout to misconduct. Cache discounts, factual accuracy and invoice prices remain outside the proof.

If reporting a problem, use a synthetic reproduction. Exclude user data, tokens, private prompts, key material and witness files. Use private vulnerability reporting on the repository when available.
