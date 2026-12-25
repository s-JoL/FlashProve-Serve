# Third-party components

FlashProve Serve is independent of the upstream model and proof authors. Original project code is available under the [Apache License 2.0](LICENSE). Existing copyright statements, third-party materials and their licenses remain in effect.

| Component | Distribution and attribution |
|---|---|
| [FlashProve 2](https://github.com/anthropics/FlashProve/tree/c0b901329435f3060a9b98720529ef1d5575ae69) | Copyright 2026 Anthropic PBC. [Apache-2.0](demo/fl2/LICENSE), [upstream NOTICE](demo/fl2/NOTICE), [component inventory](demo/fl2/THIRD_PARTY.md). The upstream runner and a patched verifier build are in demo/fl2. Upstream source is obtained separately. |
| FL2 modifications | [Client patches](https://github.com/s-JoL/FlashProve-Serve/blob/main/provider/patches/flashprove2/README.md) add reasoning model support, public equation exports and WebAssembly support. [Engine patches](https://github.com/s-JoL/FlashProve-Serve/blob/main/provider/patches/flashprove2-v2/README.md) add Blackwell support, QK normalization and shared prefixes. The patch files identify affected sources. |
| [SP1](https://github.com/succinctlabs/sp1) and Rust dependencies | The HiddenZK WebAssembly build uses sp1-verifier 6.10.0. See the [Cargo lockfile](https://github.com/s-JoL/FlashProve-Serve/blob/main/provider/hidden-zk/verifier/Cargo.lock), [crate licenses and notices](demo/notices/RUST.txt) and [prover build scripts](https://github.com/s-JoL/FlashProve-Serve/tree/main/provider/hidden-zk/prover/). The GPU prover, SP1 setup files and guest binaries are separate deployment inputs. |
| [DeepSeek-R1-Distill-Llama-8B](https://huggingface.co/deepseek-ai/DeepSeek-R1-Distill-Llama-8B) | The replay includes tokenizer assets, recorded test output and configuration. The numbered profile swaps token IDs 2822 and 3775 to match the proof key. No model weights are included. See the [DeepSeek MIT text](demo/notices/DEEPSEEK-LICENSE.txt), [Llama 3.1 Community License](demo/notices/LLAMA-LICENSE.txt) and [notice](demo/notices/NOTICE.txt). |
| Python and serving tools | Python dependencies, vLLM, CUDA and other deployment tools are installed separately. See [pyproject.toml](https://github.com/s-JoL/FlashProve-Serve/blob/main/provider/pyproject.toml) and [the deployment instructions](https://github.com/s-JoL/FlashProve-Serve/blob/main/provider/DEPLOY.md). |

**Built with Llama.** Llama 3.1 is licensed under the Llama 3.1 Community License, Copyright © Meta Platforms, Inc. All Rights Reserved.
