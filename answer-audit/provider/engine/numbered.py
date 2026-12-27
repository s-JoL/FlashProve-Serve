"""A checkpoint's folder for the gateway and its clients, with the numbers that an FL2 key gives the tokens: python numbered.py CHECKPOINT SITE OUT

FL2's run/text.py lets the word "No" and token 3775 change places in a key of a model class, and the committed rows of the weights with them. Requests that hold
one of the two could not be proved while the service used the checkpoint's numbers. OUT has the checkpoint's small files as links, a tokenizer.json with the
two numbers changed, and numbers.json, which names them. The weights stay as they are: vLLM serves CHECKPOINT itself, with FL2_SWAP=A,B in its environment, and the gateway has [upstream] swap = [A, B].

It then reads texts by both tokenizers, and ends with an error unless the tokens are the same but for the two. It prints the two numbers.
"""

import json
import sys
from pathlib import Path

from tokenizers import Tokenizer

LARGE = ".safetensors", ".bin", ".pth", ".gguf"
TEXTS = "{0}", "{0}, they{1}. {0}\n{0}{1}", "I say: {1}.\n\n{0} one may{1} here; the tests{0}.", "不。{0} 与{1}", "Yes"


def make(checkpoint, site, out):
    a, b = json.loads((site / "text/chat.json").read_text())["moved"]
    document = json.loads((checkpoint / "tokenizer.json").read_text())
    added, vocabulary = {x["id"] for x in document["added_tokens"]}, document["model"]["vocab"]
    names = {token: piece for piece, token in vocabulary.items() if token in (a, b)}
    if added & {a, b} or len(names) != 2:
        sys.exit(f"tokens {a} and {b} are not two words of this vocabulary")
    vocabulary[names[a]], vocabulary[names[b]] = b, a
    out.mkdir(parents=True)
    for path in checkpoint.iterdir():
        if path.is_file() and path.suffix not in LARGE and not path.name.endswith(".index.json") and path.name != "tokenizer.json":
            (out / path.name).symlink_to(path.resolve())
    (out / "tokenizer.json").write_text(json.dumps(document, ensure_ascii=False, indent=2))
    ours, theirs = (Tokenizer.from_file(str(x / "tokenizer.json")) for x in (out, checkpoint))
    met, other, words = set(), {a: b, b: a}, [theirs.decode([x]) for x in (a, b)]
    for text in (x.format(*pair) for x in TEXTS for pair in (words, words[::-1])):
        tokens = theirs.encode(text, add_special_tokens=False).ids
        assert ours.encode(text, add_special_tokens=False).ids == [other.get(x, x) for x in tokens], text
        assert ours.decode([other.get(x, x) for x in tokens]) == theirs.decode(tokens), text
        met |= {*tokens} & {a, b}
    assert met == {a, b}, "the texts above don't hold both words"
    (out / "numbers.json").write_text(json.dumps({"swap": [a, b]}) + "\n")  # so that a gateway with another [upstream] swap doesn't start
    return a, b


if __name__ == "__main__":
    print("{},{}".format(*make(*map(Path, sys.argv[1:]))))
