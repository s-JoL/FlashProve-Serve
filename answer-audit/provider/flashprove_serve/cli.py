"""Single-account integration for a prepared vLLM and FlashProve 2 site."""

import argparse
import runpy
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        choices=[
            "preflight",
            "configure",
            "start",
            "client",
            "query",
            "export",
            "dialogue",
        ],
    )
    parser.add_argument("options", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command
    sys.argv = ["flashprove-serve " + command, *args.options]
    if command in ("preflight", "configure", "start"):
        from . import provider

        sys.argv.insert(1, "serve" if command == "start" else command)
        provider.main()
    else:
        module = {
            "client": "serve",
            "query": "sample",
            "export": "evidence",
            "dialogue": "dialogue",
        }[command]
        runpy.run_module("flashprove_serve." + module, run_name="__main__")
