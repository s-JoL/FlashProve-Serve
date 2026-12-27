# Third-party materials

Original FlashProve-Serve code is distributed under [Apache 2.0](LICENSE). The following notices accompany the source, verification binaries and replay.

- [FlashProve 2 at c0b90132](https://github.com/anthropics/FlashProve/tree/c0b901329435f3060a9b98720529ef1d5575ae69) supplies the reference implementation and the basis of the verification modules. See [upstream license](demo/fl2/LICENSE), [notices](demo/fl2/NOTICE), [upstream inventory](demo/fl2/THIRD_PARTY.md) and [license texts](demo/fl2/licenses). The upstream inventory describes its full distribution. This package includes a subset. [Changes to the converter and verifier](patches/flashprove2/README.md) and the [nested export patch](patches/flashprove2-v2/nested/0001-export-depths.patch) are included.
- The [HiddenZK verifier](hidden-zk/verifier/README.md) uses SP1 and Rust dependencies. See [locked versions](hidden-zk/verifier/Cargo.lock) and [crate notices](demo/notices/RUST.txt).
- The recorded service uses [DeepSeek-R1-Distill-Llama-8B](https://huggingface.co/deepseek-ai/DeepSeek-R1-Distill-Llama-8B). See [DeepSeek MIT terms](demo/notices/DEEPSEEK-LICENSE.txt) and the [Llama 3.1 Community License](demo/notices/LLAMA-LICENSE.txt). No model weights are included.

Built with Llama. Llama 3.1 is licensed under the Llama 3.1 Community License, Copyright © Meta Platforms, Inc. All Rights Reserved.
