"""Check the installation against the demo's public DeepSeek tokenizer and a mock vLLM."""

import json
import os
import subprocess
import sys
import threading
import tomllib
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from string import Template

import pytest
from fl2_noise.reference import noise
from flashprove_serve.numbering import check_settings, check_tokenizer
from flashprove_serve.provider import configure, preflight

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(
    "R1_CHECKPOINT" not in os.environ, reason="needs original R1 tokenizer"
)
def test_numbering(tmp_path):
    checkpoint = Path(os.environ["R1_CHECKPOINT"]).resolve()
    site = tmp_path / "site"
    (site / "text").mkdir(parents=True)
    (site / "text/chat.json").write_text('{"moved":[2822,3775]}')
    model = tmp_path / "model"
    result = subprocess.check_output(
        [sys.executable, ROOT / "engine/numbered.py", checkpoint, site, model]
    )
    assert result.strip() == b"2822,3775"
    check_tokenizer(model)
    with pytest.raises(ValueError):
        check_tokenizer(checkpoint)
    template = Template((ROOT / "engine/live/gateway.toml").read_text())
    text = template.substitute(
        PORT=8119,
        UPSTREAM=8010,
        SERVED="ds-r1-8b",
        FL2_SWAP="2822,3775",
        ID="demo",
        FOLDER=model,
        TOKENS=996,
        PY=sys.executable,
        HERE=ROOT / "engine/live",
        TREE=tmp_path,
        SITE=site,
        B=tmp_path,
        FL2PY=sys.executable,
        P=tmp_path,
        OUT=tmp_path,
        FL2HZ="fl2hz",
    )
    src, dest = tmp_path / "gateway.toml", tmp_path / "provider.toml"
    src.write_text(text + "\n[profile.fl2]\ntoy = false\n")
    (tmp_path / "locks").mkdir()
    configure(
        src,
        dest,
        "http://127.0.0.1:8000",
        tmp_path / "locks/gpu.lock",
        "ds-r1-8b",
        tmp_path / "gateway.token",
        8122,
    )
    cfg = tomllib.loads(dest.read_text())
    check_settings(cfg)
    assert (tmp_path / "gateway.token").stat().st_mode & 0o077 == 0
    assert dest.stat().st_mode & 0o077 == 0
    src.write_text(src.read_text().replace("max_context = 996", "max_context = 8162"))
    chat = tmp_path / "chat.toml"
    configure(
        src,
        chat,
        "http://127.0.0.1:8000",
        tmp_path / "locks/gpu.lock",
        "ds-r1-8b",
        tmp_path / "gateway.token",
        8125,
        ROOT / "engine/live/hide_nested.sh",
    )
    nested = tomllib.loads(chat.read_text())
    assert (
        nested["profile"]["hidden_zk"]["nested_program_key"]
        == json.loads((ROOT / "hidden-zk/nested/PINS.json").read_text())["program_key"]
    )
    assert (
        nested["audit"]["slot_tokens"] == 8192
        and nested["audit"]["burst_tokens"] == 32768
    )
    assert nested["audit"]["hide_nested"][:2] == [
        "flock",
        str(tmp_path / "locks/ram.lock"),
    ]
    for section, key, value in (
        ("upstream", "swap", []),
        ("audit", "prove", []),
        ("model", "folder", checkpoint),
    ):
        with pytest.raises(ValueError):
            check_settings({**cfg, section: {**cfg[section], key: value}})


def test_probe():
    class Probe(BaseHTTPRequestHandler):
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            x = request["vllm_xargs"]
            assert x["fl2_swap"] == "2822,3775"
            if x["fl2_temperature256"] > 320:
                self.send_error(400, "fl2_temperature256")
                return
            ids, rows = [], []
            for i in range(12):
                n = noise(
                    bytes.fromhex(x["fl2_seed"]),
                    len(request["prompt"]) + i - 1,
                    128256,
                    179,
                )
                ids.append(2822 if n[3775] > n[2822] else 3775)
                rows.append({"token_id:2822": -1, "token_id:3775": -0.9999})
            self.send_response(200)
            self.end_headers()
            self.wfile.write(
                json.dumps(
                    {
                        "choices": [
                            {"token_ids": ids, "logprobs": {"top_logprobs": rows}}
                        ]
                    }
                ).encode()
            )

    with HTTPServer(("127.0.0.1", 0), Probe) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            assert (
                preflight(f"http://127.0.0.1:{server.server_port}", "ds-r1-8b")[
                    "non_greedy"
                ]
                > 0
            )
        finally:
            server.shutdown()
            worker.join()
