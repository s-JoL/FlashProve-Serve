"""The command line against the tiny provider, with this folder's fake verifiers."""

import csv
import json
import shutil
import sys

import httpx
import pytest

from conftest import HERE
from fl2serve_client import cli
from fl2serve_client.receipt import USAGE
from provider import TOY, move_one

FAKE_TOOLS = ["--fl2-verifier", f"{sys.executable} -B {HERE / 'fake_fl2_verifier.py'}", "--fl2hz", f"{sys.executable} -B {HERE / 'fake_fl2hz.py'}"]


@pytest.fixture
def shell(world, capsys, monkeypatch):
    w = world()
    plain = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **options: plain(**options | {"transport": w.provider.transport()}))
    monkeypatch.setattr(httpx, "get", lambda url, **_: httpx.Response(200, content=(w.provider.profile.folder / "profile.json").read_bytes(), request=httpx.Request("GET", url)))

    def run(*words):
        code = cli.main([str(word) for word in words])
        return code, json.loads(capsys.readouterr().out)

    pinned = w.root / "pinned"
    code, said = run("pin", "--url", "http://p.test", "--model", TOY, "--fl2-key", w.provider.profile.fl2_key_folder, pinned)
    assert code == 0 and said["profile_sha256"] == w.provider.profile.sha256
    w.common = ["--profile", pinned, "--records", w.root / "cli-records"]
    return w, run


def invoice(path, usages, change=lambda rows: rows):
    with open(path, "w", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["req_id", *USAGE])
        writer.writerows(change([[req_id, *(usage[name] for name in USAGE)] for req_id, usage in usages.items()]))
    return path


def test_the_whole_way(shell):
    w, run = shell
    url, usages = ["--url", "http://p.test"], {}
    for question in ("Where is my refund", "Where"):
        code, said = run("chat", *url, *w.common, "--max-tokens", 48, question)
        assert code == 0 and said["verdict"] == "VERIFIED" and said["usage"]["hidden_reasoning"] == 48
        usages[said["req_id"]] = said["usage"]
    code, said = run("choose", *w.common, "--rate", 0.05, "--cheated", 0.5)
    assert code == 0 and said["requests"] == 2 and 0 < said["chance_to_draw_a_bad_request"]["50.0% of tokens bad"] < 0.05
    audited, other = usages
    code, said = run("audit", *url, *w.common, *FAKE_TOOLS, "--wait", 1, audited)
    assert code == 0 and said["requests"][audited]["verdict"] == "VERIFIED"

    code, said = run("bill", *w.common, invoice(w.root / "bill.csv", usages))
    assert said["match_status"] == "MIXED"
    assert code == 0 and {x["req_id"]: x["evidence"] for x in said["findings"]} == {audited: "proof", other: "receipt"}
    code, said = run("bill", *w.common, invoice(w.root / "short.csv", usages, lambda rows: rows[1:]))
    assert code == 2 and said["verdict"] == "FAULT_OR_UNSETTLED"

    def move(rows):
        rows[0][3], rows[0][4] = rows[0][3] - 1, rows[0][4] + 1
        return rows

    code, said = run("bill", *w.common, invoice(w.root / "moved.csv", usages, move))
    assert code == 1 and {x["req_id"]: x.get("reason") for x in said["findings"]} == {audited: "tokens_moved_between_fields", other: None}


def test_a_false_receipt_and_a_lost_one(shell):
    w, run = shell
    w.provider.twist = move_one
    code, said = run("chat", "--url", "http://p.test", *w.common, "--max-tokens", 48, "Where")
    assert code == 1 and said["verdict"] == "REJECTED"
    assert run("check", "--profile", w.root / "pinned", said["record"])[0] == 1
    w.provider.twist, w.provider.twist_stream = None, lambda raw: raw[:200]
    assert run("chat", "--url", "http://p.test", *w.common, "--max-tokens", 48, "Where")[0] == 2


def test_wrong_pins_are_no_verdict(shell):
    w, run = shell
    code, said = run("check", "--profile", w.root / "pinned", "--profile-sha256", "ab" * 32, w.root)
    assert code == 2 and said["verdict"] == "FAULT_OR_UNSETTLED"
    shutil.copytree(TOY, w.root / "model")
    (w.root / "model/tokenizer.json").write_text((TOY / "tokenizer.json").read_text() + " ")
    assert run("pin", "--url", "http://p.test", "--model", w.root / "model", w.root / "pinned2")[0] == 2
