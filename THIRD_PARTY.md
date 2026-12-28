# Third-party materials

Original FlashProve-Serve code is distributed under [Apache 2.0](LICENSE). The following notices accompany the source, verification binaries and replay.

- [FlashProve 2 at c0b90132](https://github.com/anthropics/FlashProve/tree/c0b901329435f3060a9b98720529ef1d5575ae69) supplies the reference implementation and the basis of the verification modules. See [upstream license](fl2/LICENSE), [notices](fl2/NOTICE), [upstream inventory](fl2/THIRD_PARTY.md) and [license texts](fl2/licenses). The upstream inventory describes its full distribution. This package includes a subset. [Changes to the converter and verifier](https://github.com/s-JoL/FlashProve-Serve/blob/a6c3196067b57ce0926298fe2e59d6908087b0bc/patches/flashprove2/README.md) and the [nested export patch](https://github.com/s-JoL/FlashProve-Serve/blob/a6c3196067b57ce0926298fe2e59d6908087b0bc/patches/flashprove2-v2/nested/0001-export-depths.patch) are included.
- The [HiddenZK verifier](https://github.com/s-JoL/FlashProve-Serve/blob/a6c3196067b57ce0926298fe2e59d6908087b0bc/hidden-zk/verifier/README.md) uses SP1 and Rust dependencies. See [locked versions](https://github.com/s-JoL/FlashProve-Serve/blob/a6c3196067b57ce0926298fe2e59d6908087b0bc/hidden-zk/verifier/Cargo.lock) and [crate notices](notices/RUST.txt).
- The recorded service uses [DeepSeek-R1-Distill-Llama-8B](https://huggingface.co/deepseek-ai/DeepSeek-R1-Distill-Llama-8B). See [DeepSeek MIT terms](notices/DEEPSEEK-LICENSE.txt) and the [Llama 3.1 Community License](notices/LLAMA-LICENSE.txt). No model weights are included.

Built with Llama. Llama 3.1 is licensed under the Llama 3.1 Community License, Copyright © Meta Platforms, Inc. All Rights Reserved.
