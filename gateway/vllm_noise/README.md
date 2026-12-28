# Reproduce FlashProve 2 sampling in vLLM

This optional sampling component aligns generation with the agreed model profile. The [gateway](../README.md) handles the signed delivery and audit workflow.

A logits processor for vLLM 0.35 that picks each token exactly as FlashProve 2 scores it: the first maximum of `floor(logit·1024) + N(t, v)`.
`fl2_noise/processor.py` states the rule and the rounding, `kernel.py` hashes (BLAKE2b-512) and adds the noise in one Triton kernel for the whole batch.

Start vLLM from the repository root. Replace `MODEL` with the prepared model directory. The second line illustrates the request fields used by the gateway.

    PYTHONPATH=gateway/vllm_noise vllm serve MODEL --logits-processors fl2_noise.processor:FL2Sampler
    curl .../v1/completions -d '{..., "temperature": 0, "vllm_xargs": {"fl2_seed": "<64 hex digits>", "fl2_temperature256": 179}}'

Run the following checks from `gateway/vllm_noise/`. Each line has different prerequisites.

    FLASHPROVE=~/workspace/FlashProve pytest tests/test_noise.py                    # CPU reference against FlashProve's own code
    FL2_NOISE_GPU=1 pytest tests/test_noise.py                                      # the kernel against the reference, all 128,256 entries
    FL2_NOISE_URL=http://127.0.0.1:8000 pytest tests/test_live.py                   # a running server
    python bench_kernel.py                                                          # the kernel's own time

`noise_table.u16` is written by `make_table.py` from a FlashProve checkout, and its hash is pinned in `reference.py`.
