"""Builds the Lean proofs and checks what they rest on. Run from anywhere: python3 -B lean/audit.py [--json FILE]

Exits 0 only if
- the build has no error and no warning, and FlashProveServe.lean imports every module,
- no source uses sorry, admit, native_decide, an axiom declaration or a way around the kernel,
- FlashProveServe/CheckAxioms.lean lists every theorem of the sources and nothing else,
- `#print axioms` of each theorem, and a walk over every constant of the compiled modules, find no axiom
  but propext, Classical.choice and Quot.sound.
"""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LIBRARY = "FlashProveServe"
INDEX = ROOT / LIBRARY / "CheckAxioms.lean"
VERSION = "4.34.0"
ALLOWED = {"propext", "Classical.choice", "Quot.sound"}
BANNED = r"\b(?:axiom|sorry|sorryAx|admit|native_decide|unsafe|extern|implemented_by|skipKernelTC)\b"
LAKE = shutil.which("lake") or str(Path.home() / ".elan/bin/lake")

# Every constant that the library's modules declare, with the axioms that it needs.
WALK = """import Lean
import %s
open Lean in
run_cmd Elab.Command.liftCoreM do
  let env ← getEnv
  for (name, data) in env.header.moduleNames.zip env.header.moduleData do
    if name.getRoot == `%s then
      for constant in data.constNames do
        let isAxiom := match env.find? constant with | some (.axiomInfo _) => true | _ => false
        let used := (← collectAxioms constant).map toString
        IO.println (toJson (toString name, toString constant, isAxiom, used)).compress
""" % (LIBRARY, LIBRARY)


class Failed(Exception):
    pass


def require(condition, message):
    if not condition:
        raise Failed(message)


def lean(*arguments, **options):
    return subprocess.run([LAKE, *arguments], cwd=ROOT, text=True, capture_output=True, **options)


def code_of(text):
    """The source without comments and strings. Block comments nest."""
    kept, depth, i = [], 0, 0
    while i < len(text):
        if text.startswith("/-", i):
            depth, i = depth + 1, i + 2
        elif depth and text.startswith("-/", i):
            depth, i = depth - 1, i + 2
        elif depth:
            i += 1
        elif text.startswith("--", i):
            i = text.index("\n", i)
        elif text[i] == '"':
            i += 1
            while text[i] != '"':
                i += 2 if text[i] == "\\" else 1
            i += 1
        else:
            kept.append(text[i])
            i += 1
    return "".join(kept)


def theorems(code):
    """Full names of the theorems that a source declares."""
    spaces = []
    for line in code.splitlines():
        if match := re.match(r"namespace\s+(\S+)", line):
            spaces.append(match[1])
        elif (match := re.match(r"end\s+(\S+)", line)) and spaces[-1:] == [match[1]]:
            spaces.pop()
        elif match := re.search(r"\b(?:theorem|lemma)\s+([^\s:({\[]+)", line):
            yield ".".join([*spaces, match[1]])


def printed_axioms(output):
    """Reads the answers of `#print axioms`, which may wrap over lines."""
    for name, _, used in re.findall(
        r"^'([^\n]+)' (does not depend on any axioms|depends on axioms: \[([^\]]*)\])$", output, re.MULTILINE
    ):
        yield name, sorted(filter(None, (axiom.strip() for axiom in used.split(","))))


def audit():
    version = lean("env", "lean", "--version").stdout.strip()
    require(f"version {VERSION}," in version, f"needs Lean {VERSION}, found {version!r}")
    sources = [ROOT / f"{LIBRARY}.lean", *sorted((ROOT / LIBRARY).rglob("*.lean"))]
    texts = {path: path.read_text() for path in sources}
    module = lambda path: ".".join(path.relative_to(ROOT).with_suffix("").parts)

    imported = set(re.findall(r"^import (\S+)", texts[sources[0]], re.MULTILINE))
    missing = {module(path) for path in sources[1:] if path != INDEX} - imported
    require(not missing, f"not imported by {LIBRARY}.lean: {sorted(missing)}")
    declared = []
    for path, text in texts.items():
        code = code_of(text)
        banned = re.search(BANNED, code)
        require(not banned, f"{path.relative_to(ROOT)} uses {banned and banned[0]}")
        declared += theorems(code)
    require(len(declared) == len(set(declared)) > 0, "the sources declare no theorem, or one twice")

    build = lean("build")
    log = build.stdout + build.stderr
    require(build.returncode == 0 and "warning:" not in log, "the build is not clean:\n" + log)

    index = lean("env", "lean", str(INDEX))
    require(index.returncode == 0 and not index.stderr, "the index fails:\n" + index.stdout + index.stderr)
    axioms = dict(printed_axioms(index.stdout))
    unlike = set(declared) ^ set(axioms)
    require(not unlike, f"{INDEX.name} and the sources differ: {sorted(unlike)}")
    for name, used in axioms.items():
        require(ALLOWED.issuperset(used), f"{name} depends on {used}")

    walk = lean("env", "lean", "--stdin", input=WALK)
    require(walk.returncode == 0, "the walk over the compiled modules fails:\n" + walk.stdout + walk.stderr)
    constants = [json.loads(line) for line in walk.stdout.splitlines()]
    for _, (name, (is_axiom, used)) in constants:
        require(not is_axiom and ALLOWED.issuperset(used), f"{name} is an axiom or depends on {used}")
    require(imported <= {name for name, _ in constants}, "the walk missed a module")
    unwalked = set(declared) - {name for _, (name, _) in constants}
    require(not unwalked, f"theorems without a compiled constant: {sorted(unwalked)}")

    require(all(path.read_text() == text for path, text in texts.items()), "a source changed during the audit")
    return {
        "command": "python3 -B lean/audit.py",
        "result": "pass",
        "lean_version": version,
        "theorems": len(axioms),
        "compiled_constants_checked": len(constants),
        "sorry": 0,
        "native_decide": 0,
        "axiom_declarations": 0,
        "axioms_used": sorted({axiom for used in axioms.values() for axiom in used}),
        "modules": {
            str(path.relative_to(ROOT)): {
                "lines": len(text.splitlines()),
                "theorems": len(list(theorems(code_of(text)))),
                "sha256": hashlib.sha256(text.encode()).hexdigest(),
            }
            for path, text in texts.items()
        },
        "axioms_by_theorem": dict(sorted(axioms.items())),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--json", type=Path, help="also write the report to this file")
    options = parser.parse_args()
    try:
        report = json.dumps(audit(), indent=2) + "\n"
    except Failed as failure:
        sys.exit(f"audit failed: {failure}")
    print(report, end="")
    if options.json:
        options.json.write_text(report)


if __name__ == "__main__":
    main()
