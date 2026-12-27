"""Configure and check a private, single-tenant v2 gateway for an existing vLLM.

This does not start or stop vLLM. Run on the proof host, with a dedicated private
loopback port for inference (local or SSH forward). Keep the two GPU pools separate.
"""

import argparse
import hashlib
import json
import os
import re
import secrets
import sys
import tomllib
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from .numbering import PAIR, check_settings


def origin(url):
    parsed = urlsplit(url)
    if (
        parsed.username
        or parsed.password
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
        or parsed.scheme != "http"
        or parsed.hostname != "127.0.0.1"
        or not parsed.port
    ):
        raise ValueError("Forward the private model endpoint to http://127.0.0.1:PORT")
    return url.rstrip("/")


def preflight(url, model, api_key=""):
    """Probe only public test tokens, outside the billed gateway path."""
    from fl2_noise.reference import noise

    prompt = [128000, 128011, *range(1000, 1040), 128012, 128013, 198]
    seed = bytes(range(32))

    def ask(temp):
        request = {
            "model": model,
            "prompt": prompt,
            "max_tokens": 32,
            "temperature": 0,
            "return_token_ids": True,
            "logprobs": 20,
            "return_tokens_as_token_ids": True,
            "vllm_xargs": {
                "fl2_seed": seed.hex(),
                "fl2_temperature256": temp,
                "fl2_swap": ",".join(map(str, PAIR)),
            },
        }
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = "Bearer " + api_key
        call = urllib.request.Request(
            origin(url) + "/v1/completions", json.dumps(request).encode(), headers
        )
        with urllib.request.build_opener(
            urllib.request.ProxyHandler({}), NoRedirect()
        ).open(call, timeout=90) as answer:
            return json.load(answer)["choices"][0]

    # Verify the FL2-specific parameter path before trusting sampled output.
    try:
        ask(321)
    except urllib.error.HTTPError as err:
        if err.code != 400 or b"fl2" not in err.read(8192).lower():
            raise ValueError("The server did not recognize the FL2 sampler") from None
    else:
        raise ValueError("Sampler is missing or did not enforce the temperature limit")
    choice = ask(179)
    ids = choice["token_ids"]
    rows = choice["logprobs"]["top_logprobs"]
    changed = 0
    if len(ids) < 10 or len(ids) != len(rows):
        raise ValueError("Incomplete token/logprob response")
    for i, (token, row) in enumerate(zip(ids, rows, strict=True)):
        extra = noise(seed, len(prompt) + i - 1, 128256, 179)
        extra[list(PAIR)] = extra[list(reversed(PAIR))]
        lp = {int(k.removeprefix("token_id:")): v for k, v in row.items()}
        score = {k: 1024 * v + int(extra[k]) for k, v in lp.items()}
        if token not in score or score[token] <= max(score.values()) - 1.01:
            raise ValueError("Unexpected sampling behavior")
        changed += int(token != max(lp, key=lp.get))
    if not changed:
        raise ValueError("No non-greedy choice observed")
    return {
        "sampled_tokens": len(ids),
        "non_greedy": changed,
        "invalid_temperature_refused": True,
    }


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def configure(source, dest, endpoint, lock, model, token_file, port, nested=None):
    """Create a sibling of a fresh live.sh config. Never import private canary locks."""
    text = source.read_text()
    old = tomllib.loads(text)
    if source.parent.resolve() != dest.parent.resolve() or source == dest:
        raise ValueError("Create a new sibling of the operator template")
    if not 1024 <= port <= 65535:
        raise ValueError("Invalid gateway port")
    limit = old["model"]["max_context"]
    if old["profile"]["fl2"]["toy"] is not False or limit not in (996, 8162):
        raise ValueError("Expected a real R1 template for 996 or 8162 tokens")
    if nested is not None and (limit != 8162 or not nested.is_file()):
        raise ValueError("A chat requires the 8162-token template and hide_nested.sh")
    check_settings(old)
    proof = old["audit"]["prove"]
    if [proof[i + 1] for i, x in enumerate(proof) if x == "--lock"] != [str(lock.with_name("ram.lock")), str(lock)] or not lock.parent.is_dir():
        raise ValueError("Expected the shared prover GPU lock in the site config")
    hide = old["audit"]["hide"]
    if hide[0:2] != ["flock", str(lock.with_name("ram.lock"))]:
        raise ValueError("Expected the shared host RAM lock")
    if "--lock" not in hide:
        hide[hide.index("{input}") : hide.index("{input}")] = ["--lock", str(lock)]
    if hide[hide.index("--lock") + 1] != str(lock):
        raise ValueError("Unexpected GPU lock for HiddenZK")
    if not token_file.is_file():
        with os.fdopen(
            os.open(token_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w"
        ) as f:
            f.write(secrets.token_hex(32) + "\n")
    token = token_file.read_text().strip()
    if token_file.stat().st_mode & 0o077 or len(token) < 32:
        raise ValueError("Use a private gateway credential")
    digest = hashlib.sha256(token.encode()).hexdigest()
    settings = {
        "url": origin(endpoint),
        "model": model,
        "port": port,
        "hide": hide,
        "retention_s": 86400,
        "bundle_s": 86400,
        "attempts": 2,
        "burst_tokens": 8192 if limit == 996 else 32768,
    }
    for name, value in settings.items():
        text, n = re.subn(
            r"^" + name + r" = .*?$",
            lambda _, name=name, value=value: name + " = " + json.dumps(value),
            text,
            flags=re.MULTILINE,
        )
        if n != 1:
            raise ValueError("Use the matching engine/live template for " + name)
    capacity = (
        "batch_requests = 16\n"
        if limit == 996
        else "batch_requests = 2\nround_batches = 1\nslot_tokens = 8192\ntimeout_s = 21600\n"
    )
    if nested is not None:
        command = [
            "flock",
            str(lock.with_name("ram.lock")),
            "bash",
            str(nested.resolve()),
            "{input}",
            "{proof}",
            "{program_key}",
        ]
        capacity += "hide_nested = " + json.dumps(command) + "\n"
        key = "0x00420475f31785ac5a89aa5190f5ac90b2327357438615a531e39c9a2f18a385"
        text = text.replace(
            "\nprogram_key = ", f'\nnested_program_key = "{key}"\nprogram_key = '
        )
    text = text.replace("[audit]\n", "[audit]\n" + capacity)
    if credential := os.getenv("VLLM_API_KEY"):
        text = text.replace(
            "[upstream]\n", "[upstream]\napi_key = " + json.dumps(credential) + "\n"
        )
    text += "\n[access]\nclients = { pilot = " + json.dumps(digest) + " }\n"
    checked = tomllib.loads(text)
    if (
        checked["server"].get("host", "127.0.0.1") != "127.0.0.1"
        or not checked["audit"]["check"]
    ):
        raise ValueError("Expected a private gateway with proof checking")
    from fl2serve.config import parse

    parse(checked, dest.parent)
    if (
        nested is not None
        and checked["profile"]["hidden_zk"]["nested_program_key"] != key
    ):
        raise ValueError("Missing nested program pin")
    with os.fdopen(
        os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w"
    ) as file:
        file.write(text)


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=("configure", "preflight", "serve"))
    p.add_argument("--config", type=Path)
    p.add_argument("--template", type=Path)
    p.add_argument("--lock", type=Path)
    p.add_argument("--nested", type=Path, help="8K chat only, path to hide_nested.sh")
    p.add_argument("--vllm", default="http://127.0.0.1:8000")
    p.add_argument("--model", default="ds-r1-8b")
    p.add_argument("--port", type=int, default=8122)
    args = p.parse_args()
    if args.command == "preflight":
        print(
            json.dumps(preflight(args.vllm, args.model, os.getenv("VLLM_API_KEY", "")))
        )
        return
    if not args.config:
        p.error("--config is required")
    if args.command == "configure":
        if not args.template or not args.lock:
            p.error("provide --template and --lock")
        configure(
            args.template,
            args.config,
            args.vllm,
            args.lock,
            args.model,
            args.config.with_name("gateway.token"),
            args.port,
            args.nested,
        )
        return
    cfg = tomllib.loads(args.config.read_text())
    check_settings(cfg)
    upstream = cfg["upstream"]
    print(
        json.dumps(
            preflight(upstream["url"], upstream["model"], upstream.get("api_key", ""))
        ),
        flush=True,
    )
    os.execv(
        sys.executable, [sys.executable, "-m", "fl2serve", "serve", str(args.config)]
    )


if __name__ == "__main__":
    main()
