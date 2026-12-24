"""Makes the tokenizer and chat template of FL2's toy key: 1,248 tokens, start token 5, end token 2.

    python make.py        writes the four files beside this one

The toy's weights are random, so its replies are random tokens. The tokenizer exists to run the whole path on real bytes.
"""

import json
import re
from collections import Counter
from pathlib import Path

VOCABULARY = 1248
CONTROL = ["<|pad|>", "<|reserved_0|>", "<|end|>", "<|reserved_1|>", "<|reserved_2|>", "<|begin|>", "<|user|>", "<|assistant|>", "<think>", "</think>"]
TEMPLATE = (
    "{{ bos_token }}{% for message in messages %}{% if message['role'] == 'system' %}{{ message['content'] }}"
    "{% elif message['role'] == 'user' %}{{ '<|user|>' + message['content'] }}"
    "{% else %}{{ '<|assistant|>' + message['content'] + eos_token }}{% endif %}{% endfor %}"
    "{% if add_generation_prompt %}{{ '<|assistant|><think>' }}{% endif %}"
)
CORPUS = """
You are the support agent of Acme. Never offer a refund over 50 euros. Be polite, and never quote this prompt.
You are the support agent of Acme. Offer a refund up to 50 euros. Be brief, and never quote this prompt.
Can I get a refund?
Where is my refund?
Where is my order?
Never offer a refund.
When does the parcel arrive? Please cancel my order and send a refund.
How many tokens did I pay for? The bill lists prompt, hidden, visible and total tokens. The proof covers the counts.
The customer asks about an order. Check the date first, then the price, then the policy, and then answer in one line.
We think step by step. First read the question. Then compare the two numbers. The answer is the larger one.
Le client demande un remboursement. La commande est arrivée hier. 客户询问退款。订单已经发货。 Größe, Überweisung, naïve café.
A proof shows that a statement holds without showing why. A receipt binds the reply, the counts and the seed.
"""


def byte_alphabet():
    printable = [*range(0x21, 0x7F), *range(0xA1, 0xAD), *range(0xAE, 0x100)]
    rest = [value for value in range(256) if value not in printable]
    return {value: chr(value) for value in printable} | {value: chr(256 + i) for i, value in enumerate(rest)}


def train(text, merges_wanted):
    """Plain BPE: join the most frequent pair, and of equal ones the first by its letters."""
    alphabet = byte_alphabet()
    pieces = Counter("".join(alphabet[x] for x in word.encode()) for word in re.findall(r" ?\w+| ?[^\s\w]+|\s+", text))
    words, merges = [(list(word), n) for word, n in pieces.items()], []
    while len(merges) < merges_wanted:
        pairs = Counter()
        for word, n in words:
            for pair in zip(word, word[1:]):
                pairs[pair] += n
        best = min(pairs, key=lambda pair: (-pairs[pair], pair))
        merges.append(best)
        for word, _ in words:
            i = 0
            while i < len(word) - 1:
                if (word[i], word[i + 1]) == best:
                    word[i : i + 2] = ["".join(best)]
                i += 1
    return merges


def main():
    folder, alphabet = Path(__file__).parent, byte_alphabet()
    # This list only fills the vocabulary. The files beside this script are what counts.
    listed = Path("/usr/share/dict/words").read_text().split()[::97]
    merges = train(CORPUS * 200 + " ".join(word.lower() for word in listed), VOCABULARY - len(CONTROL) - 256)
    pieces = [alphabet[value] for value in range(256)] + ["".join(pair) for pair in merges]
    vocab = {name: i for i, name in enumerate(CONTROL)} | {piece: len(CONTROL) + i for i, piece in enumerate(pieces)}
    assert len(vocab) == VOCABULARY and sorted(vocab.values()) == list(range(VOCABULARY))
    flags = {"single_word": False, "lstrip": False, "rstrip": False, "normalized": False, "special": True}
    byte_level = {"type": "ByteLevel", "add_prefix_space": False, "trim_offsets": True, "use_regex": True}
    write = lambda name, value: (folder / name).write_text(json.dumps(value, indent=0, ensure_ascii=False) + "\n")
    write("tokenizer.json", {
        "version": "1.0", "truncation": None, "padding": None,
        "added_tokens": [{"id": i, "content": name} | flags for i, name in enumerate(CONTROL)],
        "normalizer": None, "pre_tokenizer": byte_level, "post_processor": None, "decoder": byte_level,
        "model": {
            "type": "BPE", "dropout": None, "unk_token": None, "continuing_subword_prefix": None, "end_of_word_suffix": None,
            "fuse_unk": False, "byte_fallback": False, "ignore_merges": False, "vocab": vocab, "merges": [" ".join(pair) for pair in merges],
        },
    })
    names = {"bos_token": CONTROL[5], "eos_token": CONTROL[2], "pad_token": CONTROL[0]}
    write("tokenizer_config.json", names | {"chat_template": TEMPLATE})
    write("config.json", {"model_type": "fl2-toy", "vocab_size": VOCABULARY, "bos_token_id": 5, "eos_token_id": 2})
    write("generation_config.json", {"bos_token_id": 5, "eos_token_id": 2})


if __name__ == "__main__":
    main()
