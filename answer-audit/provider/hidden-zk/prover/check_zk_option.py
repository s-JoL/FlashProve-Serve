#!/usr/bin/env python3
"""On the node: is gnark's statistical zero-knowledge option compiled in, switched on, and does it do its work?

check_zk_option.py <case dir with wrap.bin and public_values.bin> <program key> <official sp1-gpu-server> <out.json>

Needs a wrap proof of a synthetic case (run_node.py --fixture --keep-wrap). CPU only, but it takes the GPU lock because PLONK needs
most of the shared memory limit.
"""
import datetime, fcntl, hashlib, json, os, pathlib, platform, re, shutil, signal, subprocess, sys, tempfile

home = pathlib.Path(__file__).resolve().parent
case, key, official, out = pathlib.Path(sys.argv[1]), sys.argv[2], pathlib.Path(sys.argv[3]), pathlib.Path(sys.argv[4])
prover, zkcheck, params = home / "dist/bin/hidden-prover", home / "dist/bin/zkcheck", home / "plonk/v6.1.0"
os.umask(0o077)


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def symbols(path):
    """Go keeps function names in every binary; the option's closure is linked only if something calls the option."""
    found = re.findall(rb"[A-Za-z0-9_./]*WithStatisticalZeroKnowledge[A-Za-z0-9_.]*", path.read_bytes())
    prove = len(re.findall(rb"gnark/backend/plonk\.Prove", path.read_bytes()))
    return {"sha256": sha256(path), "option_symbols": sorted({name.decode() for name in found}), "plonk_prove_symbols": prove}


def run(command, private):
    # zkcheck holds the parameters twice; a soft heap limit keeps Go's collector well below the container's 110 GiB
    environment = {"PATH": "/usr/bin:/bin", "HOME": str(private), "TMPDIR": str(home / "tmp"), "GOMEMLIMIT": "80GiB",
                   "RAYON_NUM_THREADS": "22", "GOMAXPROCS": "22"}
    done = subprocess.run(["taskset", "-c", "0-51", *map(str, command)], env=environment, capture_output=True, text=True)
    if done.returncode:
        sys.exit(f"{command[0]} {command[1]} failed: {done.stdout[-2000:]} {done.stderr[-2000:]}")
    return done


for number in (signal.SIGTERM, signal.SIGHUP):
    signal.signal(number, lambda *_: sys.exit(1))  # so that the clean-up below runs
with open("/srv/flashprove-serve/locks/gpu.lock", "a") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    private = pathlib.Path(tempfile.mkdtemp(prefix="hidden-zk.", dir="/dev/shm"))
    try:
        run([prover, "witness", case / "wrap.bin", private / "witness.json"], private)
        printed = run([zkcheck, params, private / "witness.json"], private).stdout
        scripted = json.loads(printed[printed.index("{\n"):])  # behind gnark's log lines
        (private / "witness.json").unlink()
        proofs = []
        for i in range(2):
            path = private / f"proof{i}"
            done = run([prover, "plonk", case / "wrap.bin", params, private, path], private)
            verdict = json.loads(run([prover, "verify", path, case / "public_values.bin", key, params], private).stdout)
            proofs.append({"sha256": sha256(path), "bytes": path.stat().st_size, "verified_by_sp1_verifier": verdict["verified"],
                           "log": [line for line in done.stderr.splitlines() if line.startswith("gnark plonk:")]})
        first, second = ((private / f"proof{i}").read_bytes() for i in range(2))
    finally:
        shutil.rmtree(private, ignore_errors=True)

patched, stock = symbols(prover), symbols(official)
report = {
    "measured": True, "utc": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"), "host": platform.node(),
    "command": "check_zk_option.py " + " ".join(sys.argv[1:]),
    "versions": {"sp1": "6.10.0", "gnark": "github.com/p4u/gnark v0.0.0-20251217225531-cd7874155e26"},
    "inputs": {"wrap_sha256": sha256(case / "wrap.bin"), "plonk_vk_sha256": sha256(params / "plonk_vk.bin"), "program_key": key,
               "patch_sha256": sha256(home / "patches/gnark_stat_zk.patch"), "zkcheck_sha256": sha256(zkcheck)},
    "two_proofs_of_one_wrap": {"proofs": proofs, "different": first != second,
                               "equal_leading_bytes": next((i for i, (a, b) in enumerate(zip(first, second)) if a != b), len(first)),
                               "note": "They differ without the option too, since gnark always blinds L, R, O and Z. The scripted check separates the two."},
    "binary": {"prover": patched, "official_sp1_gpu_server": stock,
               "distinguished": bool(patched["option_symbols"]) and not stock["option_symbols"] and stock["plonk_prove_symbols"] > 0},
    "scripted_randomness": scripted}
report["ok"] = bool(
    first != second and all(p["verified_by_sp1_verifier"] and p["log"] == ["gnark plonk: statistical_zero_knowledge=true"] for p in proofs)
    and report["binary"]["distinguished"] and scripted["H_differs_by_exactly_the_blinding_terms"] and not scripted["same_H"]
    and scripted["same_L_R_O_Z"] and scripted["random_field_elements_patched"] == scripted["random_field_elements_stock"] + 2
    and scripted["patched_proof_verifies_with_official_key"] and scripted["stock_proof_verifies_with_the_same_key"])
out.write_text(json.dumps(report, indent=1) + "\n")
print("ok" if report["ok"] else "FAILED", out)
sys.exit(not report["ok"])
