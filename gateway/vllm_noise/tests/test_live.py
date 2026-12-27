"""Against a running vLLM with the sampler loaded: FL2_NOISE_URL=http://127.0.0.1:8000 pytest gateway/vllm_noise/tests/test_live.py"""

import json
import os
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
from fl2_noise import reference

URL = os.environ.get("FL2_NOISE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="no server named in FL2_NOISE_URL")
PROMPT = [128000, 128011, *range(1000, 1040), 128012, 128013, 198]
YES_OR_NO = [128000, 128011, 3957, 264, 43038, 264, 3169, 315, 5021, 30, 22559, 7566, 477, 2360, 13, 128012, 128013, 271, 128014, 271]  # DeepSeek-R1-Distill-Llama
SEED = bytes(range(32))
SWAP = os.environ.get("FL2_SWAP", "")  # as the server has it


def ask(**more):
    body = {"model": "ds-r1-8b", "prompt": PROMPT, "max_tokens": 64, "temperature": 0, "return_token_ids": True} | more
    call = urllib.request.Request(URL + "/v1/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(call, timeout=300) as answer:
        return json.load(answer)["choices"][0]


def sampled(seed, temperature, **more):
    return ask(vllm_xargs={"fl2_seed": seed.hex(), "fl2_temperature256": temperature} | ({"fl2_swap": SWAP} if SWAP else {}), **more)


@pytest.mark.parametrize("temperature", [0, 179, 256])
def test_each_token_wins_under_the_reference_noise(temperature):
    """The top 20 raw logprobs differ from the logits by one constant for each row; rounding down moves a score by less than one unit."""
    choice = sampled(SEED, temperature, logprobs=20, return_tokens_as_token_ids=True)
    drawn = 0
    for i, (token, row) in enumerate(zip(choice["token_ids"], choice["logprobs"]["top_logprobs"])):
        noise = reference.noise(SEED, len(PROMPT) + i - 1, 128256, temperature)
        if SWAP:
            a, b = map(int, SWAP.split(","))
            noise[a], noise[b] = noise[b], noise[a]
        logprob = {int(k.removeprefix("token_id:")): v for k, v in row.items()}
        score = {v: 1024 * x + noise[v] for v, x in logprob.items()}
        assert score[token] > max(score.values()) - 1.01, (i, token)
        drawn += token != max(logprob, key=logprob.get)
    assert len(choice["token_ids"]) >= 10 and (drawn > 0) == (temperature > 0)


@pytest.mark.skipif(not SWAP, reason="no FL2_SWAP")
def test_the_two_tokens_take_each_others_noise():
    """Where one of the two is likely, some seeds have to choose by the noise of the other's number."""
    a, b = map(int, SWAP.split(","))
    told = 0
    for i in range(400):
        seed = i.to_bytes(4, "little") * 8
        choice = sampled(seed, 320, prompt=YES_OR_NO, max_tokens=1, logprobs=20, return_tokens_as_token_ids=True)
        row = {int(k.removeprefix("token_id:")): v for k, v in choice["logprobs"]["top_logprobs"][0].items()}
        noise = reference.noise(seed, len(YES_OR_NO) - 1, 128256, 320)
        by = lambda number: max(row, key=lambda v: 1024 * row[v] + noise[number(v)])
        right, wrong = by(lambda v: {a: b, b: a}.get(v, v)), by(lambda v: v)
        if right != wrong:
            told += 1
            assert choice["token_ids"] == [right], (i, right, wrong)
    assert told


def test_seeds_and_neighbours():
    """The same seed alone gives the same first tokens; stock requests in the same batch are left alone."""
    greedy = ask()["token_ids"]
    with ThreadPoolExecutor(24) as pool:
        ours = [pool.submit(sampled, bytes([i]) * 32, 256) for i in range(12)]
        stock = [pool.submit(ask) for _ in range(12)]
        ours, stock = [x.result()["token_ids"] for x in ours], [x.result()["token_ids"] for x in stock]
    assert len({tuple(x[:16]) for x in ours}) == 12
    assert sampled(bytes([3]) * 32, 256)["token_ids"][:4] == ours[3][:4]
    assert all(x[:4] == greedy[:4] for x in stock)


@pytest.mark.parametrize("bad", [
    {"temperature": 0.7}, {"presence_penalty": 0.5}, {"logit_bias": {"5": 1}}, {"min_tokens": 3}, {"vllm_xargs": {"fl2_seed": "00"}},
    {"vllm_xargs": {"fl2_seed": "00" * 32, "fl2_temperature256": 321}}, {"vllm_xargs": {"fl2_temperature256": 179}},
])  # fmt: skip
def test_unprovable_requests_are_refused(bad):
    with pytest.raises(urllib.error.HTTPError) as why:
        ask(**({"vllm_xargs": {"fl2_seed": SEED.hex(), "fl2_temperature256": 179}} | bad))
    assert why.value.code == 400 and "fl2" in why.value.read().decode()
