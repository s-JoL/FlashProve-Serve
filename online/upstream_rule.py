"""Build a line-oriented wrapper around FL2 0.20.0's unchanged rule::reply.
Reads only public lengths and scores. No model or private tokens are needed.
"""

from pathlib import Path
import subprocess
import sys
import tempfile
import json

REVISION = "c0b901329435f3060a9b98720529ef1d5575ae69"
MODULES = [
    "client/src/road/" + f for f in ("rule.rs", "value.rs", "hash.rs", "alarm.json")
] + ["third_party/blake2/verifier.rs"]
MAIN = """
mod hash;
mod value;
mod rule;
fn main() {
    use std::io::BufRead;
    for line in std::io::stdin().lock().lines(){
        let r=value::Value::read(&line.unwrap()).unwrap();
        let (word,pass)=rule::reply(&r);
        println!("{}\\t{}",pass,word);
    }
}
"""


def run(upstream, records):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        for f in MODULES:
            raw = subprocess.check_output(
                ["git", "-C", str(upstream), "show", REVISION + ":" + f]
            )
            (root / f).parent.mkdir(parents=True, exist_ok=True)
            (root / f).write_bytes(raw)
        main = root / "client/src/road/metrics.rs"
        exe = root / "reply"
        main.write_text(MAIN)
        subprocess.run(
            ["rustc", "--edition=2024", "-A", "dead_code", "-o", str(exe), str(main)],
            check=True,
        )
        lines = []
        for x in records:
            # Only lengths enter the per-reply rule. The reasoning delimiter is a recognized control.
            lines.append(
                json.dumps(
                    dict(
                        prompt=[0] * x["prompt"],
                        reply=[0] * x["tokens"],
                        limit=x["budget"],
                        temperature=0,
                        ending="finished" if x["finish"] == "stop" else "cut at length",
                        cut=False,
                        state="yes",
                        score=x["score"],
                    )
                )
            )
        output = (
            subprocess.check_output(
                [str(exe)], input=("\n".join(lines) + "\n").encode()
            )
            .decode()
            .splitlines()
        )
        if len(output) != len(lines):
            raise ValueError("truncated FL2 classification")
        return [
            dict(passed=p == "true", word=w)
            for p, w in (line.split("\t", 1) for line in output)
        ]


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1], json.load(sys.stdin))))
