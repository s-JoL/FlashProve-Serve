"""Checks the patches of this folder against FlashProve 2 v0.20.0 (c0b9013), in a temporary clone, and writes benchmarks/fl2_patch_compat.json.

    python verify_patches.py --fl2 FL2 --host NAME [--key KEY --proof PROOF] [--models MODELS] [--demo] [--parts apply,build,...] [--out JSON]
                             [--crates CRATES [--keep-wasm FILE] | --wasm FILE] [--chrome CHROME]

FL2 is a clean checkout and stays as it is. KEY and PROOF are folders of hidden-zk/e2e (toy.py's, and prove_batch.py's OUT, which FL2's
unmodified prover has made). MODELS has a folder for each model, with its config.json and tokenizer files. --demo also has FL2 make, prove
and check its own toy on the patched tree (5 to 12 minutes, 10 GB). CRATES is the folder of FL2's ./build.sh fetch, for build_wasm.sh.

What can't run on this machine is reported as skipped, with the reason. The JSON keeps one run for each system, so that a run on macOS stands
beside the one on Linux as long as the patches are the same.
"""

import argparse
import hashlib
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
PIN = "c0b9013"
PATCHES = sorted(HERE.glob("0*.patch"))
FAMILIES = "llama", "smollm3", "qwen2", "qwen2 sliding", "qwen3"  # llama is the control: it needs no patch
CLASSES = "hidden", "hidden-8K"
MODELS = """deepseek-ai__DeepSeek-R1-Distill-Llama-8B deepseek-ai__DeepSeek-R1-Distill-Qwen-1.5B deepseek-ai__DeepSeek-R1-Distill-Qwen-7B
deepseek-ai__DeepSeek-R1-0528-Qwen3-8B nvidia__OpenReasoning-Nemotron-7B microsoft__Phi-4-mini-reasoning microsoft__Phi-4-reasoning
microsoft__Phi-4-reasoning-plus mistralai__Ministral-3-3B-Reasoning-2512 mistralai__Ministral-3-8B-Reasoning-2512 HuggingFaceTB__SmolLM3-3B
NousResearch__DeepHermes-3-Llama-3-3B-Preview NousResearch__DeepHermes-3-Llama-3-8B-Preview deepcogito__cogito-v1-preview-qwen-14B
Qwen__Qwen3-0.6B Qwen__Qwen3-1.7B Qwen__Qwen3-4B Qwen__Qwen3-4B-Thinking-2507 Qwen__Qwen3-8B Qwen__Qwen3-14B Qwen__Qwen3-30B-A3B""".split()


class Skipped(Exception):
    pass


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run(words, **more):
    return subprocess.run([str(x) for x in words], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **more)


def must(words, **more):
    done = run(words, **more)
    assert done.returncode == 0, f"{' '.join(map(str, words))[:200]}: exit {done.returncode}\n{done.stdout[-3000:]}"
    return done.stdout


class Check:
    def __init__(self, args, work):
        self.args, self.work, self.trees, self.linux = args, work, {}, platform.system() == "Linux"

    def tree(self, name, patches):
        """A clone at the pin with these patches."""
        if name not in self.trees:
            at = self.trees[name] = self.work / name
            must(["git", "clone", "-q", "--no-hardlinks", self.args.fl2, at])
            must(["git", "-C", at, "checkout", "-q", "--detach", PIN])
            for patch in patches:
                must(["git", "-C", at, "apply", "--check", patch])
                must(["git", "-C", at, "apply", patch])
        return self.trees[name]

    def plain(self):
        return self.tree("plain", [])

    def patched(self):
        return self.tree("patched", PATCHES)

    def apply(self):
        """Each patch alone, then all in order. Off again, the tree is as it was."""
        rows = {}
        for name, patches in [(x.name, [x]) for x in PATCHES] + [("all in order", PATCHES)]:
            at = self.patched() if len(patches) > 1 else self.tree(name, patches)
            counts = [line.split("\t") for line in must(["git", "-C", at, "apply", "--numstat", *patches]).splitlines()]
            rows[name] = {"files": sorted({x[2] for x in counts}), "added": sum(int(x[0]) for x in counts)}
            rows[name]["removed"] = sum(int(x[1]) for x in counts)
        off = self.tree("off", PATCHES)
        for patch in reversed(PATCHES):
            must(["git", "-C", off, "apply", "--reverse", patch])
        assert must(["git", "-C", off, "status", "--porcelain"]) == "", "the patches leave something behind"
        return rows

    def rustc(self, tree, name, *more):
        """FL2's build.sh, where it runs. Elsewhere its flags, for this machine."""
        folder, main = ("verifier", "src/main.rs") if name == "verifier" else ("client", "src/road/main.rs")
        pin = re.search(r'channel = "(.*)"', (tree / "rust-toolchain.toml").read_text())[1]
        if self.linux and not more:
            must(["./build.sh", name], cwd=tree)
            return tree / folder / "target/release" / name
        out = tree / f"{name}-{'test' if more else 'here'}"
        words = ["rustup", "run", pin, "rustc", main, "--crate-name", name, "--edition", "2024", "-C", "opt-level=3", "-C", "overflow-checks=on"]
        words += ["-C", "panic=abort", "-C", "codegen-units=1", "-C", "strip=debuginfo", "--cfg", 'feature="chain"', *more, "-o", out]
        must(words, cwd=tree / folder, env=os.environ | {"CARGO_PKG_VERSION": (tree / "VERSION").read_text().strip()})
        return out

    def build(self):
        """The verifier with and without the patches, and the unit tests of the export."""
        if not shutil.which("rustup"):
            raise Skipped("rustup is missing")
        with ThreadPoolExecutor(3) as pool:
            jobs = [pool.submit(self.rustc, self.plain(), "verifier"), pool.submit(self.rustc, self.patched(), "verifier")]
            jobs += [pool.submit(self.rustc, self.patched(), "verifier", "--test", "-Z", "panic-abort-tests")]
            self.before, self.after, test = [job.result() for job in jobs]
        said = must([test, "export"])
        passed = int(re.search(r"(\d+) passed; 0 failed", said)[1])
        assert passed, said
        with_ = "build.sh verifier" if self.linux else "rustc of rust-toolchain.toml with build.sh's flags, for this machine"
        return {"built with": with_, "unit tests of export.rs passed": passed, "patched verifier sha256": digest(self.after)}

    def verify(self):
        """A proof of the unmodified CPU prover: the patched verifier says word for word what FL2's own says, and exports only after YES."""
        if not (self.args.key and self.args.proof):
            raise Skipped("no --key and --proof")
        if not hasattr(self, "after"):
            raise Skipped("no verifier was built")
        sys.path.insert(0, str(ROOT / "hidden-zk/e2e"))
        import prove_batch
        import reference as R

        here, times = self.work / "proof", {}
        shutil.copytree(self.args.proof, here)
        (here / "export.json").unlink()

        def ask(verifier, receipts, *more):
            start = time.time()
            done = run([*prove_batch.verifier_words(verifier, self.args.key, here), "--receipts", here / receipts, *more])
            times.setdefault(verifier, []).append(time.time() - start)
            return done.returncode, re.sub(r", [\d.]+ s$", "", done.stdout.strip(), flags=re.M)

        export = here / "export.json"
        before = ask(self.before, "receipts")
        assert before[0] == 0 and before[1].splitlines()[-1].startswith("YES"), before
        assert ask(self.after, "receipts") == before, "without the option it says something else"
        assert ask(self.after, "receipts", "--export-client-inputs", export) == before, "with the option it says something else"
        got = digest(export)
        assert got == digest(Path(self.args.proof) / "export.json"), "another export than prove_batch.py's"
        coins, lines = json.loads(export.read_text()), [json.loads(x) for x in open(here / "receipts")]
        for line in lines:
            R.accepts(R.Coins(coins, line["number"]), line)

        export.unlink()
        line = lines[0] | {"reply": [lines[0]["reply"][0] ^ 1, *lines[0]["reply"][1:]]}
        (here / "forged").write_text(json.dumps(line) + "\n")
        flipped = ask(self.after, "forged", "--export-client-inputs", export)
        assert flipped[0] and flipped[1].splitlines()[-1].startswith("NO") and not export.exists(), flipped
        try:
            R.accepts(R.Coins(coins, line["number"]), line)
            raise AssertionError("the reference takes a changed reply")
        except R.Refused:
            pass
        proof = bytearray((here / "proof").read_bytes())
        proof[len(proof) // 2] ^= 1
        (here / "proof").write_bytes(proof)
        broken = ask(self.after, "receipts", "--export-client-inputs", export)
        assert broken[0] and broken[1].splitlines()[-1].startswith("NO") and not export.exists(), broken
        return {
            "proof sha256": digest(Path(self.args.proof) / "proof"),
            "kit's program sha256": digest(Path(self.args.key) / "kit/proof.thin"),
            "FL2's verdict": before[1].splitlines()[-1],
            "patched verifier without the option": "the same words",
            "export sha256": got,
            "receipts that the independent reference.py accepts from the export": len(lines),
            "changed reply token": flipped[1].splitlines()[-1] + ", no export",
            "flipped proof byte": broken[1].splitlines()[-1] + ", no export",
            "seconds of the verifier, wall clock, least of its runs": round(min(times[self.after][:2]), 3),
        }

    def wasm(self):
        """The direct verifier in WebAssembly says the same words but for its seconds, and writes the same export."""
        if not (self.args.key and self.args.proof and shutil.which("node")):
            raise Skipped("no --key and --proof" if shutil.which("node") else "node is missing")
        module = self.args.wasm
        if not module:
            if not (self.linux and self.args.crates):
                raise Skipped("it is built on Linux, with --crates. Elsewhere --wasm takes the file")
            module = self.work / "verifier.wasm"
            must(["sh", HERE / "build_wasm.sh", self.patched(), module, self.args.crates])
            if self.args.keep_wasm:
                shutil.copy(module, self.args.keep_wasm)
        sys.path.insert(0, str(ROOT / "hidden-zk/e2e"))
        import prove_batch

        folder, results = self.args.proof, {"sha256": digest(module), "bytes": module.stat().st_size, "export": "the same bytes"}
        words = [*prove_batch.verifier_words("", self.args.key, folder)[1:], "--receipts", folder / "receipts"]
        native = must([self.after, *words]).strip().splitlines() if hasattr(self, "after") else None
        for name, chrome in ("node", ""), ("chrome", self.args.chrome):
            if name == "chrome" and not chrome:
                results[name] = "skipped: no --chrome"
                continue
            export = self.work / f"{name}.json"
            command = ["node", HERE / "run_wasm.mjs", self.patched() / "proved/web/run.mjs", module, 5, *words, "--export-client-inputs", export]
            *lines, facts = must(command, env=os.environ | {"CHROME": chrome}).strip().splitlines()
            assert lines[-1].startswith("YES") and digest(export) == digest(folder / "export.json"), lines
            assert native is None or native[:-1] == lines[:-1], (native, lines)
            results |= {"verdict": lines[-1], name: json.loads(facts)}
        proof, export = bytearray((folder / "proof").read_bytes()), self.work / "none.json"
        proof[len(proof) // 2] ^= 1
        (self.work / "flipped").write_bytes(proof)
        words[1] = self.work / "flipped"
        said = run(["node", HERE / "run_wasm.mjs", self.patched() / "proved/web/run.mjs", module, 1, *words, "--export-client-inputs", export])
        line = said.stdout.strip().splitlines()[-2]
        assert said.returncode and line.startswith("NO") and not export.exists(), said.stdout
        return results | {"flipped proof byte": line + ", no export"}

    def example(self):
        """FL2's own quick check, route 1 of its README, on the patched tree."""
        if not self.linux:
            raise Skipped("FL2's start.py supports Linux only")
        last = must([sys.executable, "start.py", "example"], cwd=self.patched()).strip().splitlines()[-1]
        assert last == "AS EXPECTED", last
        return {"command": "python3 start.py example", "last line": last}

    def demo(self):
        if not self.args.demo:
            raise Skipped("no --demo")
        if not self.linux:
            raise Skipped("FL2's CPU prover is for Linux on x86-64")
        start = time.time()
        last = must([sys.executable, "start.py", "demo", self.work / "demo"], cwd=self.patched()).strip().splitlines()[-1]
        assert last == "AS EXPECTED", last
        return {"command": "python3 start.py demo", "last line": last, "seconds": round(time.time() - start)}

    def families(self):
        """FL2's test of made-up models: the converted function's logits against those of Hugging Face transformers."""
        if missing := [x for x in ("torch", "transformers") if not importlib.util.find_spec(x)]:
            raise Skipped(f"{' and '.join(missing)} missing")
        said = must([sys.executable, "tests/families.py", *FAMILIES], cwd=self.patched())
        rows = re.findall(r"^(.+): the logits are off by ([\d.]+)%, and for a tenth of the tokens by over ([\d.]+)%", said, re.M)
        assert [x[0] for x in rows] == list(FAMILIES), said[-2000:]
        import transformers

        more = {"transformers": transformers.__version__, "command": f"tests/families.py {' '.join(map(repr, FAMILIES))}"}
        return more | {"logits off by, percent, mean and top tenth": {name: [float(a), float(b)] for name, a, b in rows}}

    def member(self):
        """The outcome of FL2's start.py member before and after. FITS speaks of sizes, words and chat form only: it is no key, and none is listed."""
        if not self.args.models:
            raise Skipped("no --models")
        if missing := [x for x in ("torch", "transformers") if not importlib.util.find_spec(x)]:
            raise Skipped(f"{' and '.join(missing)} missing")
        cases = []
        for name in MODELS:
            folder = self.args.models / name
            if not folder.exists():
                cases.append((name, None, None))
                continue
            cases.append((name, "as released", folder))
            other = HERE / "templates" / f"{name.split('__')[1]}.jinja"
            if other.exists():
                at = self.work / "models" / name
                shutil.copytree(folder, at)
                words = json.loads((at / "tokenizer_config.json").read_text())
                words.pop("chat_template", None)
                (at / "tokenizer_config.json").write_text(json.dumps(words))
                shutil.copy(other, at / "chat_template.jinja")
                cases.append((name, f"templates/{other.name}", at))
        plain, patched = self.plain(), self.patched()

        def outcome(tree, folder, kind):
            said = run(["nice", sys.executable, "start.py", "member", folder, "--class", kind], cwd=tree).stdout.strip().splitlines()
            return re.sub(r", only arcee, .*", "", said[-1])[:160] if said else "no answer"

        def row(case):
            (name, template, folder), kind = case
            if folder is None:
                return {"model": name, "class": kind, "skipped": "its files are not here"}
            words = {when: outcome(tree, folder, kind) for when, tree in (("before", plain), ("after", patched))}
            return {"model": name, "template": template, "class": kind, "config sha256": digest(folder / "config.json")} | words

        with ThreadPoolExecutor(self.args.jobs) as pool:
            rows = list(pool.map(row, [(case, kind) for case in cases for kind in CLASSES]))
        fits = lambda x, when: x.get(when, "").startswith("FITS")
        worse = [x for x in rows if fits(x, "before") and not fits(x, "after")]
        assert not worse, worse
        count = {when: sum(fits(x, when) for x in rows) for when in ("before", "after")}
        return {"command": "start.py member MODEL --class CLASS", "that fit": count, "of": len(rows), "outcomes": rows}

    def temp07(self):
        """The bars for temperature 179/256, and that the reader follows FL2's rule."""
        said = {"selftest": must([sys.executable, HERE / "temp07.py", "selftest"]).strip().splitlines()}
        if not shutil.which("rustup"):
            return said | {"against FL2's rule": "skipped: rustup is missing"}
        road = self.rustc(self.plain(), "road")
        return said | {"against FL2's rule": must([sys.executable, HERE / "temp07.py", "against", road]).strip().splitlines()}


PARTS = "apply", "build", "verify", "wasm", "example", "demo", "families", "member", "temp07"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--fl2", type=Path, required=True)
    parser.add_argument("--host", required=True, help="the name of this machine in the JSON")
    for name in "key", "proof", "models":
        parser.add_argument(f"--{name}", type=lambda x: Path(x).resolve())
    for name in "crates", "wasm", "keep-wasm":
        parser.add_argument(f"--{name}", type=lambda x: Path(x).resolve())
    parser.add_argument("--chrome", default="", help="the program, to run the verifier in a page too")
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--jobs", type=int, default=4, help="member checks side by side")
    parser.add_argument("--parts", type=lambda x: x.split(","), default=PARTS)
    parser.add_argument("--out", type=Path, default=ROOT / "benchmarks/fl2_patch_compat.json")
    args = parser.parse_args()
    args.fl2 = args.fl2.resolve()
    patches = {x.name: digest(x) for x in PATCHES}
    record = json.loads(args.out.read_text()) if args.out.exists() else {}
    if record.get("patches sha256") != patches:
        record = {"flashprove2": f"v0.20.0, {must(['git', '-C', args.fl2, 'rev-parse', PIN]).strip()}", "patches sha256": patches, "runs": {}}
    system = f"{platform.system()} {platform.machine()}"
    results = record["runs"].get(system, {}).get("parts", {})
    with tempfile.TemporaryDirectory(prefix="fl2-patches-") as work:
        check = Check(args, Path(work).resolve())
        for part in PARTS:
            if part not in args.parts:
                continue
            start = time.time()
            try:
                result = {"result": "passed"} | getattr(check, part)()
            except Skipped as why:
                result = {"result": "skipped", "reason": str(why)}
            except Exception as why:
                result = {"result": "FAILED", "reason": str(why)[-1500:]}
            result |= {"asked by": f"verify_patches.py {' '.join(sys.argv[1:])}".replace(str(Path.home()), "~")}
            result |= {"utc": time.strftime("%FT%TZ", time.gmtime()), "part took, seconds": round(time.time() - start, 1)}
            results[part] = result
            print(f"{part}: {result['result']} {result.get('reason', '')}", flush=True)
    record["runs"][system] = {
        "host": args.host,
        "system": platform.platform(),
        "python": platform.python_version(),
        "values": "all measured on this machine",
        "parts": {part: results.get(part, {"result": "not run"}) for part in PARTS},
    }
    args.out.write_text(json.dumps(record, indent=1) + "\n")
    sys.exit(any(x["result"] == "FAILED" for x in results.values()))


if __name__ == "__main__":
    main()
