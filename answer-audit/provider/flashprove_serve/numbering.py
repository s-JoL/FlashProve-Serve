"""The vLLM pilot uses one reviewed DeepSeek tokenizer with the proof key's ID order."""

from hashlib import sha256
from pathlib import Path

PAIR = (2822, 3775)
TOKENIZER = "7d2e3d8f7aec4b3f7d8ef32d819adae213474f27087c534d18b324c0fd59a658"


def check_tokenizer(folder):
    if sha256((Path(folder) / "tokenizer.json").read_bytes()).hexdigest() != TOKENIZER:
        raise ValueError("Expected the numbered DeepSeek tokenizer " + TOKENIZER)


def check_settings(config):
    if (
        tuple(config["upstream"].get("swap", ())) != PAIR
        or "--numbered" not in config["audit"]["prove"]
    ):
        raise ValueError("This R1 pilot needs swap = [2822, 3775] and --numbered")
    check_tokenizer(config["model"]["folder"])
