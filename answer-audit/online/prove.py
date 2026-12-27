"""Provider-only step. Retain openings in the isolated workspace until successful verification."""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from decision import GUEST, ensure, read, statement
from fl2serve.audit import Pool, secrets_of
from fl2serve.store import find
from fl2serve.wire import context, pack, proof_digest, request_digest, u32, write_hzin
from fl2serve.witness import Opened, tape_of
from fl2serve_client.scalar import Weights, hidden_sum_turn, scalar_public_turn
from fl2serve_client.tools import read_export
from fl2serve_client.wire import SYSTEM, THOUGHT, P, request_block_2

LOCKS = Path(os.environ["LOCKS"])
PROVIDER = Path(os.environ["PROVIDER"])
WORK = Path(sys.argv[1])
OUT = WORK / "out"


def records():
    home = WORK.parent.parent
    profile = read(home / "profile/profile.json")
    rows = []
    con = sqlite3.connect((home / "state/private.db").as_uri() + "?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        for task in read(WORK / "jobs.json"):
            s = find(con, task["id"])
            ensure(
                s is not None and s.client == "customer" and s.req_id == task["id"],
                "missing receipt",
            )
            r = s.signed
            t, hidden = tape_of(s)
            t = replace(
                t, public_tokens=(profile["fl2"]["start_token"], *t.public_tokens[1:])
            )
            choice = task["choice"]
            if "scopes" in task:
                from comparison import construct as make

                scopes = task["scopes"]
            else:
                make = statement
                scopes = [choice] if choice is None else [choice, [choice[0], None]]
            for choice in scopes:
                turn = make(t, r, choice)
                tokens = (s.prompt + s.reply)[: turn.length]
                if isinstance(choice, list) and choice[1] is not None:
                    tokens[-1] = choice[1]
                tokens[0] = profile["fl2"]["start_token"]
                cut = replace(
                    s, prompt=tokens[: turn.prompt_len], reply=tokens[turn.prompt_len :]
                )
                rows.append((s, cut, hidden, turn, choice))
    finally:
        con.close()
    return profile, rows


def prove_model():
    profile, rows = records()
    with (WORK / "requests").open("x") as file:
        for s, c, _, _, _ in rows:
            r = s.signed
            file.write(
                json.dumps(
                    dict(
                        prompt=c.prompt,
                        reply=c.reply,
                        temperature=r["temperature"],
                        seed=r["seed"],
                        stops=profile["tokens"]["stop"],
                    )
                )
                + "\n"
            )
    (WORK / "times").mkdir()
    env = os.environ
    ensure(not (Path(env["SITE"]) / "private/HALTED").exists(), "site halted")
    subprocess.run(
        [
            sys.executable,
            PROVIDER / "engine/prove_site.py",
            WORK / "requests",
            OUT,
            "--fl2",
            env["FL2"],
            "--site",
            env["SITE"],
            "--tokens",
            "996",
            "--numbered",
            "--without-ecc",
            "--python",
            env["FL2_PY"],
            "--meter",
            sys.executable,
            "--lock",
            LOCKS / "ram.lock",
            "--lock",
            LOCKS / "gpu.lock",
            "--times",
            WORK / "times",
        ],
        check=True,
    )


def build():
    profile, rows = records()
    sets = SimpleNamespace(
        **{k: tuple(profile[k]) for k in ("forbidden_sys", "forbidden_think")}
    )
    export = json.loads((OUT / "export.json").read_bytes())
    lines = [json.loads(x) for x in (OUT / "receipts").read_bytes().splitlines()]
    groups, texts, secrets = {}, {}, set()
    members, matched = [], []
    for s, cut, hidden, turn, choice in rows:
        line = Pool.own_line(lines, cut)
        members.append(s)
        matched.append(line)
        secrets.update(secrets_of(s, line))
        opened = Opened.of(bytes.fromhex(line["receipt"]))
        facts = read_export(export, opened.number, sets, True)
        if facts.depths is None or facts.shared(opened.number):
            raise ValueError("expected independent slots")
        groups.setdefault(facts.batch.block(), []).append(
            (s, hidden, choice, turn, line["score"], opened, facts)
        )
    if lines or len(members) != len(rows):
        raise ValueError("missing receipt")
    strings, manifest, digests = [], [], []
    for block, group in groups.items():
        strings += [block, u32(len(group))]
        weights = Weights(group[0][-1].batch)
        for s, hidden, kind, turn, score, op, f in group:
            n = op.number
            row, val = f.row0(n), f.value(n)
            scalar = scalar_public_turn(
                f.batch, turn, score, row, 0, f.closing_lag, weights
            )
            extra = hidden_sum_turn(f.batch, turn, sum(hidden, []), row, 0, weights)
            if (scalar + extra + int.from_bytes(op.mask, "little") - val) % P:
                raise ValueError("statement mismatch")
            own = request_block_2(
                f.batch.digest(),
                n,
                row,
                0,
                op.lid,
                val,
                scalar,
                turn,
                context(s.signed),
            )
            picks = []
            for t, salt, span in (
                (SYSTEM, s.sys_salt, hidden[0]),
                (THOUGHT, s.think_salt, hidden[1]),
            ):
                entry = (
                    u32(t) + salt + u32(len(span)) + pack(token for _, token in span)
                )
                picks.append(texts.setdefault(entry, len(texts)))
            # The guest consumes one vector for the entire opening, including its path.
            secret = b"".join(
                [op.name, op.salt, op.mask, op.blind, u32(len(picks), *picks), op.path]
            )
            strings += [own, secret]
            digests.append(request_digest(own))
            manifest.append(
                dict(id=s.req_id, choice=kind, number=n, score=score, lid=op.lid.hex())
            )
    data = write_hzin([u32(len(texts)), *texts, u32(len(groups)), *strings])
    return data, proof_digest(digests), manifest, members, matched, secrets


def main():
    os.umask(0o077)
    if not (OUT / "times.json").exists():
        prove_model()
    data, digest, manifest, members, matched, secrets = build()
    print("reconstructed", len(manifest), "openings", flush=True)
    h = WORK / "hz"
    h.mkdir(exist_ok=True)
    for name in ("PINS.json", "prove_chat.sh", "nested-guest"):
        shutil.copy2(Path(os.environ["NESTED"]) / name, h / name)
    env = dict(
        os.environ,
        H=str(h),
        SP1=os.environ["SP1"],
        LOCK=str(LOCKS / "gpu.lock"),
        THREADS="32",
        PROVER_BIN=os.environ["PROVER_BIN"],
    )
    with tempfile.TemporaryDirectory(dir="/dev/shm") as folder:
        path = Path(folder) / "input.hzin"
        path.write_bytes(data)
        with (WORK / "hidden.log").open("ab") as log:
            subprocess.run(
                [
                    "flock",
                    LOCKS / "ram.lock",
                    "bash",
                    PROVIDER / "engine/live/hide_nested.sh",
                    path,
                    WORK / "hidden.plonk",
                    GUEST,
                ],
                env=env,
                check=True,
                stdout=log,
                stderr=log,
            )
    result = subprocess.check_output(
        [
            Path(os.environ["FL2HZ"]),
            "verify",
            WORK / "hidden.plonk",
            "--public-values",
            digest.hex(),
            "--program-key",
            GUEST,
        ]
    )
    if json.loads(result)["verdict"] != "ACCEPT":
        raise RuntimeError("guest rejected")
    dest = WORK / "checked"
    dest.mkdir()
    Pool.release(OUT, dest / "fl2", members, matched)
    shutil.copyfile(WORK / "hidden.plonk", dest / "hidden.plonk")
    (dest / "views.json").write_text(json.dumps(manifest))
    for path in filter(Path.is_file, dest.rglob("*")):
        raw = path.read_bytes()
        if any(x in raw or x.hex().encode() in raw for x in secrets):
            raise ValueError("private material")
    dest.rename(WORK / "public")
    for name in [WORK / "requests", OUT / "receipts"]:
        name.unlink(missing_ok=True)
    print("guest accepted and output screened", flush=True)


if __name__ == "__main__":
    main()
