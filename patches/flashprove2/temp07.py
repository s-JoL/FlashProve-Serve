"""Reads groups of replies at temperature 0.7 (179/256), which FL2's own rule leaves "not judged: another temperature".

    python temp07.py read SCORES.jsonl            the word on a group. A line is a reply: {"n": tokens, "score": [G, K, E], "ended": bool,
                                                  "seed": hex}, with "score": null if its proof is missing. G counts 2^-10 nats, as in FL2's receipts
    python temp07.py calibrate LOGITS.npz [N]     whether honest groups of 30 replies of N tokens (default 256) pass, from a real model:
                                                  arrays function and engine, positions x tokens, in nats (the same tokens in both, the
                                                  function's largest K are enough), as the reference and as the serving engine have them
    python temp07.py selftest
    python temp07.py against ROAD                 compares read with FL2's compiled rule (client/, the program road), which gets the same
                                                  made-up groups as replies at temperature 256/256

FL2 is not changed, and its bars for 0 and 256 stay what they are. temp07.json has the bars and what stands behind them.
"""

import json
import random
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

import numpy as np

BARS = json.loads(Path(__file__).with_name("temp07.json").read_text())
T, CLIP, SLACK = BARS["temperature"] / 256, 704, 128  # The last two are of client/src/road/rule.rs, and the clip counts 256ths of a nat.


def price(n, a):
    return min(CLIP * n, n + SLACK << a - 1)


def grade(n, g):
    """The class of a score: 1 is at most 1/256 nat a token, 5 at most 16/256, 6 is open."""
    return next((a for a in range(1, 6) if g <= 4 * price(n, a)), 6)


def read(rows):
    """The word on a group: the sums of FL2's rule for one kind of replies. Only "passed" is a pass, and nothing here accuses."""
    if any(r["score"] is None for r in rows):
        return "incomplete: a proof is missing"
    if len({r["seed"] for r in rows}) < len(rows):
        return "no verdict: two replies share a seed"
    count, words, line = len(rows), sum(r["n"] for r in rows), BARS["line_quarters_of_a_256th"]
    prices = [(r["n"], price(r["n"], grade(r["n"], r["score"][0]))) for r in rows]
    opened = [r["n"] for r in rows if grade(r["n"], r["score"][0]) == 6]
    ended = [r["score"] for r in rows if r["ended"]]
    counts, longer = count >= BARS["least_replies"] and words >= 64 * count, words > 1024 * count
    over = counts and (
        4 * sum(p for _, p in prices) > line * (words + SLACK * count)
        or sum(opened) > 1024 + 4 * words // 1000
        or not longer and 100 * sum(r["score"][1] > 0 for r in rows) > 80 * count
    )
    over |= len(opened) > 1 + 64 * count // 1000 or sum(e == 0 and g > 0 for g, _, e in ended) > 3 + 24 * len(ended) // 1000
    means = sum(min(-(-4096 * p // (n + min(n, SLACK))), 32 * 4096) for n, p in prices)
    good = counts and not longer and 1000 * sum(opened) <= 50 * words and means <= 1024 * line * count
    if over or good and len(opened) > 1 + count // 100:
        return f"not passed, and no alarm ({BARS['status']})"
    return f"passed ({BARS['status']})" if good else "no verdict: too few, too short, too long or too far one by one"


def expected(function, engine, t):
    """The expected gap of each position to second order: Var_p(e) / 2t."""
    p = np.exp((function - function.max(1, keepdims=True)) / t)
    p /= p.sum(1, keepdims=True)
    e = engine - function
    return ((p * e**2).sum(1) - (p * e).sum(1) ** 2) / (2 * t)


def gaps(function, engine, t, draw):
    """How far the engine's choice is from the function's under the same noise, for one draw at each position."""
    noise = t * draw.gumbel(size=function.shape)
    chosen, own = (engine + noise).argmax(1), function + noise
    return own.max(1) - own[np.arange(len(own)), chosen]


def calibrate(function, engine, n=256, groups=1000):
    draw = np.random.default_rng(0)
    result = {"positions": len(function), "reply_tokens": n, "groups": groups}
    for name, t in (("temperature_1", 1.0), ("temperature_0.7", T)):
        pool = np.concatenate([gaps(function, engine, t, draw) for _ in range(20)])
        some = lambda: pool[draw.integers(len(pool), size=n)]
        words = []
        for _ in range(groups):
            replies = [some() for _ in range(BARS["least_replies"])]
            scores = [[1024 * np.minimum(x, 2.75).sum(), int((x > 2.75).sum()), 1] for x in replies]
            words.append(read([{"n": n, "score": s, "ended": False, "seed": i} for i, s in enumerate(scores)]))
        result[name] = {
            "mean_gap_256ths": round(256 * float(pool.mean()), 4),
            "second_order_256ths": round(256 * float(expected(function, engine, t).mean()), 4),
            "honest_groups_that_pass": sum(x.startswith("passed") for x in words) / groups,
        }
    return result


def selftest():
    draw = np.random.default_rng(1)
    function = np.sort(draw.normal(0, 3, (20000, 200)) - 1.5 * np.log(np.arange(1, 201)), 1)
    for size in 0.02, 0.05:
        found = calibrate(function, function + draw.normal(0, size, function.shape), groups=100)
        one, low = found["temperature_1"], found["temperature_0.7"]
        print(f"errors of {size} nats: {found}")
        for x in one, low:
            assert abs(x["mean_gap_256ths"] / x["second_order_256ths"] - 1) < 0.1, "the formula does not hold"
        assert low["second_order_256ths"] <= 256 / 179 * one["second_order_256ths"], "the bound does not hold"
    reply = lambda g, i, far=0: {"n": 256, "score": [g, far, 1], "ended": True, "seed": i}
    assert read([reply(0, i) for i in range(30)]).startswith("passed")
    assert read([reply(4 * 384 * 8, i) for i in range(30)]).startswith("not passed")
    assert read([reply(4 * 384 * 4, i) for i in range(30)]).startswith("passed")
    assert read([reply(0, i) for i in range(29)]).startswith("no verdict")
    assert read([reply(0, 0) for i in range(30)]).startswith("no verdict")
    assert read([reply(0, i) for i in range(29)] + [reply(0, 30) | {"score": None}]).startswith("incomplete")
    print("selftest passed")


def against(road, cases=2000):
    """Groups of distinct prompts and seeds, complete and without empty replies, so that only the sums decide."""
    pick, groups, texts = random.Random(7), [], []
    for _ in range(cases):
        weights = pick.choice([[9, 9, 9, 3, 1, 0, 0], [0, 30, 30, 9, 9, 2, 0], [0, 9, 9, 9, 9, 3, 0.1], [0, 5, 5, 5, 5, 5, 1], [0, 1, 1, 1, 9, 1, 0]])
        lengths, rows = pick.choice([[70], [300, 64], [200], [100, 900], [63], [1100, 900]]), []
        for i in range(pick.choice([29, 30, 33, 60, 100])):
            n, step, far = pick.choice(lengths), pick.choices([0, 4, 8, 16, 32, 64, 2816], weights)[0], pick.random() < 0.7
            score = [min(2816 * n, (n + SLACK) * step), int(far), int(pick.random() > 0.04)]
            rows.append({"n": n, "score": score, "ended": pick.random() < 0.9, "seed": f"{pick.getrandbits(256):064x}"})
        full = [
            {"prompt": [i], "reply": [0] * r["n"], "seed": r["seed"], "temperature": 256, "limit": r["n"] + 5 * r["ended"], "cut": False}
            | {"ending": "finished" if r["ended"] else "cut at length", "state": "yes", "score": r["score"]}
            for i, r in enumerate(rows)
        ]
        groups.append(read(rows))
        texts.append(json.dumps({"salt": "00" * 16, "rows": full}) + "\n")
    with tempfile.NamedTemporaryFile("w") as file:
        file.write("".join(texts))
        file.flush()
        said = subprocess.run([road, file.name], check=True, capture_output=True, text=True).stdout.splitlines()
    # An alarm of FL2's counts as "not passed" here, since no fleet was measured at 179/256 that could carry one.
    theirs = [{"ALARM": "not passed"}.get(x := line.split("|")[0], x) for line in said]
    counts = Counter((ours.split(",")[0].split(" (")[0].split(":")[0], its.split(",")[0].split(":")[0]) for ours, its in zip(groups, theirs, strict=True))
    print(dict(counts))
    assert all(ours == its for ours, its in counts), "the readings differ"
    print(f"the same word as FL2's rule on {cases} groups")


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["selftest"]:
            selftest()
        case ["read", path]:
            print(read([json.loads(x) for x in open(path)]))
        case ["against", road]:
            against(road)
        case ["calibrate", path, *n]:
            given = np.load(path)
            print(json.dumps(calibrate(given["function"].astype(np.float64), given["engine"].astype(np.float64), *map(int, n)), indent=1))
        case _:
            sys.exit(__doc__)
