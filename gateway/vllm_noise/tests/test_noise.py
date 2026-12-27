"""Bit-exactness of the noise: CPU reference against FlashProve 2's own code, GPU kernel against the CPU reference.

FLASHPROVE=/path/to/FlashProve pytest gateway/vllm_noise/tests    (GPU part: needs CUDA, under gpu.lock)
"""

import os
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
from fl2_noise import reference

torch = pytest.importorskip("torch") if os.environ.get("FL2_NOISE_GPU") else None
FL2 = Path(os.environ.get("FLASHPROVE", Path.home() / "workspace/FlashProve"))
VOCABULARY = 128256
SEEDS = bytes(32), b"\xff" * 32, bytes(range(32)), bytes.fromhex("8f" * 31 + "01")
CASES = [(seed, t, T) for seed in SEEDS for t, T in [(0, 256), (1, 179), (4095, 256), (131071, 320), (77, 1), (12, 0)]]


@pytest.mark.skipif(not FL2.exists(), reason="no FlashProve checkout")
def test_reference_is_flashproves():
    sys.path.insert(0, str(FL2))
    sys.dont_write_bytecode = True
    from functions.ends.gumbel import table
    from functions.ends.model import choice, noise_at

    assert np.array_equal(reference.table(), table())
    rng = np.random.default_rng(1)
    for seed, t, T in CASES[:8]:
        request, listed = {"seed": seed.hex(), "temperature": T}, np.array(table())
        assert np.array_equal(reference.noise(seed, t, VOCABULARY, T), noise_at(request, t, VOCABULARY, listed))
        logits = rng.normal(0, 4, VOCABULARY).astype(np.float32)
        assert reference.choose(logits, seed, t, T) == choice(logits, request, t, listed)


@pytest.fixture
def state():
    if torch is None or not torch.cuda.is_available():
        pytest.skip("no GPU asked for: set FL2_NOISE_GPU=1")
    seeds = np.frombuffer(b"".join(seed for seed, _, _ in CASES), "<i8").reshape(-1, 4)
    temperatures = np.array([T for _, _, T in CASES], np.int32)
    table = reference.table().astype(np.int16)
    return [torch.from_numpy(x.copy()).cuda() for x in (seeds, temperatures, table)]


def positions(order):
    return torch.tensor([CASES[i][1] for i in order], device="cuda")


@pytest.mark.parametrize("vocabulary", [VOCABULARY, 1000, 32001])
def test_gpu_noise_is_exact(state, vocabulary):
    from fl2_noise.kernel import score_

    order = np.random.default_rng(2).permutation(len(CASES))
    got = score_(
        torch.zeros(len(CASES), vocabulary, device="cuda"), torch.tensor(order, device="cuda", dtype=torch.int32),
        positions(order), *state,
    ).cpu().numpy()  # fmt: skip
    for row, i in zip(got, order):
        assert np.array_equal(row, reference.noise(CASES[i][0], CASES[i][1], vocabulary, CASES[i][2]))


def test_gpu_scores_and_choice(state):
    from fl2_noise.kernel import score_

    rng = np.random.default_rng(3)
    logits = rng.normal(0, 6, (len(CASES), VOCABULARY)).astype(np.float32)
    logits[::2] = np.round(logits[::2] * 8) / 8  # bf16 logits are this coarse, so that greedy rows have ties
    logits[:, 5] = -np.inf
    slots = torch.arange(len(CASES), device="cuda", dtype=torch.int32)
    scores = score_(torch.from_numpy(logits.copy()).cuda(), slots, positions(range(len(CASES))), *state)
    for row, chosen, own, (seed, t, T) in zip(scores.cpu().numpy(), scores.argmax(-1).tolist(), logits, CASES):
        assert np.array_equal(row, np.floor(own.astype(np.float64) * 1024) + reference.noise(seed, t, VOCABULARY, T))
        assert chosen == reference.choose(own, seed, t, T)


def test_other_rows_are_untouched(state):
    from fl2_noise.kernel import score_

    logits = torch.randn(3, VOCABULARY, device="cuda")
    state[1][1] = -1
    out = score_(logits.clone(), torch.tensor([1, -1, 0], device="cuda", dtype=torch.int32), positions([1, 1, 0]), *state)
    assert torch.equal(out[:2], logits[:2]) and not torch.equal(out[2], logits[2])
