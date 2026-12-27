"""One audit round through the services, from the client's requests to its verdicts and its bill.

    python audit_round.py serve    WORK SETUP.json     toy_vllm.py and the gateway with its audit pool, until this is stopped
    python audit_round.py ask      WORK SETUP.json     pins the profile and sends REQUESTS with the client's SDK
    python audit_round.py audit    WORK SETUP.json     draws 5% by tokens, challenges, shows an audit that comes too early, waits, verifies
    python audit_round.py bill     WORK SETUP.json     a true invoice, two false ones, and bundles that were cut
    python audit_round.py flagship WORK OUT            lays out OUT/{profile,record,bundle}, and the toy provider's receipt key beside OUT

SETUP.json has the absolute paths model, key (toy.py's KEY: toy.json, ids.json, kit/), verifier (FL2's, with patch 0002), fl2hz, and the
commands prove and hide of the gateway's [audit]. It may have port, and requests as [question, limit, temperature] in place of the 40 here:
then all are challenged by name, and nothing is drawn. The gateway takes port, the toy the one below it.
Every client step runs `fl2serve` as a customer would. WORK/round.json collects what they said.
"""

import csv
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PATHS = [str(ROOT / "client"), str(ROOT / "gateway")]
sys.path[:0] = [str(HERE), *PATHS]
from closure import SYSTEM, fixed_key

TOKEN = "toy-customer"
FLAGSHIP = "Why is the sky blue?", 48, 0.7
QUESTIONS = [
    "Why is the daytime sky blue?", "What colour is the sky, and why?", "Explain Rayleigh scattering.", "Why are sunsets not blue?",
    "Does the sky look blue from space?", "Is violet light scattered more than blue?", "Who explained the blue sky?", "Why do I see blue overhead?",
]  # fmt: skip
LIMITS = 16, 32, 80, 48, 80
RATE = 0.05
FIELDS = "prompt_public", "hidden_system", "hidden_reasoning", "visible", "cached", "total"

CONFIG = """
[server]
port = {port}
state = "state"

[upstream]
url = "http://127.0.0.1:{upstream}"
model = "toy"

[model]
id = "fl2-toy-deepseek"
name = "toy"
folder = {model}
max_context = {context}
default_max_tokens = 80

[hidden_system]
active = "acme-1"
versions = {{ acme-1 = "system.txt" }}

[audit]
rate = {rate}
burst_tokens = 400
linger_s = 20
batch_requests = 4
timeout_s = 21600
prove = {prove}
hide = {hide}
check = [{fl2hz}, "verify", "{{proof}}", "--public-values", "{{public_values}}", "--program-key", "{{program_key}}"]

[profile]
temperatures = [0, 179, 256]
fl2 = {fl2}

[profile.hidden_zk]
program_key = {program}
"""


def port_of(setup):
    return setup.get("port", 8131)


def url_of(setup):
    return f"http://127.0.0.1:{port_of(setup)}"


def toml(value):
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{key} = {toml(x)}" for key, x in value.items()) + " }"
    return json.dumps(value)


def note(work, **facts):
    path = work / "round.json"
    known = json.loads(path.read_text()) if path.exists() else {}
    path.write_text(json.dumps(known | facts, indent=1) + "\n")


def environment():
    return os.environ | {"PYTHONPATH": os.pathsep.join(PATHS), "FL2SERVE_API_KEY": TOKEN}


def fl2serve(*words, **more):
    """The customer's command line."""
    return subprocess.Popen([sys.executable, "-m", "fl2serve_client.cli", *map(str, words)], stdout=subprocess.PIPE, text=True, env=environment(), **more)


def answer(process):
    said = process.communicate()[0]
    return json.loads(said), process.returncode


def serve(work, setup):
    work.mkdir(mode=0o700, parents=True, exist_ok=True)
    key = Path(setup["key"])
    settings = json.loads((key / "toy.json").read_text())
    (work / "system.txt").write_text(SYSTEM)
    values = {name: toml(setup[name]) for name in ("model", "prove", "hide", "fl2hz")}
    program = json.loads((HERE.parent / "PINS.json").read_text())["program_key"]
    # Three positions of the key go to the closing rows, as in closure.py.
    values |= {"port": port_of(setup), "upstream": port_of(setup) - 1}
    config = CONFIG.format(**values, context=settings["positions"] - 3, rate=RATE, fl2=toml(fixed_key(key)), program=toml(program))
    (work / "gateway.toml").write_text(config)
    words = [HERE / "toy_vllm.py", key / "toy.json", "--port", port_of(setup) - 1], ["-m", "fl2serve", "serve", work / "gateway.toml"]
    with open(work / "services.log", "a") as log:
        running = [subprocess.Popen([sys.executable, *map(str, x)], stdout=log, stderr=log, env=environment()) for x in words]
        signal.signal(signal.SIGTERM, lambda *_: sys.exit())
        try:
            while all(x.poll() is None for x in running):
                time.sleep(1)
        finally:
            [x.terminate() for x in running]


def ask(work, setup):
    import httpx
    from fl2serve_client import Client

    pinned, records, url = work / "pinned", work / "records", url_of(setup)
    digest = httpx.get(url + "/v1/fp/profile").headers["x-fp-profile-sha256"]
    told, code = answer(fl2serve("pin", "--url", url, "--model", setup["model"], "--fl2-key", Path(setup["key"]) / "kit", "--sha256", digest, pinned))
    assert code == 0, told
    asked, start = [], time.time()
    wanted = [(QUESTIONS[i % len(QUESTIONS)], LIMITS[i % len(LIMITS)], (0, 0.7)[i % 3 > 0]) for i in range(39)]
    wanted.insert(17, FLAGSHIP)
    with Client(url, pinned, records, TOKEN) as client:
        for text, limit, temperature in setup.get("requests", wanted):
            stream = client.chat.completions.create(messages=[{"role": "user", "content": text}], stream=True, max_tokens=limit, temperature=temperature)
            said = "".join(x.choices[0].delta.content or "" for x in stream if x.choices)
            receipt = stream.stage1.receipt
            asked.append({"req_id": receipt["req_id"], "verdict": str(stream.report.verdict), "record": stream.record.folder.name, "text": len(said)})
            asked[-1] |= {"usage": receipt["usage"], "finish_reason": receipt["finish_reason"], "temperature_256ths": receipt["temperature"]}
            if (text, limit, temperature) == FLAGSHIP:
                note(work, flagship=receipt["req_id"], flagship_record=stream.record.folder.name)
    assert {x["verdict"] for x in asked} == {"VERIFIED"}, asked
    note(work, profile_sha256=digest, stage1=asked, asked_seconds=round(time.time() - start, 2))
    print(len(asked), "requests, all receipts VERIFIED,", sum(x["usage"]["total"] for x in asked), "tokens")


def audit(work, setup):
    known = json.loads((work / "round.json").read_text())
    profile = "--profile", work / "pinned", "--records", work / "records"
    tools = "--fl2-verifier", setup["verifier"], "--fl2hz", setup["fl2hz"]
    if "requests" in setup:
        known["choice"] = {"chosen": [x["req_id"] for x in known["stage1"]]}
    if "choice" not in known:  # One draw, and it stands.
        choice, code = answer(fl2serve("choose", *profile, "--rate", str(RATE)))
        assert code == 0, choice
        note(work, choice=choice, flagship_was_drawn=known["flagship"] in choice["chosen"])
        known = json.loads((work / "round.json").read_text())
    drawn, begun = known["choice"]["chosen"], time.time()
    groups = {"challenged by name" if "requests" in setup else "drawn": drawn} if drawn else {}
    if known["flagship"] not in drawn:
        groups["flagship, challenged by name"] = [known["flagship"]]
    asked = lambda ids, wait: fl2serve("audit", "--url", url_of(setup), *profile, *tools, "--wait", str(wait), *ids)
    early, code = answer(asked(next(reversed(groups.values())), 0))
    note(work, too_early={"exit_code": code, "answer": early})
    print("before the proof is there:", code, early["verdict"], early["reasons"], flush=True)
    waiting = {name: asked(ids, 6 * 3600) for name, ids in groups.items()}
    audits = {name: dict(zip(("answer", "exit_code"), answer(process))) for name, process in waiting.items()}
    note(work, audits=audits, audit_seconds=round(time.time() - begun, 1), audited_utc=time.strftime("%FT%TZ", time.gmtime()))
    for name, x in audits.items():
        verdicts = {req_id: report["verdict"] for req_id, report in x["answer"].get("requests", {}).items()}
        print(name, x["exit_code"], verdicts or x["answer"], flush=True)


def bill(work, setup):
    known = json.loads((work / "round.json").read_text())
    rows = [{"req_id": x["req_id"]} | x["usage"] for x in known["stage1"]]
    at = next(i for i, x in enumerate(rows) if x["req_id"] == known["flagship"])
    moved, more = ([dict(x) for x in rows] for _ in range(2))
    moved[at] |= {"hidden_reasoning": rows[at]["hidden_reasoning"] - 1, "visible": rows[at]["visible"] + 1}
    more[at] |= {"hidden_reasoning": rows[at]["hidden_reasoning"] + 1, "total": rows[at]["total"] + 1}
    bills = {}
    for name, lines in {"true": rows, "one hidden token moved to visible": moved, "one more hidden token": more}.items():
        path = work / f"invoice-{len(bills)}.csv"
        with open(path, "w", newline="") as file:
            writer = csv.DictWriter(file, ("req_id", *FIELDS))
            writer.writeheader()
            writer.writerows(lines)
        said, code = answer(fl2serve("bill", "--profile", work / "pinned", "--records", work / "records", path))
        found = [x for x in said["findings"] if x["verdict"] != "VERIFIED"]
        by_proof = sum(x["evidence"] == "proof" for x in said["findings"])
        bills[name] = {"exit_code": code, "verdict": said["verdict"], "billed": said["billed"], "signed": said["signed"], "rows": said["rows"]}
        bills[name] |= {"rows with a proof behind them": by_proof, "findings": found}
        print(name, code, said["verdict"], found)
    note(work, bills=bills)

    record = work / "records" / known["flagship_record"]
    whole, cuts = next(x for x in (record / "audit").iterdir() if x.is_dir()), {}
    short = lambda folder: (folder / "hidden.plonk").write_bytes((whole / "hidden.plonk").read_bytes()[:500])
    for name, cut in {"hidden.plonk cut to 500 bytes": short, "hidden.plonk missing": lambda folder: (folder / "hidden.plonk").unlink()}.items():
        folder = work / "cut"
        shutil.rmtree(folder, ignore_errors=True)
        cut(Path(shutil.copytree(whole, folder)))
        said, code = answer(fl2serve("verify", "--profile", work / "pinned", "--fl2-verifier", setup["verifier"], "--fl2hz", setup["fl2hz"], record, folder))
        failed = next(x for x in said["checks"] if x["status"] != "passed")
        cuts[name] = {"exit_code": code, "verdict": said["verdict"], "reason": failed["reason"], "detail": failed["detail"]}
        print(name, code, said["verdict"], failed["reason"])
    note(work, cut_bundles=cuts)


def flagship(work, out):
    known = json.loads((work / "round.json").read_text())
    record = work / "records" / known["flagship_record"]
    bundle = next(x for x in (record / "audit").iterdir() if x.is_dir())
    assert json.loads(bundle.with_name(bundle.name + ".report.json").read_text())["verdict"] == "VERIFIED"
    shutil.rmtree(out, ignore_errors=True)
    shutil.copytree(work / "pinned", out / "profile")
    shutil.copytree(record, out / "record", ignore=shutil.ignore_patterns("audit"))
    shutil.copytree(bundle, out / "bundle")
    shutil.copy(next((work / "state/keys").glob("*.pem")), out.parent / "receipt-key.pem")  # demo/build.py signs its false receipts with it


if __name__ == "__main__":
    steps = {step.__name__: step for step in (serve, ask, audit, bill, flagship)}
    if len(sys.argv) != 4 or sys.argv[1] not in steps:
        sys.exit(__doc__)
    work, other = Path(sys.argv[2]).resolve(), Path(sys.argv[3]).resolve()
    steps[sys.argv[1]](work, other if sys.argv[1] == "flagship" else json.loads(other.read_text()))
