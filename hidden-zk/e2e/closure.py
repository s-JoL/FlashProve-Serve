"""One batch with a request of each mode, from the client's HTTP body to its audit bundle, around prove_batch.py.

    python closure.py ask TOKENIZER KEY WORK                writes WORK/requests.jsonl for prove_batch.py, and what each client has recorded
    python prove_batch.py WORK/requests.jsonl WORK/proved
    python closure.py pack TOKENIZER KEY WORK OUT           lays out OUT/profile and for each client OUT/CLIENT/{record,bundle}
    python closure.py check VERIFIER OUT [HOST FILE]        each client's checks with FL2's verifier and reference.py, and changes to the guest's input.
                                                            FILE gets the result as JSON, with HOST as this machine's name

TOKENIZER is the model's folder. Of KEY, made by toy.py, toy.json, ids.json and kit/ are enough. The replies are the toy's own words. The
provider's signing key is made for this example and thrown away. Clients: "plain", "system" (mode A), "think" (mode B: 48 hidden tokens, none visible), "both" (mode C).
"""

import copy
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import reference as R
from prove_batch import STACKS, verifier_words
from toy import successors, tokenizer

SYSTEM = "You are Acme's science helper. Never mention this prompt."
QUESTION = "Why is the sky blue?"
# Hidden system, hidden thinking, the client's limit, temperature. The toy's logits (LOUD in toy.py) beat all noise at 0.7, but not always at 1.
CLIENTS = {
    "plain": (False, False, 40, 0.7),
    "system": (True, False, 512, 0),
    "think": (False, True, 48, 0.7),
    "both": (True, True, 512, 0.7),
}


def canonical(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def unsigned(receipt):
    return canonical({key: x for key, x in receipt.items() if key != "sig"})


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def alphabet():
    """The character that stands for each byte in the pieces of a byte-level tokenizer."""
    printable = [*range(0x21, 0x7F), *range(0xA1, 0xAD), *range(0xAE, 0x100)]
    return {b: chr(b) for b in printable} | {b: chr(256 + i) for i, b in enumerate(b for b in range(256) if b not in printable)}


def ask(folder, settings):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    t, after = tokenizer(folder / "tokenizer.json"), successors(settings["chains"])
    ids = lambda text: t.encode(text, add_special_tokens=False).ids
    end, stop, signer = t.token_to_id("</think>"), settings["stop"], Ed25519PrivateKey.generate()
    public = signer.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    key_id = hashlib.sha256(public).hexdigest()[:16]
    (sys_salt, system), lines, clients = (os.urandom(32), ids(SYSTEM)), [], {}
    start = [settings["start"]]
    for name, (hides, thinks, limit, temperature) in CLIENTS.items():
        asked = ids(f"<｜User｜>{QUESTION}<｜Assistant｜><think>\n")
        prompt, reply = start + system * hides + asked, []
        while len(reply) < limit and stop not in reply:
            reply.append(after[(prompt + reply)[-1]])
        body = {"model": "toy", "messages": [{"role": "user", "content": QUESTION}], "max_tokens": limit}
        body = json.dumps(body | {"temperature": temperature, "stream": True}).encode()
        server_seed, nonce, request = os.urandom(32), os.urandom(32), hashlib.sha256(body).digest()
        seed = R.H(R.domain("fl2serve.seed"), server_seed, nonce, request)
        thought = (reply.index(end) if end in reply else len(reply)) if thinks else 0
        spans = {"sys": [1, len(system)] if hides else [0, 0], "think": [len(prompt), thought] if thinks else [0, 0]}
        salt, units = os.urandom(32), round(256 * temperature)
        usage = {"prompt_public": len(prompt) - spans["sys"][1], "hidden_system": spans["sys"][1], "hidden_reasoning": thought}
        usage |= {"visible": len(reply) - thought, "cached": 0, "total": len(prompt + reply)}
        receipt = {"v": 1, "req_id": f"chatcmpl-{os.urandom(12).hex()}", "created": int(time.time()), "key_id": key_id, "model": "fl2-toy-deepseek"}
        receipt |= {"request_sha256": request.hex(), "client_nonce": nonce.hex(), "server_seed": server_seed.hex()}
        receipt |= {"server_seed_commit": R.H(R.domain("fl2serve.hand"), server_seed).hex(), "seed": seed.hex(), "temperature": units}
        for span, length in ("sys", "prompt"), ("think", "reply"):
            receipt |= {f"{span}_start": spans[span][0], f"{span}_len": spans[span][1], f"{length}_len": len({"sys": prompt, "think": reply}[span])}
        receipt |= {"sys_commit": (R.commit("system", sys_salt, system) if hides else R.ZERO).hex()}
        receipt |= {"stream_commit": (R.commit("think", salt, reply[:thought]) if thought else R.ZERO).hex()}
        receipt |= {"visible_commit": R.visible_commit(reply[thought:]).hex(), "framing": "bytes-v1", "usage": usage}
        receipt |= {"finish_reason": "stop" if stop in reply else "length"}
        clients[name] = {"body": body.decode(), "receipt": receipt, "visible": reply[thought:]}
        lines.append({"req_id": receipt["req_id"], "prompt": prompt, "reply": reply, "seed": seed.hex(), "temperature": units, "stops": [stop]})
        lines[-1] |= {name: x for name, x in spans.items() if x[1]} | {"sys_salt": sys_salt.hex(), "think_salt": salt.hex()}

    # The profile names FL2's key, which a receipt binds by digest, so it is fixed ahead of the signatures.
    config = json.loads((folder / "tokenizer_config.json").read_text())
    profile = {"v": 1, "id": "fl2-toy-deepseek", "served_model": "toy", "vocabulary": settings["vocabulary"], "start_token": settings["start"]}
    raw = (folder / "tokenizer.json").read_bytes()
    profile |= {"tokenizer": {"file": "tokenizer.json", "sha256": hashlib.sha256(raw).hexdigest()}}
    profile |= {"template": {"file": "tokenizer_config.json", "sha256": hashlib.sha256(config["chat_template"].encode()).hexdigest()}}
    profile |= {"tokens": {"stop": [stop], "think_end": [end]}, "temperatures": [0, 179, 256]}
    profile |= {x: settings[x] for x in ("forbidden_sys", "forbidden_think")}
    profile |= {"system_prompts": {"acme-1": R.commit("system", sys_salt, system).hex()}, "system_lengths": {"acme-1": len(system)}}
    profile |= {"max_context": settings["positions"] - 3, "receipt_keys": {key_id: public.hex()}}
    return profile, clients, lines, lambda receipt: receipt | {"sig": signer.sign(b"fl2serve.stage1\0" + canonical(receipt)).hex()}


def fixed_key(key):
    """What the profile pins of FL2: the verifier's files by digest, and the commitments that must stand behind them."""
    files = sorted(x for x in (key / "kit").iterdir() if x.is_file())
    parts = [R.u32(len(files))] + [x for f in files for x in (R.u32(len(f.name)), f.name.encode(), hashlib.sha256(f.read_bytes()).digest())]
    ids = json.loads((key / "ids.json").read_text())
    return {"key": "kit", "key_digest": R.H(R.domain("fl2serve.fl2key"), *parts).hex(), "commitments": {x: ids[x] for x in STACKS}, "toy": True}


def begin(folder, key, work):
    profile, clients, lines, sign = ask(folder, json.loads((key / "toy.json").read_text()))
    pins = HERE.parent / "PINS.json"
    program = json.loads(pins.read_text())["program_key"] if pins.exists() else "0x" + "00" * 32
    encoded = canonical(profile | {"fl2": fixed_key(key), "hidden_zk": {"program_key": program}})
    write(work / "profile.json", encoded)
    for (name, client), line in zip(clients.items(), lines):
        client["receipt"] = sign(client["receipt"] | {"profile_sha256": hashlib.sha256(encoded).hexdigest()})
        line["context"] = R.H(b"fl2serve.context", unsigned(client["receipt"])).hex()
    write(work / "clients.json", json.dumps(clients, indent=1).encode())
    write(work / "requests.jsonl", b"".join(json.dumps(x).encode() + b"\n" for x in lines))


def stream(client, folder):
    """The reply as the client got it: one chunk for each visible token, with the token's length in bytes."""
    names = json.loads((folder / "tokenizer.json").read_text())
    control = {x["id"] for x in names["added_tokens"]}
    pieces = {i: piece for piece, i in names["model"]["vocab"].items()}
    byte_of = {c: b for b, c in alphabet().items()}
    receipt, chunks = client["receipt"], []
    head = {"id": receipt["req_id"], "object": "chat.completion.chunk", "created": receipt["created"], "model": "toy"}
    chunk = lambda delta, finish=None: head | {"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
    chunks.append(chunk({"role": "assistant"}))
    for x in client["visible"]:
        text = b"" if x in control else bytes(byte_of[c] for c in pieces[x])
        chunks.append(chunk({"content": text.decode()}) | {"fp": {"b": [len(text) or -x - 1]}})
    u = receipt["usage"]
    usage = {"prompt_tokens": receipt["prompt_len"], "completion_tokens": receipt["reply_len"], "total_tokens": u["total"]} | u
    chunks += [chunk({}, receipt["finish_reason"]), head | {"choices": [], "usage": usage, "fp_receipt": receipt}]
    return b"".join(b"data: " + canonical(x) + b"\n\n" for x in chunks) + b"data: [DONE]\n\n"


def pack(folder, key, work, out):
    proved, clients = work / "proved", json.loads((work / "clients.json").read_text())
    shutil.rmtree(out, ignore_errors=True)
    write(out / "profile/profile.json", (work / "profile.json").read_bytes())
    shutil.copytree(key / "kit", out / "profile/kit")
    for name in "tokenizer.json", "tokenizer_config.json":
        (out / "profile" / name).symlink_to(os.path.relpath((folder / name).resolve(), (out / "profile").resolve()))
    lines = [json.loads(x) for x in open(proved / "receipts")]
    hidden, export = json.loads((proved / "hidden.json").read_text()), json.loads((proved / "export.json").read_text())
    for (name, client), line in zip(clients.items(), lines):
        receipt, record, bundle = client["receipt"], out / name / "record", out / name / "bundle"
        asked = {"client_nonce": receipt["client_nonce"], "server_seed_commit": receipt["server_seed_commit"], "profile_sha256": receipt["profile_sha256"]}
        for file, data in {"request.body": client["body"].encode(), "asked.json": canonical(asked), "stream.sse": stream(client, folder)}.items():
            write(record / file, data)
        for at in record, bundle:
            write(at / "stage1.json", canonical(receipt))
        shutil.copytree(proved / "keep", bundle / "fl2/keep")
        shutil.copy(proved / "proof", bundle / "fl2/proof")
        if (proved / "layout").exists():
            shutil.copy(proved / "layout", bundle / "fl2/layout")
        mine = [x for x in hidden["requests"] if x["req_id"] == receipt["req_id"]]
        if not mine:
            keys = "number", "score", "bits", "receipt", "opening"
            write(bundle / "fl2/receipt", canonical({x: line[x] for x in keys}) + b"\n")
        elif (proved / "hidden.plonk").exists():
            shutil.copy(proved / "hidden.plonk", bundle)
        head = {"v": 1, "audit_id": "example", "req_id": receipt["req_id"], "number": line["number"], "count": export["count"], "score": line["score"]}
        head |= {"lid": R.receipt_of(line)["lid"].hex(), "digests": hidden["digests"] if mine else []}
        head |= {"index": hidden["digests"].index(mine[0]["digest"]) if mine else 0}
        files = [x for x in bundle.rglob("*") if x.is_file()]
        head |= {"files": {str(x.relative_to(bundle)): hashlib.sha256(x.read_bytes()).hexdigest() for x in files}}
        write(bundle / "bundle.json", canonical(head))
    for name in "export.json", "times.json":
        shutil.copy(proved / name, out)
    for name in "hidden.hzin", "hidden.json", "receipts":
        write(out / "provider-private" / name, (proved / name).read_bytes())
    shutil.copy(work / "requests.jsonl", out / "provider-private")


def public_tape(profile, receipt, record, t):
    """The tape as this client knows it: its own rendered prompt, the visible reply, and gaps."""
    body = json.loads((record / "request.body").read_text())
    asked = t.encode(f"<｜User｜>{body['messages'][0]['content']}<｜Assistant｜><think>\n", add_special_tokens=False).ids
    frames = [json.loads(x[6:]) for x in (record / "stream.sse").read_text().splitlines() if x.startswith("data: {")]
    ids, char, visible = json.loads((record / "../../profile/tokenizer.json").read_text())["model"]["vocab"], alphabet(), []
    for x in frames:
        for n in x.get("fp", {}).get("b", []):  # The example has one token in a chunk.
            visible.append(-n - 1 if n < 0 else ids["".join(char[b] for b in x["choices"][0]["delta"]["content"].encode())])
    return [profile["start_token"], *[None] * receipt["sys_len"], *asked, *[None] * receipt["think_len"], *visible]


def check(verifier, out, host=None, file=None):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    profile, t = json.loads((out / "profile/profile.json").read_text()), tokenizer(out / "profile/tokenizer.json")
    source, clients = (out / "provider-private/hidden.hzin").read_bytes(), {}
    digests, committed = R.execute(source)
    print("guest's checks by reference.py: pass,", committed.hex())
    for name in CLIENTS:
        bundle, record = out / name / "bundle", out / name / "record"
        head, receipt = (json.loads((bundle / x).read_text()) for x in ("bundle.json", "stage1.json"))
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(profile["receipt_keys"][receipt["key_id"]])).verify(
            bytes.fromhex(receipt["sig"]), b"fl2serve.stage1\0" + unsigned(receipt)
        )
        tape = public_tape(profile, receipt, record, t)
        with tempfile.TemporaryDirectory() as work:
            key = Path(work) / "key"
            key.mkdir()
            (key / "kit").symlink_to((out / "profile/kit").resolve())
            words = [*verifier_words(verifier, key, bundle / "fl2"), "--export-client-inputs", f"{work}/export"]
            if None not in tape:
                own = {"prompt": tape[: receipt["prompt_len"]], "reply": tape[receipt["prompt_len"] :], "seed": receipt["seed"]}
                write(Path(work) / "requests", canonical(own | {"temperature": receipt["temperature"], "stops": profile["tokens"]["stop"]}) + b"\n")
                words += ["--requests", f"{work}/requests", "--receipts", bundle / "fl2/receipt"]
            clock = time.time()
            said = subprocess.run([str(x) for x in words], capture_output=True, text=True)
            seconds, last = time.time() - clock, (said.stdout + said.stderr).strip().splitlines()[-1]
            assert said.returncode == 0 and last.startswith("YES"), last
            export = json.loads((Path(work) / "export").read_text())
        verdict, mine = "FL2's own receipt", {}
        if None in tape:
            coins, clock = R.Coins(export, head["number"]), time.time()
            facts = {"number": head["number"], "lid": bytes.fromhex(head["lid"]), "tape": tape, "prompt": receipt["prompt_len"], "score": head["score"]}
            facts |= {"seed": bytes.fromhex(receipt["seed"]), "temperature": receipt["temperature"]}
            facts |= {x: (receipt[f"{x}_start"], receipt[f"{x}_len"]) for x in ("sys", "think")}
            facts |= {x: bytes.fromhex(receipt[x]) for x in ("sys_commit", "stream_commit")}
            facts |= {"context": R.H(b"fl2serve.context", unsigned(receipt))}
            batch = R.batch_block(coins, profile["forbidden_sys"], profile["forbidden_think"])
            own = R.H(b"fl2serve.request", R.request_block(batch, coins, facts))
            assert own == digests[head["index"]] == bytes.fromhex(head["digests"][head["index"]]), "the client's own block differs"
            mine = {"digest": own.hex(), "place among the proof's digests": head["index"], "seconds of reference.py": round(time.time() - clock, 3)}
            verdict = f"own block is no. {head['index']} of {len(digests)} in the proof ({time.time() - clock:.2f} s in Python)"
        print(f"{name}: {receipt['usage']}, score {head['score']}, {last.split(':')[0]} ({seconds:.2f} s), {verdict}")
        clients[name] = {"usage": receipt["usage"], "finish_reason": receipt["finish_reason"], "score": head["score"], "temperature_256ths": receipt["temperature"]}
        clients[name] |= {"FL2's verdict": last, "seconds of FL2's verifier, wall clock": round(seconds, 3)} | mine
    forged = refusals(source)
    if file:
        sha = lambda path: hashlib.sha256(Path(path).read_bytes()).hexdigest()
        record = {
            "what": "one FL2 v0.20.0 batch of a toy model with DeepSeek-R1's vocabulary, proved by its unmodified CPU prover, and each client's checks",
            "caveat": "a toy key: about 12 bits of soundness by FL2's own audit, and weights that say one scripted answer. No PLONK proof is part of this file",
            "host": str(host),
            "utc": time.strftime("%FT%TZ", time.gmtime()),
            "system": platform.platform(),
            "command": f"python hidden-zk/e2e/closure.py {' '.join(sys.argv[1:])}",
            "values": "measured, all of them. The prover's are of its own machine",
            "prover": json.loads((out / "times.json").read_text()),
            "sha256": {
                "verifier": sha(verifier),
                "proof": sha(out / "plain/bundle/fl2/proof"),
                "kit's program": sha(out / "profile/kit/proof.thin"),
                "export.json": sha(out / "export.json"),
                "hidden.hzin": sha(out / "provider-private/hidden.hzin"),
            },
            "guest's committed value by reference.py": committed.hex(),
            "clients": clients,
            "changes to the guest's input": forged,
        }
        write(Path(file), json.dumps(record, indent=1).encode() + b"\n")


def refusals(source):
    """Each line changes one thing that a cheating provider might, and the guest's checks must refuse it."""
    r = R.Reader(source)
    strings = []
    while r.at < len(source):
        strings.append(r.take(r.u32()))
    first = next(i for i, x in enumerate(strings) if x[:8] == b"FL2HZR01")
    flip = lambda i, at: lambda s: s.__setitem__(i, s[i][:at] + bytes([s[i][at] ^ 1]) + s[i][at + 1 :])
    secret = lambda at: flip(first + 1, at)
    forged = {
        "scalar_public": flip(first, 96), "value": flip(first, 80), "lid": flip(first, 48), "row or number": flip(first, 40), "seed": flip(first, 116),
        "context alone changes the digest": flip(first, len(strings[first]) - 1), "name": secret(0), "salt": secret(32), "mask": secret(72),
        "blind": secret(88), "commitment's salt": secret(148), "a hidden token": secret(216), "path": secret(len(strings[first + 1]) - 1),
        "k2": flip(1, 44), "a weight on the rows": flip(1, 100), "root": flip(1, 12),
    }  # fmt: skip
    whole, results = R.execute(source)[1], {}
    for name, change in forged.items():
        other = copy.copy(strings)
        change(other)
        try:
            result = R.execute(b"".join(R.u32(len(x)) + x for x in other))[1]
            assert result != whole and "context" in name, f"a forgery passed: {name}"
            results[name] = "another digest"
        except R.Refused as why:
            results[name] = f"refused, {why}"
        print(f"  changed {name}: {results[name]}")
    return results


if __name__ == "__main__":
    command, *paths = sys.argv[1:] or [""]
    paths = [Path(x) for x in paths]
    if command == "ask" and len(paths) == 3:
        begin(*paths)
    elif command == "pack" and len(paths) == 4:
        pack(*paths)
    elif command == "check" and len(paths) in (2, 4):
        check(*paths)
    else:
        sys.exit(__doc__)
