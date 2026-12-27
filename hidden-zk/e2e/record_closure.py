"""Checks the four clients' batch and the audit round again, and writes benchmarks/e2e_closure.json.

    python record_closure.py SETUP.json OUT.json

SETUP has the absolute paths four (closure.py's OUT, packed with its PLONK proof), round (audit_round.py's WORK), node (a folder with the
receipt.json files of hidden-zk/prover/run_node.py), times (prove_over_ssh.sh's TIMES), flagship (the folder of audit_round.py flagship),
verifier, fl2hz, wasm (fl2hz.mjs) and hosts {client, fl2, gpu}. Everything here comes from those files or from a check that runs now.
"""

import hashlib
import json
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT / "client")]
from attack_matrix import in_wasm
from fl2serve_client import Audit, FL2Verifier, HiddenZKVerifier, Profile, Record, Tools, wire

CAVEATS = [
    "The FL2 key is a toy: about 12 bits of soundness by FL2's own audit, and the verifier marks each YES as TOY UNCERTIFIED. This shows that the parts fit, not that a cheat is infeasible.",
    "The toy model speaks DeepSeek-R1's vocabulary and says one scripted answer by its own argmax, so every score is G = 0. toy_vllm.py serves that function; no vLLM and no real model took part.",
    "FL2 v0.20.0 proved on a CPU, unmodified. Its times say nothing about FL2's GPU prover.",
    "The waits for the shared GPU are part of the round's wall time and are told apart from the proof's own.",
]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def median(values):
    return round(statistics.median(values), 3)


def audited(setup, profile, record, bundle, runs=5):
    """The client's whole check, some times over. The first run also checks the key's two commit proofs, which are then known."""
    reports = []
    for _ in range(runs):
        tools = Tools(FL2Verifier((setup["verifier"],)), HiddenZKVerifier((setup["fl2hz"],)))
        audit = Audit(Profile.load(profile), Record(record), bundle, tools)
        start = time.perf_counter()
        report = audit.verify().as_dict()
        reports.append((report, (time.perf_counter() - start) * 1e3))
    assert len({report["verdict"] for report, _ in reports}) == 1
    first = reports[0][0]
    checks = {x["name"]: median([next(y["ms"] for y in report["checks"] if y["name"] == x["name"]) for report, _ in reports]) for x in first["checks"]}
    head, told = json.loads((bundle / "bundle.json").read_text()), audit.state.get("blocks", {})
    found = {"verdict": first["verdict"], "reasons": first["reasons"], "usage": first["usage"], "score": first["score"], "FL2's verdict": first["fl2"]}
    found |= {
        "number": head["number"],
        "count": head["count"],
        "client_ms": {"runs": runs, "median, whole audit": median([ms for _, ms in reports]), "median by check": checks},
    }
    if told:
        found |= {
            "digest": told["digest"],
            "index": head["index"],
            "value": told["value"],
            "scalar_public": told["scalar_public"],
            "blocks_by": first["blocks_by"],
        }
    return found


def verify_times(setup, proof, public):
    native = json.loads(subprocess.run([setup["fl2hz"], "bench", proof, "--public-values", public], capture_output=True, text=True).stdout)
    assert native["verdict"] == "ACCEPT", native
    call = {"op": "verify", "proof": proof.read_bytes().hex(), "public_values": public}
    wasm = in_wasm(setup, [call] * 11)[1:]  # The first call also starts the module.
    assert {x["verdict"] for x in wasm} == {"ACCEPT"}
    return {"fl2hz, native, one thread": native["verify_ms"], "fl2hz.wasm in Node": {"runs": len(wasm), "p50": median([x["ms"] for x in wasm])}}


def proved(setup, proof):
    """What run_node.py measured of this very proof."""
    receipts = [json.loads(path.read_text()) for path in Path(setup["node"]).glob("*.json")]
    r = next(x for x in receipts if x.get("proof_sha256") == sha(proof))
    keep = "utc", "instructions", "proof_bytes", "proof_sha256", "public_values_sha256", "verify_ms", "input_bytes", "input_sha256", "elf_sha256", "program_key"
    seconds = {name: phase["wall_s"] for name, phase in r["phases"].items()}
    return {x: r[x] for x in keep} | {
        "seconds": seconds
        | {"proving, all of it": r["total"]["proving_wall_s"], "warm start ahead of it": round(sum(x["wall_s"] for x in r["warm_start"].values()), 3)},
        "peak_vram_bytes": r["total"]["peak_vram_bytes"],
        "peak_ram_anon_shmem_bytes": r["total"]["peak_ram_anon_shmem_bytes"],
        "statistical_zero_knowledge_log_lines": r["statistical_zero_knowledge_log_lines"],
        "versions": r["versions"],
        "threads": r["threads"],
    }


def statement(folder, digests):
    export = json.loads(folder.read_text())
    return {
        "batch_root": export["batch_root"],
        "requests in the FL2 batch, with fillers": export["count"],
        "digests": digests,
        "committed": wire.public_values([bytes.fromhex(x) for x in digests]).hex(),
    }


def four(setup):
    out = Path(setup["four"])
    clients = {name: audited(setup, out / "profile", out / name / "record", out / name / "bundle") for name in ("plain", "system", "think", "both")}
    bundle = out / "think/bundle"
    said = statement(out / "export.json", json.loads((bundle / "bundle.json").read_text())["digests"])
    source = out / "provider-private/hidden.hzin"
    node = proved(setup, bundle / "hidden.plonk")
    assert node["input_sha256"] == sha(source) and node["public_values_sha256"] == hashlib.sha256(bytes.fromhex(said["committed"])).hexdigest()
    prover = json.loads((out / "times.json").read_text())
    return {
        "statement": said,
        "clients": clients,
        "PLONK verification": verify_times(setup, bundle / "hidden.plonk", said["committed"]),
        "FL2 prover": prover,
        "HiddenZK prover": node,
        "sha256": {
            "FL2 proof": sha(bundle / "fl2/proof"),
            "hidden.plonk": sha(bundle / "hidden.plonk"),
            "guest input": sha(source),
            "profile": sha(out / "profile/profile.json"),
        },
    }


def audit_round(setup):
    known, flagship = json.loads((Path(setup["round"]) / "round.json").read_text()), Path(setup["flagship"])
    reports = {req_id: report for x in known["audits"].values() for req_id, report in x["answer"]["requests"].items()}
    records = {x["req_id"]: x for x in known["stage1"]}
    bundle = flagship / "bundle"
    head = json.loads((bundle / "bundle.json").read_text())
    assert head["req_id"] == known["flagship"]
    with tempfile.TemporaryDirectory() as folder:
        # The export is the client's own: its run of FL2's verifier writes it again.
        tools = Tools(FL2Verifier((setup["verifier"],)), HiddenZKVerifier((setup["fl2hz"],)))
        audit = Audit(Profile.load(flagship / "profile"), Record(flagship / "record"), bundle, tools)
        assert str(audit.verify().verdict) == "VERIFIED"
        (Path(folder) / "export.json").write_text(json.dumps(audit.state["export"]))
        said = statement(Path(folder) / "export.json", head["digests"])
    node = proved(setup, bundle / "hidden.plonk")
    assert node["public_values_sha256"] == hashlib.sha256(bytes.fromhex(said["committed"])).hexdigest()
    prover = next(
        x
        for x in (json.loads(p.read_text()) for p in Path(setup["times"]).glob("*.fl2.json"))
        if x["requests"] == len(reports) and x["proof_bytes"] == (bundle / "fl2/proof").stat().st_size
    )
    sizes = {str(x.relative_to(bundle)): x.stat().st_size for x in sorted(bundle.rglob("*")) if x.is_file()}
    billed = {name: {x: y for x, y in bill.items() if x != "findings"} | {"findings": bill["findings"]} for name, bill in known["bills"].items()}
    return {
        "requests": len(records),
        "tokens": known["choice"]["tokens"],
        "receipts": {"VERIFIED": sum(x["verdict"] == "VERIFIED" for x in records.values())},
        "choice": {key: known["choice"][key] for key in ("rate", "chosen", "expected_audited_tokens", "chance_to_draw_a_bad_request")}
        | {
            "note": f"One draw by the client's own randomness, by tokens. It took {len(known['choice']['chosen'])} of {len(records)} requests. "
            + ("The flagship was among them." if known["flagship_was_drawn"] else "The flagship was not among them and was challenged by name.")
        },
        "flagship": {"req_id": known["flagship"], "drawn": known["flagship_was_drawn"]}
        | records[known["flagship"]]
        | {"audit": audited(setup, flagship / "profile", flagship / "record", bundle)},
        "audits": {
            req_id: {"verdict": x["verdict"], "usage": x["usage"], "score": x["score"], "drawn": req_id in known["choice"]["chosen"]}
            for req_id, x in reports.items()
        },
        "statement": said,
        "PLONK verification": verify_times(setup, bundle / "hidden.plonk", said["committed"]),
        "seconds": {
            "requests and receipts": known["asked_seconds"],
            "FL2 prove": prover["seconds"]["prove"],
            "FL2 verify twice and export": prover["seconds"]["verify twice and export"],
            "HiddenZK core and compress": node["seconds"]["core_compress"],
            "HiddenZK shrink and wrap": node["seconds"]["shrink_wrap"],
            "HiddenZK PLONK": node["seconds"]["plonk"],
            "from the challenge to the last verdict, with the wait for the GPU": known["audit_seconds"],
        },
        "FL2 prover": prover,
        "HiddenZK prover": node,
        "too early": {
            "exit_code": known["too_early"]["exit_code"],
            "verdict": known["too_early"]["answer"]["verdict"],
            "reasons": known["too_early"]["answer"]["reasons"],
            "detail": known["too_early"]["answer"]["detail"],
        },
        "cut bundles": known["cut_bundles"],
        "bills": billed,
        "bytes": {
            "files of the flagship's bundle": sizes,
            "whole bundle": sum(sizes.values()),
            "receipt": len((flagship / "record/stage1.json").read_bytes()),
            "streamed reply with its receipt": len((flagship / "record/stream.sse").read_bytes()),
        },
        "sha256": {
            "FL2 proof": sha(bundle / "fl2/proof"),
            "hidden.plonk": sha(bundle / "hidden.plonk"),
            "profile": known["profile_sha256"],
            "receipt": sha(flagship / "record/stage1.json"),
        },
    }


def main(setup, out):
    pins = json.loads((HERE.parent / "PINS.json").read_text())
    first, second = four(setup), audit_round(setup)
    verdicts = [x["verdict"] for x in first["clients"].values()] + [x["verdict"] for x in second["audits"].values()]
    record = {
        "what": "FlashProve-Serve closed with real proofs: requests and signed receipts, a client's own choice, unmodified FL2 v0.20.0 (c0b9013) on a CPU, a HiddenZK PLONK proof from the GPU node, and the clients' verdicts",
        "utc": time.strftime("%FT%TZ", time.gmtime()),
        "hosts": setup["hosts"],
        "pins": pins,
        "caveats": CAVEATS,
        "command": "python hidden-zk/e2e/record_closure.py SETUP.json benchmarks/e2e_closure.json",
        "values": {
            "measured": "every time, size, count and verdict: the provers' by their own runs, the clients' by this script",
            "derived": ["whole bundle", "expected_audited_tokens", "chance_to_draw_a_bad_request"],
        },
        "programs": {
            "FL2 verifier with patch 0002, sha256": sha(setup["verifier"]),
            "fl2hz, sha256": sha(setup["fl2hz"]),
            "fl2hz.wasm, sha256": sha(Path(setup["wasm"]).with_suffix(".wasm")),
        },
        "all audits VERIFIED": set(verdicts) == {"VERIFIED"},
        "verdicts": len(verdicts),
        "four clients of one batch": first,
        "audit round through the gateway": second,
    }
    Path(out).write_text(json.dumps(record, indent=1) + "\n")
    print(len(verdicts), "audits:", sorted(set(verdicts)))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(json.loads(Path(sys.argv[1]).read_text()), sys.argv[2])
