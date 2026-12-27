"""Plants faults in temporary copies of the proofs and checks that lean/audit.py refuses each one."""

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TAPE, INDEX = "FlashProveServe/Tape.lean", "FlashProveServe/CheckAxioms.lean"
EXTRA = "FlashProveServe/Extra.lean"
# An axiom that enters without the keyword.
HOLE = {
    "FlashProveServe.lean": "import FlashProveServe.Extra\n",
    EXTRA: """import Lean
run_cmd Lean.Elab.Command.liftCoreM <| Lean.addDecl (.axiomDecl
  { name := `FlashProveServe.hole, levelParams := [], type := .const ``False [], isUnsafe := false })
""",
}


def theorem(proof, statement="1 = 2"):
    return {
        TAPE: f"\ntheorem FlashProveServe.planted : {statement} := {proof}\n",
        INDEX: "\n#print axioms FlashProveServe.planted\n",
    }


# What is appended to which file, and what the audit must say.
FAULTS = {
    "nothing": ({}, None),
    "sorry": (theorem("by sorry"), "uses sorry"),
    "native_decide": (theorem("by native_decide", "2 ^ 20 = 1048576"), "uses native_decide"),
    "axiom": ({TAPE: "\naxiom planted : 1 = 2\n"}, "uses axiom"),
    "sorry behind a nested comment": (
        {TAPE: "\n/- /- -/ -/ theorem FlashProveServe.planted : 1 = 2 := by sorry\n"},
        "uses sorry",
    ),
    "axiom that no word gives away": (
        {
            **HOLE,
            EXTRA: HOLE[EXTRA] + "theorem FlashProveServe.planted : 1 = 2 := FlashProveServe.hole.elim\n",
            INDEX: "\n#print axioms FlashProveServe.planted\n",
        },
        "planted depends on ['FlashProveServe.hole']",
    ),
    "the same axiom, used by no theorem": (HOLE, "FlashProveServe.hole is an axiom"),
    "theorem missing from the index": (
        {TAPE: "\ntheorem FlashProveServe.planted : 1 = 1 := rfl\n"},
        "the sources differ",
    ),
    "module that nobody imports": (
        {EXTRA: "theorem FlashProveServe.planted : 1 = 1 := rfl\n"},
        "not imported",
    ),
    "false theorem": (theorem("by decide"), "the build is not clean"),
}


def main():
    wrong = 0
    for fault, (additions, answer) in FAULTS.items():
        with tempfile.TemporaryDirectory() as folder:
            copy = Path(folder) / "lean"
            shutil.copytree(ROOT, copy)
            for name, text in additions.items():
                with (copy / name).open("a") as file:
                    file.write(text)
            run = subprocess.run([sys.executable, "-B", copy / "audit.py"], capture_output=True, text=True)
        good = run.returncode == 0 if answer is None else run.returncode == 1 and answer in run.stderr
        wrong += not good
        print(f"{'ok  ' if good else 'FAIL'} {fault}: exit {run.returncode} {run.stderr.strip()[:160]}")
    sys.exit(wrong > 0)


if __name__ == "__main__":
    main()
