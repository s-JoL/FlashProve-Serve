"""Fills demo/data, and the modules in demo/js and demo/fl2.

    python build.py wasm                              copies fl2hz's module and loader from hidden-zk/verifier
    python build.py wasm --fl2 CHECKOUT --fl2-wasm F  also FL2's run.mjs, licence and notice, and its verifier F from patches/flashprove2/build_wasm.sh
    python build.py real AUDIT --receipt-key KEY.pem  data/ from one real audit, which must verify natively first
    python build.py final                             refuses drafts, and anything that differs from its source or its record
    python build.py measure                           `final`, then both tests, and their results in benchmarks/demo_browser.json

AUDIT has profile/ (as `fl2serve pin` made it), record/ (one request of the SDK) and bundle/ (its audit bundle). KEY.pem is the toy provider's
receipt key: the page shows that a provider cannot get false numbers through by signing them, so somebody must sign them here.
`real` runs FL2's verifier and fl2hz (--fl2-verifier, --fl2hz, or FL2SERVE_VERIFIER and FL2SERVE_FL2HZ). With --draft WHY it also takes an audit that
does not verify, for work on the page. The page then shows WHY on top.
"""

import argparse
import json
import os
import platform
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(ROOT / "client")]
from fl2serve_client import Audit, FL2Verifier, HiddenZKVerifier, Profile, Record, Tools, wire
from fl2serve_client.receipt import DOMAIN, USAGE

DATA, MODULE = HERE / "data", ("fl2hz.mjs", "fl2hz.wasm")
FROM_FL2 = {"run.mjs": "proved/web/run.mjs", "LICENSE": "LICENSE", "NOTICE": "NOTICE"}
RUN_MJS = "cecb7b48edf180703a33ae0135e5f6ac5daac3402b30479eb990a18f3c8a1fc6"  # its line in FILES of FlashProve 2 v0.20.0 (c0b9013)


def machine():
    if sys.platform == "darwin":
        name = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True).stdout.strip()
    else:
        name = next((x.split(":")[1].strip() for x in open("/proc/cpuinfo") if x.startswith("model name")), "")
    return f"{name or platform.machine()}, {platform.system()} {platform.release()}"


def own_call():
    """This call, without the machine's own folders: paths from the repository's root, or a bare name outside it."""
    words = []
    for word in shlex.split(" ".join(sys.argv[1:])):
        path = Path(word).resolve()
        words.append(word if os.sep not in word else str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else path.name)
    return " ".join(["python", "demo/build.py", *words])


def false_receipts(receipt):
    """What a dishonest provider could sign: one hidden token billed as visible, one hidden token more, another system prompt."""

    def but(usage, **change):
        return receipt | change | {"usage": receipt["usage"] | {name: receipt["usage"][name] + by for name, by in usage.items()}}

    return {
        "move_one": but({"hidden_reasoning": -1, "visible": 1}, think_len=receipt["think_len"] - 1),
        "one_more": but({"hidden_reasoning": 1, "total": 1}, think_len=receipt["think_len"] + 1, reply_len=receipt["reply_len"] + 1),
        "system": but({}, sys_commit=wire.sys_commit(bytes(32), [1, 2, 3]).hex()),
    }


def with_receipt(stream, receipt):
    """The recorded stream with another receipt in its last chunk, and that receipt's counts beside it."""
    events = stream.decode().split("\n\n")
    at = next(i for i, event in enumerate(events) if '"fp_receipt"' in event)
    chunk = json.loads(events[at].removeprefix("data:"))
    usage = chunk["usage"] | receipt["usage"]
    if "completion_tokens" in usage:
        usage |= {"prompt_tokens": receipt["prompt_len"], "completion_tokens": receipt["reply_len"], "total_tokens": usage["total"]}
        usage["completion_tokens_details"] = {**(usage.get("completion_tokens_details") or {}), "reasoning_tokens": receipt["think_len"]}
    events[at] = "data: " + json.dumps(chunk | {"usage": usage, "fp_receipt": receipt}, separators=(",", ":"))
    return "\n\n".join(events)


def write(files, case):
    case |= {
        "v": 2, "made": {"utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "machine": machine(), "command": own_call()},
        "files": {name: wire.sha256_hex(data) for name, data in files.items()},
    }
    # This directory also holds the independent 8B examples. Only replace toy files.
    for name in ("bundle", "profile", "record"):
        if (DATA / name).is_dir():
            shutil.rmtree(DATA / name)
    for name, data in (files | {"case.json": dump(case)}).items():
        (DATA / name).parent.mkdir(parents=True, exist_ok=True)
        (DATA / name).write_bytes(data)
    print(f"{len(files) + 1} files, {sum(map(len, files.values())):,} bytes in {DATA}")


def dump(value):
    return json.dumps(value, indent=1).encode() + b"\n"


def compiled():
    """The digests of FL2's verifier in WebAssembly that the patches' own tests recorded: export and verdict as the native one's."""
    runs = json.loads((ROOT / "benchmarks/fl2_patch_compat.json").read_text())["runs"]
    return {x["sha256"] for x in found(runs, "wasm") if isinstance(x, dict) and "sha256" in x}


def found(value, name):
    if isinstance(value, dict):
        yield from ([value[name]] if name in value else [])
    for x in value.values() if isinstance(value, dict) else value if isinstance(value, list) else []:
        yield from found(x, name)


def wasm(args):
    copies = {HERE / "js" / name: ROOT / "hidden-zk/verifier" / name for name in MODULE}
    if args.fl2:
        copies |= {HERE / "fl2" / name: args.fl2 / source for name, source in FROM_FL2.items()}
    if args.fl2_wasm:
        if wire.sha256_hex(args.fl2_wasm.read_bytes()) not in compiled():
            sys.exit(f"{args.fl2_wasm} is not the module that benchmarks/fl2_patch_compat.json records")
        copies[HERE / "fl2/verifier.wasm"] = args.fl2_wasm
    for to, source in copies.items():
        to.parent.mkdir(exist_ok=True)
        to.write_bytes(source.read_bytes())
        print(wire.sha256_hex(to.read_bytes()), to.relative_to(HERE))


def real(args):
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    key = load_pem_private_key(args.receipt_key.read_bytes(), None)
    profile, record, bundle = Profile.load(args.audit / "profile"), Record(args.audit / "record"), args.audit / "bundle"
    audit = Audit(profile, record, bundle, Tools(FL2Verifier(tuple(shlex.split(args.fl2_verifier))), HiddenZKVerifier(tuple(shlex.split(args.fl2hz)))))
    report = audit.verify().as_dict()
    if report["verdict"] != "VERIFIED" and not args.draft:
        sys.exit(f"the native check says {report['verdict']}: {report['reasons']}")

    receipt = {key: value for key, value in wire.parse_json(record.read("stage1.json")).items() if key != "sig"}
    row = lambda r: {"req_id": r["req_id"]} | {name: r["usage"][name] for name in USAGE}
    stream, attacks = record.read("stream.sse"), {}
    for name, false in false_receipts(receipt).items():
        signed = false | {"sig": key.sign(DOMAIN + wire.canonical(false)).hex()}
        attacks[name] = {"stream": with_receipt(stream, signed), "bill": row(false)}
    listed = json.loads((bundle / "bundle.json").read_bytes())["files"]
    files = {"bill.json": dump(row(receipt)), "attacks.json": dump(attacks), "profile/profile.json": (profile.folder / "profile.json").read_bytes()}
    files |= {f"profile/{profile['fl2']['key']}/{file.name}": file.read_bytes() for file in sorted(profile.fl2_key_folder.iterdir()) if not file.name.startswith(".")}
    files |= {f"record/{name}": record.read(name) for name in ("request.body", "asked.json", "stage1.json", "stream.sse")}
    files |= {f"bundle/{name}": (bundle / name).read_bytes() for name in ("bundle.json", *sorted(listed))}
    batch = next(x for x in report["checks"] if x["name"] == "fl2_batch")
    write(files, {
        "draft": args.draft, "toy_key": report.get("toy_key"), "score": report.get("score"),
        "native": {
            "verdict": report["verdict"], "fl2": report.get("fl2"), "fl2_seconds": round(batch["ms"] / 1000, 3), "machine": machine(),
            "export_sha256": wire.sha256_hex(wire.canonical(audit.state["export"])) if "export" in audit.state else None,
        },
    })


def final(_):
    case, wrong = json.loads((DATA / "case.json").read_text()), []
    if case["draft"] is not None or case["native"]["verdict"] != "VERIFIED":
        wrong.append(f"data/ is a draft: {case['draft']}")
    here = {str(file.relative_to(DATA)) for file in DATA.rglob("*") if file.is_file()}
    here -= {"h800_samples.json", "paired.json", "pairs8b.json", "pieces.json",
             "t01-pieces.json", "t01-receipts.json"}
    wrong += [f"data/{name} is not in case.json, or not there" for name in sorted(here ^ {"case.json", *case["files"]})]
    wrong += [f"data/{name} differs from case.json" for name, digest in case["files"].items() if name in here and wire.sha256_hex((DATA / name).read_bytes()) != digest]
    wrong += [f"js/{name} differs from hidden-zk/verifier" for name in MODULE if (HERE / "js" / name).read_bytes() != (ROOT / "hidden-zk/verifier" / name).read_bytes()]
    if wire.sha256_hex((HERE / "fl2/run.mjs").read_bytes()) != RUN_MJS:
        wrong.append("fl2/run.mjs is not FL2's")
    if wire.sha256_hex((HERE / "fl2/verifier.wasm").read_bytes()) not in compiled():
        wrong.append("fl2/verifier.wasm is not the module that benchmarks/fl2_patch_compat.json records")
    pinned = json.loads((ROOT / "hidden-zk/PINS.json").read_text())["program_key"]
    if json.loads((DATA / "profile/profile.json").read_text())["hidden_zk"]["program_key"] != pinned:
        wrong.append("the profile's program key is not that of hidden-zk/PINS.json")
    if wrong:
        sys.exit("\n".join(["NOT FINAL", *wrong]))


def measure(args):
    final(args)
    ran = {"load_average_before": [round(x, 2) for x in os.getloadavg()]}
    for name, script in ("chrome", "chrome.mjs"), ("node", "test.mjs"):
        done = subprocess.run(["node", str(HERE / script), "--json"], capture_output=True, text=True)
        try:
            ran[name] = json.loads(done.stdout)
        except ValueError:
            sys.exit(f"{script}: {done.stderr or done.stdout}")
        if done.returncode or not ran[name]["ok"]:
            sys.exit(f"{script}: {ran[name]['wrong']}")
    case = json.loads((DATA / "case.json").read_text())
    groups = {"modules": [*(HERE / "js").iterdir(), HERE / "fl2/run.mjs", HERE / "fl2/verifier.wasm"], "evidence": [DATA / name for name in ("case.json", *case["files"])]}
    receipt = {
        "what": "demo/ checks one request in the browser: FL2's batch proof and commit proofs, and the PLONK proof of its hidden tokens. All times are measured, in ms.",
        "command": "python demo/build.py measure", "native": case["native"], "evidence_made": case["made"],
        "bytes": {name: sum(x.stat().st_size for x in files) for name, files in groups.items()},
        "sha256": {str(x.relative_to(HERE)): wire.sha256_hex(x.read_bytes()) for x in (HERE / "js/fl2hz.wasm", HERE / "fl2/verifier.wasm", DATA / "bundle/fl2/proof", DATA / "bundle/hidden.plonk")},
    }
    (ROOT / "benchmarks/demo_browser.json").write_bytes(dump(receipt | ran))
    for name, x in ran["chrome"]["measured"].items():
        print(name, x["all_checks_ms"] if "all_checks_ms" in x else x)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(required=True)
    for step in wasm, real, final, measure:
        command = commands.add_parser(step.__name__)
        command.set_defaults(run=step)
    command = commands.choices["wasm"]
    command.add_argument("--fl2", type=Path, metavar="CHECKOUT")
    command.add_argument("--fl2-wasm", type=Path, metavar="FILE")
    command = commands.choices["real"]
    command.add_argument("audit", type=Path)
    command.add_argument("--receipt-key", type=Path, required=True)
    command.add_argument("--draft", metavar="WHY")
    for name, variable in ("--fl2-verifier", "FL2SERVE_VERIFIER"), ("--fl2hz", "FL2SERVE_FL2HZ"):
        command.add_argument(name, default=os.environ.get(variable), required=variable not in os.environ)
    args = parser.parse_args()
    args.run(args)
