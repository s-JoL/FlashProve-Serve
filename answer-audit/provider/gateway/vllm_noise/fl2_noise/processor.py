"""FlashProve 2's deterministic sampling for stock vLLM (0.35, logits processors of the V2 model runner).

    vllm serve MODEL --logits-processors fl2_noise.processor:FL2Sampler
    request: "temperature": 0, "vllm_xargs": {"fl2_seed": "<64 hex digits>", "fl2_temperature256": 179}

A request that names fl2_seed gets, for the i-th token of its reply (from 0), the first maximum over v of

    floor(logit[v] * 1024) + N(t, v),        t = prompt_len + i - 1, the position of the last token read,

where N is the integer noise of FlashProve 2's spec/ENDS.md section 2 at this seed and temperature. Logits are in nats and are rounded
down to 2^-10 nats, as FlashProve rounds its own function's finer logits. This is the choice whose gap FlashProve scores as 0, provided
that the engine's logits equal the proved function's; vLLM's bf16 or 4-bit kernels round otherwise, and the gaps G and K measure that.

"fl2_swap": "2822,3775" says that the proved function has these two tokens at each other's number: the noise of one then falls on the other. The numbers
are fixed when vLLM starts, by FL2_SWAP=2822,3775 in its environment, and a request with other ones is refused.

apply() leaves the integer scores in the float32 logits, exactly, since they stay far below 2^24, and vLLM's greedy path takes the first
maximum. Requests without fl2_seed are sampled as usual, also in the same batch.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from vllm.v1.worker.gpu.sample.logits_processor import LogitsContext, LogitsProcessor, LogitsProcRequestState

from fl2_noise.reference import HOTTEST, table

if TYPE_CHECKING:
    import torch
    from vllm import SamplingParams
    from vllm.config import VllmConfig

OFF = -1
SWAP = os.environ.get("FL2_SWAP", "")


def _asked(params: SamplingParams) -> tuple[bytes, int] | None:
    extra = params.extra_args or {}
    if "fl2_seed" not in extra and "fl2_temperature256" not in extra:
        return None
    try:
        seed, temperature = bytes.fromhex(extra["fl2_seed"]), extra["fl2_temperature256"]
    except (KeyError, TypeError, ValueError):
        raise ValueError("fl2_seed takes 64 hex digits, along with fl2_temperature256") from None
    if len(seed) != 32:
        raise ValueError("fl2_seed takes 64 hex digits")
    if type(temperature) is not int or not 0 <= temperature <= HOTTEST:
        raise ValueError(f"fl2_temperature256 takes an integer from 0 to {HOTTEST}")
    if extra.get("fl2_swap", "") != SWAP:
        raise ValueError("fl2_swap differs from the FL2_SWAP that this server was started with")
    return seed, temperature


class FL2Sampler(LogitsProcessor):
    @classmethod
    def validate_params(cls, sampling_params: SamplingParams) -> None:
        if _asked(sampling_params) is None:
            return
        p = sampling_params
        if p.temperature != 0:
            raise ValueError("with fl2_seed, temperature must be 0: the noise already has fl2_temperature256")
        # Each of these moves the choice away from the function that FlashProve proves.
        moved = {
            "presence_penalty": p.presence_penalty, "frequency_penalty": p.frequency_penalty, "repetition_penalty": p.repetition_penalty != 1,
            "logit_bias": p.logit_bias, "allowed_token_ids": p.allowed_token_ids, "bad_words": p.bad_words, "min_tokens": p.min_tokens,
            "structured_outputs": p.structured_outputs, "thinking_token_budget": p.thinking_token_budget is not None,
        }  # fmt: skip
        if named := [name for name, value in moved.items() if value]:
            raise ValueError(f"fl2_seed does not go with {', '.join(named)}")

    def __init__(self, vllm_config: VllmConfig, req_states: LogitsProcRequestState):
        import numpy as np
        import torch
        from vllm.v1.worker.gpu.buffer_utils import UvaBufferPool

        from fl2_noise.kernel import score_

        if vllm_config.speculative_config is not None:
            raise ValueError("FL2Sampler does not support speculative decoding")
        slots, device = req_states.max_num_reqs, req_states.device
        self._seeds, self._temperatures = np.zeros((slots, 4), np.int64), np.full(slots, OFF, np.int32)
        self._staged = UvaBufferPool((slots, 4), torch.int64), UvaBufferPool(slots, torch.int32)
        self.seeds = torch.from_numpy(self._seeds).to(device)
        self.temperatures = torch.from_numpy(self._temperatures).to(device)
        self.table = torch.from_numpy(table().astype(np.int16)).to(device)
        self.swap = [int(x) for x in SWAP.split(",")] if SWAP else None
        # Compiles the kernel now, for the argument types of apply(), and not under the first request.
        rows, nobody = torch.zeros(2, dtype=torch.int64, device=device), torch.zeros(2, req_states.vocab_size, device=device)
        score_(nobody, rows, rows, self.seeds, self.temperatures, self.table)

    def add_request(self, req_idx: int, sampling_params: SamplingParams) -> bool:
        import numpy as np

        asked = _asked(sampling_params)
        self._temperatures[req_idx] = asked[1] if asked else OFF
        if asked:
            self._seeds[req_idx] = np.frombuffer(asked[0], "<i8")
        return asked is not None

    def apply_staged_writes(self) -> None:
        for pool, host, device in zip(self._staged, (self._seeds, self._temperatures), (self.seeds, self.temperatures)):
            pool.copy_to_gpu(host, out=device)

    def apply(self, logits: torch.Tensor, ctx: LogitsContext) -> torch.Tensor:
        if (self._temperatures[ctx.idx_mapping_np] == OFF).all():
            return logits
        from fl2_noise.kernel import score_

        if self.swap:  # To the key's numbers and back. The rows of requests without a seed come out as they went in.
            logits[:, self.swap] = logits[:, self.swap[::-1]]
        scored = score_(logits, ctx.expanded_idx_mapping, ctx.pos, self.seeds, self.temperatures, self.table)
        if self.swap:
            scored[:, self.swap] = scored[:, self.swap[::-1]]
        return scored
