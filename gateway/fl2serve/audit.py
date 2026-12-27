"""The audit pool: deals challenged requests into rounds, runs both provers, and lays out what a client may see.

A round is a few FL2 batches and one HiddenZK proof about all their requests that hide anything. FL2's receipt line opens the seal of a
request, so that of a request with hidden spans never leaves the round's private part, which is erased when the round ends.

The turns of a chat stay together: in one round, in one FL2 batch, and either all of them get their proofs or none does.
"""

import asyncio
import contextlib
import fcntl
import hashlib
import io
import json
import logging
import os
import shutil
import signal
import tarfile
import time
from dataclasses import replace
from pathlib import Path

from . import store, witness, bounded
from .wire import canonical, common, pack, sha256_hex

log = logging.getLogger("fl2serve")
SPAN = 32  # rows of an FL2 slot; turns share whole ones
LINE = "number", "score", "bits", "receipt", "opening"  # what FL2's verifier takes from a provider's line


class ProverError(Exception):
    """Its text is one fixed code. What a prover prints may quote hidden tokens, so it stays in the round's folder."""


def hides(served):
    return bool(served.signed["sys_len"] or served.signed["think_len"])


def by_chat(requests):
    """The turns of each chat in their order, where its first one arrived, and every other request alone."""
    groups = {}
    for served in requests:
        groups.setdefault(served.req_id if served.chat is None else (served.client, served.chat), []).append(served)
    return [sorted(turns, key=lambda served: served.turn) for turns in groups.values()]


def trees(turns, opening, slot):
    """About how many rows each tree of a chat takes. FL2's nest() decides; this only keeps its batch from overflowing."""
    if len(turns) == 1:
        return [len(turns[0].prompt) + len(turns[0].reply)]
    sizes, before = [], []
    for served in turns:
        shared = min(common(before, served.prompt), len(served.prompt) - 1) // SPAN * SPAN
        own = SPAN * ((len(served.prompt) + len(served.reply)) // SPAN + 2) - shared  # with room for the closing rows
        if shared and sizes[-1] + own <= slot:
            sizes[-1] += own
        else:
            sizes.append(own + shared)
        before = served.prompt[: len(served.prompt) - opening]
    return sizes


def deal(requests, most, tokens, opening=None, slot=1 << 30):
    """First fit, in the order of arrival.

    A key that nests chats has the `opening` of the model's template. A chat of several turns then goes whole into one batch, and that batch
    holds one client's requests alone, since its layout shows everyone in it how its chats are built.
    """
    batches = []
    for turns in [[served] for served in requests] if opening is None else by_chat(requests):
        sizes, nests, client = trees(turns, opening, slot), len(turns) > 1, turns[0].client
        for batch in batches:
            fits = batch[0] + sum(sizes) <= tokens and batch[1] + len(sizes) <= most
            if fits and (not (nests or batch[2]) or all(served.client == client for served in batch[3])):
                break
        else:
            batches.append(batch := [0, 0, False, []])
        batch[0] += sum(sizes)
        batch[1] += len(sizes)
        batch[2] |= nests
        batch[3] += turns
    return [members for *_, members in batches]


def fl2_line(served, stops, opening=None):
    """For a key that nests chats. "common" says how many leading tokens the chat's next turn may share: the prompt without what the template wrote
    to open the reply. A request of no chat gets a "chat" of its own, since FL2's run/prove.py takes those without one for turns of the same."""
    r = served.signed
    line = {"prompt": served.prompt, "reply": served.reply, "seed": r["seed"], "temperature": r["temperature"], "stops": stops}
    if opening is None:
        return line
    chat = [served.client, served.chat] if served.chat is not None else [served.client, None, served.req_id]
    return line | {"chat": sha256_hex(canonical(chat)), "common": len(served.prompt) - opening}


def overshares(export, members, lines, opening):
    """Whether a turn lies on rows behind the "common" part of the turn before, where that one's hidden thought is. How many rows a turn shares shows
    its client how far the texts agree, so a client could guess at a thought in its next prompt."""
    most, depths = {}, {line["first"] + i: depth for line in export["lines"] for i, depth in enumerate(line.get("depths") or ())}
    for served, line in zip(members, lines):
        if SPAN * depths.get(line["number"], 0) > most.get((served.client, served.chat), 0):
            return True
        if served.chat is not None:
            most[served.client, served.chat] = len(served.prompt) - (opening or 0)
    return False


class Pool:
    def __init__(self, config, store_, stops, forbidden_sys, forbidden_think, opening=0):
        self.rules, self.state, self.store = config.audit, Path(config.server.state), store_
        self.stops, self.forbidden = stops, (forbidden_sys, forbidden_think)
        keys, self.slot = config.profile.hidden_zk, config.audit.slot_tokens or config.model.max_context
        self.opening = opening if "nested_program_key" in keys else None  # None: the key does not nest, so every request is flat.
        self.deadline = None
        self.start = config.profile.fl2.get("start_token")  # A class key's own number for the start token of every model.
        self.tokens = min(config.audit.batch_tokens, config.audit.batch_requests * self.slot) if self.opening is not None else config.audit.batch_tokens
        self.programs = {1: (self.rules.hide, keys.get("program_key", "")), 2: (self.rules.hide_nested, keys.get("nested_program_key", ""))}

    async def run(self, pause=1.0):
        """Serves until it is cancelled. A second pool on the same state waits for the first one's end."""
        lock = open(self.state / "pool.lock", "a")
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                await asyncio.sleep(pause)
        with lock:
            await self.store.ask(bounded.recover(self.rules))
            purged = 0
            while True:
                if time.monotonic() > purged + 60:
                    await self.purge()
                    purged = time.monotonic()
                if not await self.round():
                    await asyncio.sleep(pause)

    async def purge(self):
        rounds, audits = await self.store.ask(store.purge(self.rules))
        for folder, live in ("rounds", rounds), ("bundles", audits):
            for path in (self.state / folder).glob("*"):
                if path.name not in live:
                    await asyncio.to_thread(shutil.rmtree, path, True)

    async def round(self):
        """Whether there was one."""
        round_id = f"{int(time.time())}-{os.urandom(6).hex()}"
        rules = self.rules
        capacity = rules.batch_requests * rules.round_batches
        if rules.isolated_deadline_s:
            requests, self.deadline = await self.store.ask(bounded.take(rules, round_id))
        else:
            requests = await self.store.ask(store.take(round_id, capacity, rules.linger_s, dispatch=rules.dispatch))
        if not requests:
            return False
        if self.start is not None:
            requests = [replace(served, prompt=[self.start, *served.prompt[1:]]) for served in requests]
        folder = self.state / "rounds" / round_id
        private = folder / "private"
        places, errors = {}, {}
        try:
            private.mkdir(mode=0o700, parents=True)
            batches = []
            for k, members in enumerate(deal(requests, rules.batch_requests, self.tokens, self.opening, self.slot)):
                try:
                    lines, export = await self.prove(private / f"batch-{k}", folder / f"fl2-{k}", members)
                except ProverError as why:
                    errors |= {served.req_id: str(why) for served in members}
                    if rules.isolated_deadline_s and str(why) in ("resource_hold", "monitor_failed", "site_halted"):
                        errors = dict.fromkeys((x.req_id for x in requests), str(why))
                        batches.clear()
                        break
                    continue
                for served, line in zip(members, lines):
                    lid = witness.Opened.of(bytes.fromhex(line["receipt"])).lid
                    places[served.req_id] = {
                        "batch": k, "number": line["number"], "count": export["count"], "score": line["score"], "lid": lid.hex(),
                        "digests": [], "index": 0, "hidden": hides(served),
                    }  # fmt: skip
                    if not hides(served):
                        (folder / served.req_id).write_bytes(canonical({key: line[key] for key in LINE if key in line}) + b"\n")
                batches.append((export, [(served, line) for served, line in zip(members, lines) if hides(served)]))
            batches = [x for x in batches if x[1]]
            if batches:
                hidden = [served.req_id for _, members in batches for served, _ in members]
                try:
                    version, digests = await self.hide(private, folder / "hidden.plonk", batches)
                    if self.rules.isolated_deadline_s and (set(digests) != set(hidden) or len(digests) != len(hidden)):
                        raise ProverError("hidden_membership_mismatch")
                    for i, req_id in enumerate(digests):
                        places[req_id] |= {"v": version, "digests": [x.hex() for x in digests.values()], "index": i}
                except ProverError as why:
                    errors |= dict.fromkeys(hidden, str(why))
        except Exception:
            log.exception("round %s broke", round_id)
            errors = {served.req_id: "internal_error" for served in requests}
        except asyncio.CancelledError:
            interrupted = {served.req_id: "interrupted" for served in requests}
            write = (bounded.settle(round_id, {}, interrupted) if rules.isolated_deadline_s
                     else store.settle({}, interrupted, 1 << 30))
            await self.store.ask(write)
            raise
        for turns in by_chat(requests):  # All of a chat's turns wait or fail together, so that the next round has them all.
            if why := next((errors[served.req_id] for served in turns if served.req_id in errors), None):
                errors |= {served.req_id: errors.get(served.req_id, why) for served in turns}
        for req_id in errors:
            places.pop(req_id, None)
        if errors:
            log.warning("round %s: %s", round_id, sorted({*errors.values()}))
        else:
            await asyncio.to_thread(shutil.rmtree, private)
        write = (bounded.settle(round_id, places, errors) if rules.isolated_deadline_s
                 else store.settle(places, errors, rules.attempts))
        await self.store.ask(write)
        return True

    async def command(self, template, log_path, code, **names):
        """Runs one tool. An operator's template has {names} for the paths."""
        if not template:
            raise ProverError(code + "_missing")
        words = [word.format(**names) for word in template]
        if self.rules.isolated_deadline_s:
            from .guarded import command
            return await command(words, log_path, code, self.deadline, self.rules.timeout_s, ProverError)
        with open(log_path, "ab") as said:
            try:
                process = await asyncio.create_subprocess_exec(
                    *words, stdin=asyncio.subprocess.DEVNULL, stdout=said, stderr=said, start_new_session=True
                )
            except OSError:
                raise ProverError(code + "_missing") from None
            try:
                async with asyncio.timeout(self.rules.timeout_s):
                    status = await process.wait()
            except TimeoutError:
                raise ProverError(code + "_timeout") from None
            finally:
                if process.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGKILL)
                    await process.wait()
        if status:
            raise ProverError(code + "_failed")

    async def prove(self, private, public, members):
        """One FL2 batch. OUT gets proof, keep/, perhaps layout, receipts (FL2's lines) and export.json (patch 0002)."""
        private.mkdir()
        requests, out = private / "requests.jsonl", private / "out"
        requests.write_text("".join(json.dumps(fl2_line(served, self.stops, self.opening)) + "\n" for served in members))
        await self.command(self.rules.prove, private / "log", "fl2_prover", requests=requests, out=out)
        try:
            export = json.loads((out / "export.json").read_text())
            receipts = [json.loads(line) for line in (out / "receipts").read_text().splitlines()]
            lines = [self.own_line(receipts, served) for served in members]
        except (OSError, ValueError, KeyError):
            raise ProverError("fl2_prover_output") from None
        if overshares(export, members, lines, self.opening):
            raise ProverError("fl2_shares_too_much")
        await asyncio.to_thread(self.release, out, public, members, lines)
        return lines, export

    @staticmethod
    def own_line(receipts, served):
        """FL2 gives numbers of its own choice, so a request is found by its text. Two equal ones take one line each."""
        r = served.signed
        wanted = {"prompt": served.prompt, "reply": served.reply, "seed": r["seed"], "temperature": r["temperature"]}
        for i, line in enumerate(receipts):
            if all(line[key] == value for key, value in wanted.items()):
                if witness.Opened.of(bytes.fromhex(line["receipt"])).number != line["number"]:
                    raise ValueError("a receipt has another number than its line")
                return receipts.pop(i)
        raise ValueError("a request has no receipt")

    @staticmethod
    def release(out, public, members, lines):
        """Copies FL2's public files alone, and looks through them for anything that a request hides."""
        public.mkdir()
        shutil.copyfile(out / "proof", public / "proof")
        if (out / "layout").exists():
            shutil.copyfile(out / "layout", public / "layout")
        (public / "keep").mkdir()
        for path in sorted((out / "keep").iterdir()) if (out / "keep").exists() else ():
            path.is_file() and shutil.copyfile(path, public / "keep" / path.name)
        secrets = [secret for served, line in zip(members, lines) if hides(served) for secret in secrets_of(served, line)]
        for path in filter(Path.is_file, public.rglob("*")):
            data = path.read_bytes()
            if any(secret in data or secret.hex().encode() in data for secret in secrets):
                shutil.rmtree(public)
                raise ProverError("hidden_data_in_public_files")

    async def hide(self, private, proof, batches):
        source = private / "hidden.hzin"
        try:
            version, data, digests, public = await asyncio.to_thread(witness.build, batches, *self.forbidden, self.opening is not None)
        except Exception as why:
            log.warning("no witness: %s", type(why).__name__)
            raise ProverError("witness_failed") from None
        source.write_bytes(data)
        command, key = self.programs[version]
        names = {"input": source, "proof": private / "hidden.plonk", "public_values": public.hex(), "program_key": key}
        await self.command(command, private / "hide.log", "hidden_zk", **names)
        if not names["proof"].is_file() or not names["proof"].stat().st_size:
            raise ProverError("hidden_zk_output")
        if self.rules.check:
            await self.command(self.rules.check, private / "check.log", "hidden_zk_check", **names)
        names["proof"].rename(proof)
        return version, digests


def secrets_of(served, line):
    """Byte strings that would give away a hidden span or open its seal."""
    opened, r = witness.Opened.of(bytes.fromhex(line["receipt"])), served.signed
    tokens = served.prompt + served.reply
    spans = [tokens[r[f"{x}_start"] : r[f"{x}_start"] + r[f"{x}_len"]] for x in ("sys", "think")]
    known = [opened.name, opened.salt, opened.mask, opened.blind[:40], opened.path, served.sys_salt, served.think_salt]
    known += [pack(span[i : i + 8]) for span in spans for i in (0, max(0, len(span) - 8)) if len(span) >= 4]
    return [secret for secret in known if secret]


def bundle(state, audit_id, served, round_id, place):
    """The tar file of PROTOCOL.md, section 9. The same bytes at each call: names in order, no dates, no owners."""
    path = Path(state) / "bundles" / audit_id / f"{served.req_id}.tar"
    if path.exists():
        return path
    folder = Path(state) / "rounds" / round_id
    fl2 = folder / f"fl2-{place['batch']}"
    files = {f"fl2/{x.relative_to(fl2)}": x for x in fl2.rglob("*") if x.is_file()}
    files["hidden.plonk" if place["hidden"] else "fl2/receipt"] = folder / ("hidden.plonk" if place["hidden"] else served.req_id)
    digests = {"stage1.json": hashlib.sha256(served.receipt).hexdigest()}
    for name, source in files.items():
        with open(source, "rb") as file:
            digests[name] = hashlib.file_digest(file, "sha256").hexdigest()
    head = {"v": place.get("v", 1), "audit_id": audit_id, "req_id": served.req_id, "files": digests}
    head |= {key: place[key] for key in ("number", "count", "score", "lid", "digests", "index")}
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    part = path.with_name(f".{path.name}.{os.urandom(4).hex()}")

    def add(tar, name, size, file):
        entry = tarfile.TarInfo(name)
        entry.size, entry.mode = size, 0o644
        tar.addfile(entry, file)

    with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as made, tarfile.open(fileobj=made, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name, data in ("bundle.json", canonical(head)), ("stage1.json", served.receipt):
            add(tar, name, len(data), io.BytesIO(data))
        for name in sorted(files):
            with open(files[name], "rb") as file:
                add(tar, name, files[name].stat().st_size, file)
    part.replace(path)
    return path
