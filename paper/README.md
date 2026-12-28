# FlashProve-Serve

**Bringing Verifiable Inference to Real-World LLM APIs** · Liang Song · December 2026

[Read the PDF](https://s-jol.github.io/FlashProve-Serve/paper.pdf) · [Repository copy](main.pdf) · [Audit two replies](https://s-jol.github.io/FlashProve-Serve/compare.html#Q06) · [Follow the proof through the code](../docs/ENGINEERING.md) · [Inspect the measurements](../docs/EVIDENCE.md)

FlashProve-Serve studies verifiable inference as infrastructure for LLM APIs. A common delivery and audit protocol works with separately pinned model profiles. The paper evaluates serving, proof generation and local verification, including private context and shared conversations.

The [public replay](../demo/README.md) includes 30 full records from the five-configuration study. The [evidence guide](../docs/EVIDENCE.md) separates those records from the other experiments. The [earlier FlashProve-Next paper](https://arxiv.org/abs/2611.33741v2) sampled parts of an execution trace. This paper checks the complete scored reply selected by the customer.

The current author revision separates verified scores from single-reply decisions and derives the sampling-noise work from two recorded 8B chats. It also distinguishes rejected claims from expected evidence faults. The [v2.0.4 PDF](https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0.4/FlashProve-Serve.pdf) preserves the original text. Both use the same study and proof records.

The manuscript, bibliography, tables and figures are included. To rebuild the PDF from this directory with Tectonic, run `tectonic -X compile main.tex`. No inference or proving run is required.

## Cite this paper

Liang Song. [FlashProve-Serve: Bringing Verifiable Inference to Real-World LLM APIs](https://github.com/s-JoL/FlashProve-Serve/releases/download/v2.0.4/FlashProve-Serve.pdf). December 2026. For a reproduction, include the [software release](https://github.com/s-JoL/FlashProve-Serve/releases/tag/v2.0.4) or the exact commit.

The [arXiv version history](https://arxiv.org/abs/2611.33741) starts with FlashProve-Next. Versions 1 and 2 describe the earlier method. Use the 13-page Serve PDF above for the signed-delivery study.

The [v2.0.4 replication package](https://github.com/s-JoL/FlashProve-Serve/releases/tag/v2.0.4) contains the original signed records and proofs.

## Citing the earlier work

[Where a Signed LLM Reply Differs](https://github.com/s-JoL/FlashProve-Serve/releases/download/v1.0.0/FlashProve-Serve.pdf) is a separate seven-page technical report. It asks which token the model would choose at a specific prefix. Cite that PDF for the local comparison. The seven-page report has its own release and should be cited separately from the arXiv record linked in the archive. To run the archived commands, start in [answer-audit](https://github.com/s-JoL/FlashProve-Serve/tree/v2.0.4/answer-audit) so paths such as `online/` resolve there.
