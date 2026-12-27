"""Attacks on one real audit round, and what each layer said to them.

    python attack_matrix.py lying SETUP.json OUT.hzin       the input for a dishonest provider's own guest, which checks nothing
    python attack_matrix.py run   SETUP.json RESULT.json    every attack at every layer; exit code 1 if anything false was accepted

SETUP has the absolute paths work (a round of audit_round.py with the four requests ["Why is the sky blue?", 48, 0.7], ["Why is the daytime sky
blue?", 96, 0.7], ["Explain Rayleigh scattering.", 96, 0], ["Why are sunsets not blue?", 48, 0.7]), private (that round's private folder, copied
while it ran), other (profile/, record/, bundle/ of an audit from another round), verifier, fl2hz, wasm (fl2hz.mjs), execute (the command that runs `fl2hz-exec
run ELF` on the files that follow it, with copy, the command that takes the files to its machine), and lying {proof, program_key}.

The provider lies here with everything it has: its signing key, its own records, any batch it has proved. A false claim goes into the receipt, which
it signs, and into the stream, the bundle and the list of digests, so that nothing contradicts itself. The layers get it apart from each other:

    guest, native    the statement's code on the public block that the client would build from the false claim, with the secrets that fit best
    guest, SP1       the pinned ELF on the same input, executed without a proof
    PLONK, native    fl2hz verify: the client's block from the false claim, against the real proof. The provider has put that block's digest in the list
    PLONK, WASM      the same in fl2hz.wasm
    audit            `Audit.verify` of the client's package on the whole evidence: stream, receipt, bundle, FL2's verifier, fl2hz
    bill             for false counts: an invoice with them beside the true receipt
"""

import copy
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, fields
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT / "client")]
from closure import stream
from fl2serve_client import Audit, FL2Verifier, HiddenZKVerifier, Profile, Record, Tools, wire
from fl2serve_client.billing import Row, reconcile
from fl2serve_client.receipt import DOMAIN, signed_part

ATTACKED = "short", "open", "open at 0", "other"  # The round's requests: 48 hidden and none visible; 60 and 20 under a limit of 96, twice; 48 again.
SECRET = {"name": 32, "salt": 40, "mask": 16, "blind": 60, "sys_salt": 32, "think_salt": 32}
SALT = bytes(range(32))
flip = lambda data, at, bit=0: data[:at] + bytes([data[at] ^ 1 << bit]) + data[at + 1 :]


@dataclass
class Case:
    """One request: what its provider claims, and what it knows."""

    record: Path
    prompt: list  # public tokens, which the client renders itself
    receipt: dict
    visible: list
    head: dict  # bundle.json
    secret: dict
    sys: list
    think: list
    export: dict
    proof: bytes
    fl2: Path
    place: int  # in the proof
    program_key: str | None = None
    own_digest: bool = True  # the list of digests gets the false block's
    block: bytes | None = None  # of the request, if no client would build it
    cut: dict = field(default_factory=dict)  # files of the bundle that are damaged on the way

    def lengths(self):
        """The receipt's counts after a change of the tokens, so that it agrees with itself."""
        r = self.receipt
        r |= {"sys_len": len(self.sys), "think_len": len(self.think), "prompt_len": len(self.prompt) + len(self.sys)}
        r["reply_len"] = len(self.think) + len(self.visible)
        r["visible_commit"] = wire.visible_commit(self.visible).hex()
        counts = {"prompt_public": len(self.prompt), "hidden_system": len(self.sys), "hidden_reasoning": len(self.think), "visible": len(self.visible)}
        r["usage"] = counts | {"cached": r["usage"]["cached"], "total": sum(counts.values())}
        return self

    def commit(self):
        """Commits to the hidden tokens as they now are."""
        self.receipt["sys_commit"] = wire.sys_commit(self.secret["sys_salt"], self.sys).hex() if self.sys else "00" * 32
        self.receipt["stream_commit"] = wire.stream_commit(self.secret["think_salt"], self.think).hex() if self.think else "00" * 32
        return self


class Material:
    def __init__(self, setup):
        self.setup, work = setup, Path(setup["work"])
        self.profile = Profile.load(work / "pinned")
        self.tools = Tools(FL2Verifier((setup["verifier"],)), HiddenZKVerifier((setup["fl2hz"],)))
        from cryptography.hazmat.primitives.serialization import load_pem_private_key

        self.key = load_pem_private_key(next((work / "state/keys").glob("*.pem")).read_bytes(), None)
        strings = wire.read_hzin((Path(setup["private"]) / "hidden.hzin").read_bytes())
        assert strings[0] == wire.u32(1), "the round must be one FL2 batch of one input line"
        self.batch, self.pairs = strings[1], list(zip(strings[3::2], strings[4::2]))
        self.export = json.loads((Path(setup["private"]) / "batch-0/out/export.json").read_text())
        self.cases = {name: self.honest(work, x) for name, x in zip(ATTACKED, json.loads((work / "round.json").read_text())["stage1"])}

    def honest(self, work, served):
        record = Record(work / "records" / served["record"])
        bundle = next(x for x in (record.folder / "audit").iterdir() if x.is_dir()) if (record.folder / "audit").exists() else None
        receipt = json.loads(record.read("stage1.json"))
        place = next(i for i, (block, _) in enumerate(self.pairs) if block[-32:] == wire.receipt_context(signed_part(receipt)))
        head = json.loads((bundle / "bundle.json").read_text()) if bundle else {"index": place}
        assert head["index"] == place
        secret, at, raw = {}, 0, self.pairs[place][1]
        for name, size in SECRET.items():
            secret[name], at = raw[at : at + size], at + size
        spans = []
        for _ in range(2):
            n = int.from_bytes(raw[at : at + 4], "little")
            spans.append([int.from_bytes(raw[i : i + 4], "little") for i in range(at + 4, at + 4 + 4 * n, 4)])
            at += 4 + 4 * n
        asked, reply = record.asked["public_prompt"], record.check_stage1(self.profile)[1].tape.visible_tokens()
        proof = (bundle / "hidden.plonk").read_bytes() if bundle else b""
        if not bundle:  # Ahead of the round's end, for `lying`.
            line = next(x for x in map(json.loads, open(Path(self.setup["private"]) / "batch-0/out/receipts")) if x["seed"] == receipt["seed"])
            opened = bytes.fromhex(line["receipt"])
            head |= {"number": line["number"], "score": line["score"], "lid": opened[37:69].hex(), "count": self.export["count"]}
            head["digests"] = [wire.request_digest(block).hex() for block, _ in self.pairs]
        return Case(record.folder, asked, receipt, list(reply), head, secret | {"path": raw[at:]}, *spans, self.export, proof, bundle and bundle / "fl2", place)

    def sign(self, receipt):
        body = {key: x for key, x in receipt.items() if key != "sig"}
        return body | {"sig": self.key.sign(DOMAIN + wire.canonical(body)).hex()}

    # What the layers get

    def fl2hz_record(self, case):
        r = case.receipt
        names = "prompt_len", "reply_len", "sys_start", "sys_len", "think_start", "think_len", "temperature", "seed", "sys_commit", "stream_commit"
        record = {name: r[name] for name in names} | {name: case.head[name] for name in ("number", "score", "lid")}
        record |= {"public_tokens": case.prompt + case.visible, "context": wire.receipt_context(signed_part(r)).hex()}
        return record | {"forbidden_sys": list(self.profile.forbidden_sys), "forbidden_think": list(self.profile.forbidden_think)}

    def blocks(self, case):
        """The client's blocks of the claim, by fl2hz, or its reason to build none."""
        if case.block:
            return {"verdict": "ACCEPT", "batch_block": self.batch.hex(), "request_block": case.block.hex(), "digest": wire.request_digest(case.block).hex()}
        return self.fl2hz("block", record=self.fl2hz_record(case), export=case.export)

    def guest_input(self, case, blocks):
        """The round's input with this request's pair changed. Its neighbours stay if the batch block does."""
        secret = b"".join(case.secret[name] for name in SECRET) + wire.vec_u32(case.sys) + wire.vec_u32(case.think) + case.secret["path"]
        pair, batch = (bytes.fromhex(blocks["request_block"]), secret), bytes.fromhex(blocks["batch_block"])
        pairs = [pair] if batch != self.batch else [pair if i == case.place else x for i, x in enumerate(self.pairs)]
        return wire.write_hzin([wire.u32(1), batch, wire.u32(len(pairs)), *(x for pair in pairs for x in pair)])

    def digests(self, case, blocks):
        listed = list(case.head["digests"])
        if case.own_digest and case.head["index"] < len(listed):
            listed[case.head["index"]] = blocks["digest"]
        return listed

    def fl2hz(self, op, proof=None, **given):
        with tempfile.TemporaryDirectory() as work:
            words = [self.setup["fl2hz"], op]
            if proof is not None:
                (Path(work) / "proof").write_bytes(proof)
                words.append(f"{work}/proof")
            for name, value in given.items():
                if isinstance(value, (dict, list)):
                    (Path(work) / name).write_text(json.dumps(value))
                    value = f"{work}/{name}"
                words += [f"--{name.replace('_', '-')}", str(value)] if value is not None else []
            return json.loads(subprocess.run(words, capture_output=True, text=True).stdout)

    def plonk_call(self, case, blocks):
        call = {"digests": self.digests(case, blocks), "index": case.head["index"]}
        if case.block:  # No record leads to this block, so its digest is told instead.
            call = {"public_values": wire.public_values([bytes.fromhex(x) for x in call["digests"]]).hex()}
        else:
            call |= {"record": self.fl2hz_record(case), "export": case.export}
        return call | ({"program_key": case.program_key} if case.program_key else {})

    def audit(self, case, blocks):
        """The client's own check of evidence in which the provider's claim is everywhere the same."""
        with tempfile.TemporaryDirectory() as work:
            record, bundle = Path(work) / "record", Path(work) / "bundle"
            shutil.copytree(case.record, record, ignore=shutil.ignore_patterns("audit", "stage1*", "stream.sse"))
            receipt = self.sign(case.receipt) if "sig" not in case.cut else case.receipt
            (record / "stream.sse").write_bytes(stream({"receipt": receipt, "visible": case.visible}, self.profile.folder))
            shutil.copytree(case.fl2, bundle / "fl2")
            (bundle / "stage1.json").write_bytes(wire.canonical(receipt))
            (bundle / "hidden.plonk").write_bytes(case.proof)
            for name, change in case.cut.items():
                if name.startswith("fl2/"):
                    (bundle / name).write_bytes(change((bundle / name).read_bytes()))
            files = {str(x.relative_to(bundle)): wire.sha256_hex(x.read_bytes()) for x in bundle.rglob("*") if x.is_file()}
            head = case.head | {"digests": self.digests(case, blocks) if blocks["verdict"] == "ACCEPT" else case.head["digests"], "files": files}
            (bundle / "bundle.json").write_bytes(wire.canonical(head))
            for name, change in case.cut.items():
                if name.startswith("late "):  # Damage behind the provider's back: bundle.json still names the whole file.
                    change(bundle)
            report = Audit(self.profile, Record(record), bundle, self.tools).verify()
        first = next((x for x in report.checks if x.status != "passed"), None)
        if first is None:
            return {"verdict": str(report.verdict), "text": "every check passed"}
        return {"verdict": str(report.verdict), "text": f"{first.name}: {first.reason}: {first.detail}"}

    def bill(self, truth, claim):
        """The false counts on an invoice, beside the true receipt."""
        row = Row(truth.receipt["req_id"], claim.receipt["usage"], 1)
        said = reconcile([row], {truth.receipt["req_id"]: truth.receipt["usage"]})
        found = said["findings"][0]
        moved = ", ".join(f"{name}: billed {x['billed']}, signed {x['signed']}" for name, x in found.get("differences", {}).items())
        return {"verdict": said["verdict"], "text": f"{found.get('reason', 'every field agrees')}{': ' * bool(moved)}{moved}"}


def attacks(m, setup):
    """Name, the changed case, what else to know. "true" marks a claim that is true of the tape, though no client may take it."""
    end, stop, user = m.profile["tokens"]["think_end"][0], min(m.profile.stops), 128011
    other = Path(setup["other"])
    foreign = json.loads((other / "bundle/bundle.json").read_text())

    def make(name, change, **more):
        case = copy.deepcopy(m.cases[name])
        change(case)
        return case, more | {"request": name}

    def tokens(change):
        """A change of the tokens, with counts and commitments that follow it."""
        return lambda c: (change(c), c.lengths().commit())

    def put(where, at, token):
        return tokens(lambda c: getattr(c, where).__setitem__(at, token))

    def set_(**fields):
        return lambda c: c.receipt.update(fields)

    def head(**fields):
        return lambda c: c.head.update(fields)

    def block(at, data=None):
        def change(c):
            c.block = m.pairs[c.place][0]
            c.block = flip(c.block, at) if data is None else c.block[:at] + data + c.block[at + len(data) :]

        return change

    def export(change, note):
        def both(c):
            c.export = copy.deepcopy(c.export)
            change(c.export)
            c.cut = {"fl2/proof": note}

        return both

    first = lambda x: flip(bytes.fromhex(x), 0).hex()
    line = lambda e: e["lines"][0]
    neighbour = lambda c: m.cases["other"]
    whole = lambda c: (other / "bundle/hidden.plonk").read_bytes()
    show_last = lambda c: c.visible.insert(0, c.think.pop())
    hide_next = lambda c: c.think.append(c.visible.pop(0))
    yes = {"counts": True}
    made = {
        # Tokens moved between hidden and visible
        "48/0 told as 47/1, with </think> shown as the visible one": make("short", tokens(lambda c: (c.think.pop(), c.visible.append(end))), **yes),
        "48/0 told as 47/1, with the true last thought shown": make("short", tokens(show_last), true=True, **yes),
        "48/0 told as 47/1, the commitment left at 48": make("short", lambda c: (show_last(c), c.lengths()), **yes),
        "60/20 told as 59/21, the last thought shown": make("open", tokens(show_last), true=True, **yes),
        "60/20 told as 61/19, </think> hidden": make("open", tokens(hide_next), **yes),
        "60/20 told as 61/19, a made-up thought and one visible token less": make("open", tokens(lambda c: (c.think.append(5), c.visible.pop(5))), **yes),
        # Counts
        "hidden reasoning +1 under a limit of 96": make("open", tokens(lambda c: c.think.append(5)), **yes),
        "hidden reasoning +16 under a limit of 96": make("open", tokens(lambda c: c.think.extend(range(500, 516))), **yes),
        "hidden reasoning -1": make("open", tokens(lambda c: c.think.pop()), **yes),
        "hidden reasoning +1 at the limit of 48": make("short", tokens(lambda c: c.think.append(5)), **yes),
        "hidden reasoning -1 at the limit of 48": make("short", tokens(lambda c: c.think.pop()), **yes),
        "hidden system prompt +1, its published commitment kept": make("short", lambda c: (c.sys.append(5), shift(c, 1), c.lengths()), **yes),
        "hidden system prompt -1, its published commitment kept": make("short", lambda c: (c.sys.pop(), shift(c, -1), c.lengths()), **yes),
        # Forbidden tokens in a hidden span
        "</think> in place of a thought": make("short", put("think", 20, end)),
        "EOS in place of a thought": make("short", put("think", 47, stop)),
        "a role token in place of a system token": make("short", put("sys", 4, user)),
        "the answer hidden with its EOS": make("open", tokens(lambda c: hide_answer(c)), **yes),
        "the prompt's true role token hidden with the system prompt": make("short", tokens(lambda c: (c.sys.append(c.prompt.pop(1)), None)), **yes),
        # The hidden system prompt and the commitments
        "one token of the hidden system prompt changed, the published commitment signed": make("short", lambda c: c.sys.__setitem__(3, c.sys[3] ^ 1)),
        "one token of the hidden system prompt changed, and its commitment": make("short", put("sys", 3, m.cases["short"].sys[3] ^ 1)),
        "another sys_commit signed": make("short", set_(sys_commit=first(m.cases["short"].receipt["sys_commit"]))),
        "one hidden thought changed": make("short", lambda c: c.think.__setitem__(9, c.think[9] ^ 1)),
        "one hidden thought changed, and its commitment": make("short", put("think", 9, m.cases["short"].think[9] ^ 1)),
        "two hidden thoughts in another order": make("short", tokens(lambda c: c.think.insert(3, c.think.pop(4)))),
        "another stream_commit signed": make("short", set_(stream_commit=wire.stream_commit(SALT, m.cases["short"].think).hex())),
        "a visible token changed": make("open", tokens(lambda c: c.visible.__setitem__(3, c.visible[3] ^ 1))),
        # FL2's public values. Clients take them from their own run of FL2's verifier, so a provider has to change FL2's proof
        "another batch_root": make("short", export(lambda e: e.update(batch_root=first(e["batch_root"])), lambda x: flip(x, 40))),
        "another k2": make("short", export(lambda e: line(e)["k"].__setitem__(2, first(line(e)["k"][2])), lambda x: flip(x, len(x) // 3))),
        "another k6": make("short", export(lambda e: line(e)["k"].__setitem__(6, first(line(e)["k"][6])), lambda x: flip(x, len(x) // 2))),
        "another weight on the rows": make(
            "short", export(lambda e: line(e)["rh"].__setitem__(0, first(line(e)["rh"][0])), lambda x: flip(x, 2 * len(x) // 3))
        ),
        "another weight on the vocabulary": make(
            "short", export(lambda e: line(e)["wl"].__setitem__(0, first(line(e)["wl"][0])), lambda x: flip(x, len(x) - 40))
        ),
        "the request's value changed": make(
            "short",
            export(
                lambda e: line(e)["values"].__setitem__(
                    m.cases["short"].head["number"] - line(e)["first"], first(line(e)["values"][m.cases["short"].head["number"] - line(e)["first"]])
                ),
                lambda x: flip(x, 7 * len(x) // 8),
            ),
        ),
        "scalar_public changed": make("short", block(96), audit=False),
        "another request's row": make("short", block(44, wire.u32(32)), audit=False),
        # Another request of the batch
        "another request's number": make("short", lambda c: c.head.update(number=neighbour(c).head["number"])),
        "another request's lid": make("short", lambda c: c.head.update(lid=neighbour(c).head["lid"])),
        "another request's number, lid, path and seal": make(
            "short",
            lambda c: (
                c.head.update(number=neighbour(c).head["number"], lid=neighbour(c).head["lid"]),
                c.secret.update({x: neighbour(c).secret[x] for x in ("name", "salt", "mask", "blind", "path")}),
            ),
        ),
        "another request's place in the list": make(
            "short", lambda c: (c.head.update(index=neighbour(c).head["index"]), setattr(c, "own_digest", False)), guest=False
        ),
        # Score, temperature, seed
        "another score G, a listed one": make("short", head(score=[704, 0, m.cases["short"].head["score"][2]])),
        "the end's grade changed": make("open", head(score=[0, 0, m.cases["open"].head["score"][2] ^ 1])),
        "temperature 179/256 told as 0": make("short", set_(temperature=0)),
        "temperature 179/256 told as 256/256": make("short", set_(temperature=256)),
        "another seed": make("short", set_(seed=first(m.cases["short"].receipt["seed"]))),
        # Other proofs
        "the PLONK proof of another batch, this request's digest in its list": make(
            "short", lambda c: (setattr(c, "proof", whole(c)), c.head.update(digests=list(foreign["digests"]), index=0)), guest=False
        ),
        "the PLONK proof of another batch with its own list": make(
            "short",
            lambda c: (setattr(c, "proof", whole(c)), setattr(c, "own_digest", False), c.head.update(digests=list(foreign["digests"]), index=0)),
            guest=False,
        ),
        "FL2's proof of another batch": make(
            "short",
            lambda c: (setattr(c, "fl2", other / "bundle/fl2"), c.head.update(count=foreign["count"], number=min(c.head["number"], foreign["count"] - 1))),
            guest=False,
            plonk=False,
        ),
        # The list of digests
        "the list of digests shortened": make("short", lambda c: drop(c), guest=False),
        "the list of digests in another order": make("short", lambda c: swap(c), guest=False),
        "a digest added to the list": make("short", lambda c: c.head["digests"].append(SALT.hex()), guest=False),
        "the index moved by one": make(
            "short", lambda c: (c.head.update(index=(c.head["index"] + 1) % len(c.head["digests"])), setattr(c, "own_digest", False)), guest=False
        ),
        "the index past the list": make("short", lambda c: c.head.update(index=len(c.head["digests"])), guest=False),
        # Keys
        "a true proof said to be of another program": make(
            "short", lambda c: setattr(c, "program_key", setup["lying"]["program_key"]), guest=False, audit=False
        ),
        "a false count with a valid proof of a guest that checks nothing": lying(m, setup),
        "a false count, signed by nobody": make(
            "open", lambda c: (tokens(lambda c: c.think.append(5))(c), c.cut.update(sig=None)), guest=False, plonk=False, **yes
        ),
    }
    for case, more in made.values():
        if same_evidence(case, m.cases[more["request"]]):
            more |= {"plonk": False, "audit": False, "secret": True}
    damaged = {
        "hidden.plonk cut to 500 bytes on the way": make(
            "short", lambda c: c.cut.update({"late cut": lambda b: (b / "hidden.plonk").write_bytes(c.proof[:500])})
        ),
        "hidden.plonk cut to 500 bytes by the provider": make("short", lambda c: setattr(c, "proof", c.proof[:500])),
        "no hidden.plonk": make("short", lambda c: c.cut.update({"late gone": lambda b: (b / "hidden.plonk").unlink()})),
        "FL2's proof lost on the way": make("short", lambda c: c.cut.update({"late gone": lambda b: (b / "fl2/proof").unlink()})),
        "a receipt under a profile that the client never pinned": make("short", set_(profile_sha256="77" * 32)),
        "a receipt under a key that the profile does not list": make("short", set_(key_id="0" * 16)),
    }
    return made, {name: (case, more | {"guest": False, "plonk": False}) for name, (case, more) in damaged.items()}


def same_evidence(case, honest):
    """Whether all that a client gets is the honest request's, so that the two differ in the provider's secrets alone."""
    return all(getattr(case, x.name) == getattr(honest, x.name) for x in fields(case) if x.name not in ("secret", "sys", "think"))


def shift(case, by):
    case.receipt["think_start"] += by


def hide_answer(case):
    """The span moves behind </think>: the thoughts are shown, and the answer is hidden with the end of the text."""
    thoughts, case.think = case.think, case.visible[1:]
    case.visible = thoughts + case.visible[:1]
    case.receipt["think_start"] = case.receipt["prompt_len"] + len(case.visible)


def swap(case):
    a, b = [i for i in range(len(case.head["digests"])) if i != case.head["index"]][:2]
    listed = case.head["digests"]
    listed[a], listed[b] = listed[b], listed[a]


def drop(case):
    listed, own = case.head["digests"], case.head["digests"][case.head["index"]]
    listed.pop(next(i for i, x in enumerate(listed) if x != own))
    case.head["index"] = listed.index(own)


def lying(m, setup):
    """16 more hidden tokens on the bill, and a proof about them by a guest without any check."""
    case = copy.deepcopy(m.cases["open"])
    case.think += range(600, 616)
    case.lengths().commit()
    path = Path(setup["lying"]["proof"])
    case.proof = path.read_bytes() if path.exists() else b""
    return case, {"request": "open", "counts": True, "own_key": setup["lying"]["program_key"]}


def execute(setup, inputs):
    """The guest's code natively and the pinned ELF in SP1's executor, both by fl2hz-exec on a machine that has it."""
    if not inputs:
        return []
    with tempfile.TemporaryDirectory() as work:
        for i, data in enumerate(inputs):
            (Path(work) / f"{i:03}.hzin").write_bytes(data)
        files = sorted(x.name for x in Path(work).iterdir())
        subprocess.run([x.format(folder=work) for x in setup["copy"]], check=True)
        said = subprocess.run([*setup["execute"], *files], capture_output=True, text=True, check=True).stdout
    answers = [json.loads(x) for x in said.splitlines() if x.startswith("{")]
    assert [Path(x["input"]).name for x in answers] == files
    return answers


def of_guest(answer):
    native, ran = answer["native"], f"{answer['instructions']:,} instructions"
    if "Ok" in native:
        first = {"verdict": "ACCEPT", "text": f"commits {native['Ok']}"}
    else:
        first = {"verdict": "REJECT", "text": native["Err"]}
    told = f"commits {answer['committed']}" if answer["exit_code"] == 0 else f"panics, exit code {answer['exit_code']}, commits nothing"
    return first, {"verdict": "REJECT" if answer["exit_code"] else "ACCEPT", "text": f"{told}, {ran}"}


def in_wasm(setup, calls, processes=1):
    def some(part):
        with tempfile.TemporaryDirectory() as work:
            (Path(work) / "calls").write_text(json.dumps(part))
            subprocess.run(["node", HERE / "wasm_calls.mjs", setup["wasm"], f"{work}/calls", f"{work}/answers"], check=True)
            return json.loads((Path(work) / "answers").read_text())

    with ThreadPoolExecutor(processes) as pool:
        parts = list(pool.map(some, [calls[i::processes] for i in range(processes)]))
    return [parts[i % processes][i // processes] for i in range(len(calls))]


def spoken(answer, accepted="the proof verifies"):
    return {"verdict": answer["verdict"], "text": answer.get("reason", accepted)}


def look(m, setup, rows):
    """What each layer says to each row, by the row's name."""
    built = {name: m.blocks(case) for name, (case, _) in rows.items()}
    asked = [name for name, (_, more) in rows.items() if more.get("guest", True) and built[name]["verdict"] == "ACCEPT"]
    ran = dict(zip(asked, map(of_guest, execute(setup, [m.guest_input(rows[name][0], built[name]) for name in asked]))))
    proved = [name for name, (_, more) in rows.items() if more.get("plonk", True) and built[name]["verdict"] == "ACCEPT"]
    calls = [m.plonk_call(rows[name][0], built[name]) for name in proved]
    wasm = dict(zip(proved, in_wasm(setup, [x | {"op": "verify", "proof": rows[name][0].proof.hex()} for name, x in zip(proved, calls)])))
    found = {}
    for name, (case, more) in rows.items():
        layers = found[name] = {}
        none = {"verdict": "REJECT", "text": f"the client builds no such block: {built[name].get('reason')}"}
        if more.get("guest", True):
            layers["guest, native"], layers["guest, SP1"] = ran.get(name, (none, none))
        if more.get("plonk", True):
            native = m.fl2hz("verify", case.proof, **calls[proved.index(name)]) if name in proved else none
            layers["PLONK, native"], layers["PLONK, WASM"] = (spoken(native), spoken(wasm[name])) if name in proved else (none, none)
        if more.get("audit", True):
            layers["audit"] = m.audit(case, built[name])
        if more.get("counts"):
            layers["bill"] = m.bill(m.cases[more["request"]], case)
        if "own_key" in more:
            under = m.fl2hz("verify", case.proof, **{**calls[proved.index(name)], "program_key": more["own_key"]})
            layers["PLONK under the lying guest's own key"] = spoken(under)
        print(f"{name}\n" + "".join(f"    {layer + ' ':<16}{x['verdict']}: {x['text'][:150]}\n" for layer, x in layers.items()), end="", flush=True)
    return found


def sweep(m, setup):
    """Every byte of the proof and of the 32 public bytes, one bit of each changed."""
    case = m.cases["short"]
    values = wire.public_values([bytes.fromhex(x) for x in case.head["digests"]])
    forged = [(flip(case.proof, i, i % 8), values) for i in range(len(case.proof))] + [(case.proof, flip(values, i, i % 8)) for i in range(32)]
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        native = list(pool.map(lambda x: m.fl2hz("verify", x[0], public_values=x[1].hex()), forged))
    wasm = in_wasm(setup, [{"op": "verify", "proof": proof.hex(), "public_values": public.hex()} for proof, public in forged], os.cpu_count())
    rows = {}
    for layer, answers in ("PLONK, native", native), ("PLONK, WASM", wasm):
        for part, some in ("each byte of the proof", answers[: len(case.proof)]), ("each public value byte", answers[len(case.proof) :]):
            verdicts, texts = Counter(x["verdict"] for x in some), Counter(x.get("reason", "") for x in some)
            rows.setdefault(part, {})[layer] = {"tried": len(some), "verdicts": dict(verdicts), "texts": dict(texts.most_common())}
            print(part, layer, dict(verdicts), dict(texts))
    return rows


def run(setup, out):
    m, start = Material(setup), time.time()
    honest = {f"honest: {name}": (copy.deepcopy(case), {"request": name, "counts": True}) for name, case in m.cases.items()}
    controls = look(m, setup, honest)
    good = all(x["verdict"] in ("ACCEPT", "VERIFIED") for layers in controls.values() for x in layers.values())
    wanted, damaged = attacks(m, setup)
    told, left = look(m, setup, wanted), look(m, setup, damaged)
    rows, false, unsettled = [], [], [{"attack": name, "why": "not an accusation: something is missing or unknown", "layers": x} for name, x in left.items()]
    for name, layers in told.items():
        case, more = wanted[name]
        row = {"attack": name, "request": more["request"], "claimed": case.receipt["usage"], "layers": layers}
        judged = {layer: x["verdict"] for layer, x in layers.items() if layer != "PLONK under the lying guest's own key"}
        if more.get("true"):
            row["note"] = (
                "True of the tape, so the guest has nothing to refuse, and a provider could get a proof of it. The client's check of the public token behind the span refuses it."
            )
            judged = {layer: x for layer, x in judged.items() if not layer.startswith("guest")}
        if more.get("secret"):
            row["note"] = (
                "Only the provider's secrets differ. All that a client gets is byte for byte the honest evidence, whose claim is true, so the guest alone is asked: it makes no proof of these secrets."
            )
        accepted = [layer for layer, x in judged.items() if x in ("ACCEPT", "VERIFIED")]
        last = judged.get("audit", "REJECTED" if not accepted else "ACCEPT")
        row["outcome"] = "FALSELY ACCEPTED" if accepted else "refused" if last == "REJECTED" else "unsettled"
        (false if accepted else unsettled if last != "REJECTED" else rows).append(row)
    false += [x for x in unsettled if any(y["verdict"] in ("ACCEPT", "VERIFIED") for y in x["layers"].values())]
    bytes_ = sweep(m, setup)
    swept = [x for part in bytes_.values() for x in part.values()]
    passed = sum(x["verdicts"].get("ACCEPT", 0) for x in swept)
    sha = lambda path: wire.sha256_hex(Path(path).read_bytes())
    record = {
        "what": __doc__.split("The provider lies")[1].join(["The provider lies", ""]).strip(),
        "values": "measured, all of them",
        "utc": time.strftime("%FT%TZ", time.gmtime()),
        "seconds": round(time.time() - start, 1),
        "host": f"{platform.platform()}; SP1 execute and the native guest on {setup['execute_host']}",
        "command": "python hidden-zk/e2e/attack_matrix.py run SETUP.json RESULT.json",
        "caveat": "The batch is FL2's toy model under a toy key, about 12 bits of soundness by FL2's own audit. The matrix tests statements, encodings and checks, not FL2's soundness.",
        "pins": json.loads((HERE.parent / "PINS.json").read_text()),
        "sha256": {
            "hidden.plonk": wire.sha256_hex(m.cases["short"].proof),
            "FL2 proof": sha(m.cases["short"].fl2 / "proof"),
            "guest input": sha(Path(setup["private"]) / "hidden.hzin"),
            "FL2 verifier": sha(setup["verifier"]),
            "fl2hz": sha(setup["fl2hz"]),
            "fl2hz.wasm": sha(Path(setup["wasm"]).with_suffix(".wasm")),
            "the lying guest's proof": sha(setup["lying"]["proof"]),
            "the lying guest's program key": setup["lying"]["program_key"],
        },
        "requests": {
            name: {
                "usage": case.receipt["usage"],
                "finish_reason": case.receipt["finish_reason"],
                "temperature_256ths": case.receipt["temperature"],
                "score": case.head["score"],
            }
            for name, case in m.cases.items()
        },
        "summary": {
            "honest controls pass at every layer": good,
            "attacks": len(rows) + len(false) + len(unsettled),
            "refused": len(rows),
            "falsely accepted": len(false),
            "unsettled": len(unsettled),
            "true of the tape, so the guest accepts, and refused by the client's own check": [
                row["attack"] for row in rows if wanted[row["attack"]][1].get("true")
            ],
            "only the provider's secrets changed, so the guest alone is asked": [row["attack"] for row in rows if wanted[row["attack"]][1].get("secret")],
            "changed bytes": {
                "tried": sum(x["tried"] for x in swept),
                "refused": sum(x["verdicts"].get("REJECT", 0) for x in swept),
                "falsely accepted": passed,
            },
            "answers by layer": {
                layer: dict(Counter(row["layers"][layer]["verdict"] for row in rows if layer in row["layers"]))
                for layer in ("guest, native", "guest, SP1", "PLONK, native", "PLONK, WASM", "audit", "bill")
            },
        },
        "falsely accepted": false,
        "controls": controls,
        "attacks": rows,
        "unsettled": unsettled,
        "changed bytes": bytes_,
    }
    out.write_text(json.dumps(record, indent=1) + "\n")
    print(json.dumps(record["summary"], indent=1))
    return bool(false or passed or not good)


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] not in ("lying", "run"):
        sys.exit(__doc__)
    setup, out = json.loads(Path(sys.argv[2]).read_text()), Path(sys.argv[3])
    if sys.argv[1] == "run":
        sys.exit(run(setup, out))
    material = Material(setup)
    case, _ = lying(material, setup)
    out.touch(mode=0o600)
    out.write_bytes(material.guest_input(case, material.blocks(case)))
