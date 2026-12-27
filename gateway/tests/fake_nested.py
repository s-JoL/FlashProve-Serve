"""Stand-ins for the provers of a key that nests chats. The first stands for engine/prove_site.py with FL2's run/prove.py behind it, and hands
requests on as that script does. Turns lie on earlier ones as FL2's nest() lays them with the key "common", and each value is summed over the slot's
rows as they stand there. The guest is that of client/tests, which agrees with the Rust one.

    python fake_nested.py prove REQUESTS OUT       python fake_nested.py hide INPUT PROOF       (check: fake_provers.py)

With FAKE_NEST=all it passes over "common", as FL2's own nest() does.
"""

import json
import os
import sys
from pathlib import Path
from random import Random

from fake_provers import LAG, P, SPAN, WIDTH, h, text_of, tree, words
from fl2serve_client.scalar import noise

def apart(requests):
    """Mirror the site's grouping rule. Unrelated requests get distinct chat IDs."""
    return [{"chat": f"alone {i}"} | r for i, r in enumerate(requests)]

SPANS = 40  # of a slot


def nest(asked):
    """Trees of [request, its first span in the tree, how many spans it shares]. As in run/prove.py, requests without a chat are turns of one."""
    trees, latest = [], {}
    for r in asked:
        tokens, chat = len(r["prompt"] + r["reply"]), r.get("chat", 0)
        need, turns = -(-(tokens + LAG + 1) // SPAN), latest.get(chat, [])
        if turns:
            before, at, held = turns[-1]
            text = before["prompt"] + before["reply"]
            most = min(len(text) if os.environ.get("FAKE_NEST") == "all" else before.get("common", len(text)), len(r["prompt"]) - 1)
            shared = next((i for i in range(most) if text[i] != r["prompt"][i]), most) // SPAN
            at += -(-(len(before["prompt"] + before["reply"]) + LAG + 1) // SPAN) - held
            if shared and at + need - shared <= SPANS:
                turns.append([r, at, shared])
                continue
        assert need <= SPANS, "a request is longer than a slot"
        trees.append([[r, 0, 0]])
        latest[chat] = trees[-1]
    return trees


def value_of(r, score, mask, k, rh, rl, w, slot, depth, at, shared):
    """FL2's sum for the turn whose own spans begin at span `at` of its slot. slot has the tokens as they lie there, and depth each span's depth."""
    x, p, first = r["prompt"] + r["reply"], len(r["prompt"]), SPAN * (at - shared)
    n, seed, row = len(x), bytes.fromhex(r["seed"]), lambda i: rh[i // SPAN] * rl[i % SPAN]
    total = mask + k[0] * score[0] + k[1] * score[1] + (k[5] * score[2] * row(first + n - 2)) + k[7] * row(first + n - 2 + LAG)
    for d in range(shared):  # The ancestor at depth d is the last span ahead of this turn that lies so deep.
        ancestor = max(s for s in range(at) if depth[s] == d)
        total += sum(k[2] * row(SPAN * d + i) * slot[SPAN * ancestor + i] for i in range(SPAN))
    for t in range(SPAN * shared, n):
        after = x[t + 1] if t + 1 < n else 0
        total += row(first + t) * (k[2] * x[t] + k[3] * after)
        if p - 1 <= t <= n - 2:
            drawn = [noise(seed, t, v, r["temperature"]) for v in range(len(w))]
            total += row(first + t) * (k[4] + k[6] * sum(w[v] * (drawn[v] - drawn[after] + (v < after)) for v in range(len(w))))
    return total % P


def prove(requests, out):
    asked = apart([json.loads(line) for line in Path(requests).read_text().splitlines()])
    vocabulary, trees, draw = int(os.environ["FAKE_VOCABULARY"]), nest(asked), Random(str(asked))
    element, count, many = lambda: draw.randrange(P), SPANS * len(trees), lambda numbers: [x.to_bytes(16, "little").hex() for x in numbers]
    k, rh, rl = [element() for _ in range(8)], [element() for _ in range(SPANS)], [element() for _ in range(SPAN)]
    wh, wl = [element() for _ in range(-(-vocabulary // WIDTH))], [element() for _ in range(WIDTH)]
    w = [a * b % P for a in wh for b in wl][:vocabulary]
    leaves, values, depths, sealed = [draw.randbytes(32) for _ in range(count)], [element() for _ in range(count)], [], []
    for tree_, turns in enumerate(trees):
        slot, depth, ends = [0] * (SPAN * SPANS), [0] * SPANS, [at for _, at, _ in turns[1:]] + [SPANS]
        for (r, at, shared), end in zip(turns, ends):
            own = (r["prompt"] + r["reply"])[SPAN * shared :]
            slot[SPAN * at : SPAN * at + len(own)] = own
            depth[at:end] = range(shared, shared + end - at)
        for r, at, shared in turns:
            name, own, blind, read = draw.randbytes(32), draw.randbytes(40), draw.randbytes(40) + bytes(20), draw.randbytes(48)
            mask, score, number = element(), [0, 0, int(r["reply"][-1] in r["stops"])], SPANS * tree_ + at
            own += mask.to_bytes(16, "little")
            seal, lid = h(own + h(blind, 23) + text_of(r), 6), h(read, 24)
            leaves[number], values[number] = h(seal + name + lid, 22), value_of(r, score, mask, k, rh, rl, w, slot, depth, at, shared)
            sealed.append((r, number, name + lid + own + blind, score))
        depths += depth
    root, paths = tree(leaves)
    line = {
        "first": 0, "count": count, "rows": SPAN * SPANS, "vocabulary": vocabulary, "spans": SPANS, "depths": depths, "start": asked[0]["prompt"][0],
        "marked": True, "closing_lag": LAG, "listed": [2**42 - 1, 320], "k": many(k), "rh": many(rh), "rl": many(rl), "wh": many(wh), "wl": many(wl),
        "values": many(values),
    }  # fmt: skip
    out, export = Path(out), json.dumps({"program_sha256": "00" * 32, "batch_root": root.hex(), "count": count, "lines": [line]})
    (out / "keep").mkdir(parents=True)
    (out / "proof").write_text(export)  # All of it is public: the verifier computes it from a real proof.
    (out / "layout").write_bytes(bytes(depths))
    (out / "export.json").write_text(export)
    receipt = lambda number, seal: (b"\0" + words([number]) + seal + paths[number]).hex()
    fields = "prompt", "reply", "seed", "temperature"
    lines = [{key: r[key] for key in fields} | {"number": n, "score": score, "bits": 0, "receipt": receipt(n, seal)} for r, n, seal, score in sealed]
    (out / "receipts").write_text("".join(json.dumps(x) + "\n" for x in lines))


if __name__ == "__main__":
    command, *paths = sys.argv[1:]
    if command == "prove":
        prove(*paths)
    elif os.environ.get("FAKE_HIDE") == "fail":
        sys.exit("no GPU")
    else:
        sys.path.append(str(Path(__file__).resolve().parents[2] / "client/tests"))
        from fl2serve_client.wire import read_hzin
        from nested_provider import guest_2

        Path(paths[1]).write_bytes(guest_2(read_hzin(Path(paths[0]).read_bytes())).ljust(964, b"\0"))
