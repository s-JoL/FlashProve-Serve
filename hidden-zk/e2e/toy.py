"""A toy key of FlashProve 2 with a real vocabulary, made with FL2's own modules and none of its files changed.

    python toy.py plan FL2 KEY SETTINGS.json [TOKENIZER.json]     plans and commits once; every batch reuses KEY

The model is FL2's made-up integer transformer (tests/ints.py) with its residual branches at zero, so its output depends on
the current token alone. The embedding has an orthogonal sign pattern for each token that the script names as a context, and the head
gives that token's successor a logit far above all noise. So the toy says the script's text by its own choice, at any temperature,
and after a token without a successor all logits are nearly equal: it then draws noise.

SETTINGS has the sizes, start and stop token, and the script: "texts" for the tokenizer, or "chains" of token numbers.
"""

import json
import os
import shutil
import sys
import time
from pathlib import Path

DEFAULTS = {"positions": 128, "slots": 2, "cards": 2, "layers": 2, "width": 128, "vocabulary": 128256, "start": 128000, "stop": 128001, "chains": [], "forbidden_sys": [], "forbidden_think": []}
LOUD = 7680  # of a head's line, over the width; the successor's logit is then some 20 nats above all others at width 128, 40 from 256 on


def fl2(home):
    """FL2's modules find each other from its root and tests."""
    home = Path(home).resolve()
    sys.path[:0] = [str(home), str(home / "tests")]
    os.chdir(home)
    os.environ.setdefault("OMP_NUM_THREADS", str(min(16, os.cpu_count())))
    return home


def tokenizer(path):
    from tokenizers import Tokenizer

    t = Tokenizer.from_file(str(path))
    return t.compile() if hasattr(t, "compile") else t  # from version 1 on


def patterns(width, count):
    """Rows of +1 and -1 that are orthogonal to each other."""
    import numpy as np

    h = np.ones((1, 1), np.int64)
    while len(h) < width:
        h = np.block([[h, h], [h, -h]])
    assert count < len(h) == width, "the width must be a power of 2 above the number of the script's contexts"
    return h[1 : count + 1]


def successors(chains):
    after = {}
    for chain in chains:
        for a, b in zip(chain, chain[1:]):
            assert after.setdefault(a, b) == b, f"token {a} has two successors, {after[a]} and {b}"
    return after


def write_weights(folder, s, row):
    import ints
    import numpy as np
    from functions.ends.rules import lines_for
    from functions.ints.settings import save, stream_code, weight_digits

    settings = ints.made_up_settings(ints.SIZES["small"][0] | {"width": s["width"]}, s["layers"])
    lines = lines_for(s["vocabulary"])
    settings["words"] = {"vocabulary": s["vocabulary"], "lines": lines, "start": s["start"], "stops": [s["stop"]]}
    ints.write_weights(folder, settings, s["cards"] * s["slots"], s["positions"])
    width = settings["shape"]["width"]
    for path in folder.glob("layer*/*"):
        if path.name.removeprefix("routed_") in ("o", "down"):
            path.write_bytes(bytes(path.stat().st_size))

    after, draw = successors(s["chains"]), np.random.default_rng(1)
    signs = patterns(width, len(after))
    embedding = 1000 * draw.choice(np.array([-1, 1], np.int16), (lines, width))
    head = np.zeros((lines, width), np.int16)
    for line, (a, b) in zip(signs, after.items()):
        embedding[a] = 1000 * line
        head[b] += (min(LOUD // width, 31) * line).astype(np.int16)
    assert abs(head).max() < 32, "too many contexts share a successor"
    save(folder / "embedding/lines", embedding, weight_digits("embedding", settings))
    assert stream_code(settings) is ints.CODES["TWO"], "another code"
    save(folder / "head/lines", np.concatenate([4 * head, -head], 1), weight_digits("head", settings))
    question = [3, 1, 4]
    probes = ints.random.integers(-99, 99, (len(settings["layers"]) + 1, 1, width))
    ints.safeguard.write(folder, probes, [0], [1], question, ints.safeguard.made_up(lines))


def model_of(s, row):
    return dict(function="ints", cards=s["cards"], slots=s["slots"], positions=s["positions"], safeguard=row.GUARD)


def plan(home, key, s):
    home, key = Path(home).resolve(), Path(key).resolve()
    key.mkdir(mode=0o700, parents=True, exist_ok=True)
    (key / ".scratch").touch()  # FL2's programs may replace files below it, and no others.
    if "texts" in s:
        t = tokenizer(s["tokenizer"])
        s["chains"] = [t.encode(text, add_special_tokens=False).ids for text in s["texts"]]
        # As in the model's profile: a hidden system prompt has no control token, and a hidden thought neither its end nor the reply's.
        s["forbidden_sys"] = sorted(x["id"] for x in json.loads(Path(s["tokenizer"]).read_text())["added_tokens"])
        s["forbidden_think"] = sorted({s["stop"], t.token_to_id("</think>")})
    fl2(home)
    import kit
    import row

    (key / "toy.json").write_text(json.dumps(s, indent=1) + "\n")
    done, clock = key / "times.json", time.time()
    times = json.loads(done.read_text()) if done.exists() else {}

    def lap(name):
        nonlocal clock
        times[name], clock = round(time.time() - clock, 1), time.time()
        print(name, times[name], "s", flush=True)
        done.write_text(json.dumps(times) + "\n")

    row.TOYS["serve"] = (model_of(s, row), row.SMALL | {"slopes": 2**12}, "ints")
    weights, out = key / "weights", key / "plan"
    if not (weights / "safeguard/steps").exists():
        write_weights(weights, s, row)
        lap("weights")
    if not (out / "record").exists():
        model = {"settings": weights} | kit.laid(row.TOYS["serve"][0], out)
        kit.plan(model, out, lambda name, at: row.planner(model, name, at, row.TOYS["serve"][1], True))
        row.lay(out, weights, weights / "requests")
        lap("plan")
    (replay := out / "0/replay").mkdir(exist_ok=True)
    options = ["--test-keys", "--model", "functions/ints/model.py", "--replay", replay]
    if not (key / "kit").exists():
        row.commit(out, "0", out / "0/cpu", *options, prover="cpu/prove")
        lap("commit and one-time proofs")
        (keep := key / "keep").mkdir(exist_ok=True)
        for path in *(out / "0/cpu/public").glob("*.names"), *(out / "0/cpu").glob("*index.seal"):
            shutil.copy(path, keep)
        for stack in row.one_time(out, "0"):
            shutil.copy(out / f"0/{stack}.cpu.proof", keep / f"{stack}.proof")
        kit.make(out, keep, key / "kit")
        [path.unlink() for path in keep.glob("*.seal")]  # Only the kit's maker reads them.
        ids = {path.stem: path.read_bytes().hex() for path in (out / "0/cpu/public").glob("*.id")}
        (key / "ids.json").write_text(json.dumps(ids) + "\n")
        lap("kit")


if __name__ == "__main__":
    if len(sys.argv) not in (5, 6) or sys.argv[1] != "plan":
        sys.exit(__doc__)
    given = json.loads(Path(sys.argv[4]).read_text()) | {"tokenizer": os.path.abspath(x) for x in sys.argv[5:]}
    plan(sys.argv[2], sys.argv[3], DEFAULTS | given)
