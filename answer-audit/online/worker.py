"""Single-provider proof queue with a separate customer verifier."""

import fcntl
import os
import secrets
import subprocess
import sys
import time
import traceback
from pathlib import Path

from decision import Profile, ensure, read, recorded, save
from verify import native, verify


def jobs(home, profile):
    used = {e["id"] for p in (home / "batches").glob("*/jobs.json") for e in read(p)}
    for p in sorted((home / "pending").glob("*.json")):
        if p.stem in used or (home / "verdicts" / p.name).exists():
            continue
        e = read(p)
        ensure(
            e["id"] == p.stem and (home / "selected" / p.name).exists(), "not selected"
        )
        a = read(home / "accepted" / p.name)
        stage = recorded(profile, home / "records" / a["folder"])
        n = (
            stage.tape.length
            if e["choice"] is None
            else stage.tape.prompt_len + stage.tape.think_len + 2 + e["choice"][0]
        )
        yield e, ((n + 28 + 31) // 32) * (2 if e["choice"] is not None else 1)


def take(home, profile, limit=320):
    result = []
    used = 0
    for e, cost in jobs(home, profile):
        if used + cost > limit:
            break
        used += cost
        result.append(e)
    return result, used


def settle(home, profile, folder):
    todo = read(folder / "jobs.json")
    records = {
        e["id"]: home
        / "records"
        / read(home / "accepted" / (e["id"] + ".json"))["folder"]
        for e in todo
    }
    for req in records:
        ensure((home / "selected" / (req + ".json")).is_file(), "wrong selection")
    tools = native(os.environ["FL2_VERIFIER"], os.environ["FL2HZ"])
    results = verify(profile, folder / "public", records, tools)
    now = time.time()
    for req, item in results.items():
        save(
            home / "verdicts" / (req + ".json"),
            dict(item, batch=folder.name, verified=now),
        )
    save(folder / "verified.json", dict(time=now, count=len(results)))
    print("VERIFIED", folder.name, len(results), flush=True)


def split_if_full(folder):
    """A placement refusal consumes no proof. Keep the parent and partition once.
    The marker is written first so a restart can materialize a missing child.
    Never retry a bad proof, a verifier failure, or an unknown process failure.
    """
    log = folder / "proof.log"
    if any(
        (folder / name).exists()
        for name in ("out", "public", "failed.json", "verified.json", "hz")
    ):
        return False
    if (
        not log.exists()
        or b"The requests have no place in one batch."
        not in log.read_bytes().splitlines()
    ):
        return False
    items = read(folder / "jobs.json")
    if len(items) < 2:
        return False
    marker = folder / "split.json"
    if not marker.exists():
        save(marker, dict(time=time.time(), count=len(items)))
    materialize(folder)
    return True


def materialize(folder):
    items = read(folder / "jobs.json")
    ensure(
        len(items) == read(folder / "split.json")["count"] and len(items) >= 2,
        "bad split",
    )
    pivot = len(items) // 2
    for suffix, child in [("-0", items[:pivot]), ("-1", items[pivot:])]:
        path = folder.with_name(folder.name + suffix) / "jobs.json"
        if not path.exists():
            save(path, child)
        ensure(read(path) == child, "changed job after split")


def worker(home, linger, minimum):
    profile = Profile.load(
        home / "profile", (home / "trusted.sha256").read_text().strip()
    )
    lock = (home / "worker.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    while not (home / "stop-worker").exists():
        for f in (home / "declined").glob("*.json"):
            if not (home / "verdicts" / f.name).exists():
                save(
                    home / "verdicts" / f.name,
                    dict(read(f), verdict="UNRESOLVED", verified=time.time()),
                )
        for marker in (home / "batches").glob("*/split.json"):
            materialize(marker.parent)
        unverified = [
            p.parent
            for p in (home / "batches").glob("*/jobs.json")
            if not (p.parent / "verified.json").is_file()
            and not (p.parent / "failed.json").is_file()
            and not (p.parent / "split.json").is_file()
        ]
        if unverified:
            b = unverified[0]
        else:
            todo, used = take(home, profile)
            if (
                not todo
                or len(todo) < minimum
                and time.time() - min(j["ready"] for j in todo) < linger
                and used < 300
            ):
                time.sleep(0.6)
                continue
            b = home / "batches" / secrets.token_hex(12)
            save(b / "jobs.json", todo)
        try:
            if not (b / "public").is_dir():
                print(
                    "PROVING",
                    len(read(b / "jobs.json")),
                    b.name,
                    time.time(),
                    flush=True,
                )
                with (b / "proof.log").open("ab") as log:
                    subprocess.run(
                        [sys.executable, "-u", Path(__file__).with_name("prove.py"), b],
                        stdout=log,
                        stderr=log,
                        check=True,
                    )
            settle(home, profile, b)
        except Exception as error:
            if isinstance(error, subprocess.CalledProcessError) and split_if_full(b):
                print("PARTITIONED", b.name, flush=True)
                continue
            traceback.print_exc()
            save(b / "failed.json", dict(time=time.time()))
            for e in read(b / "jobs.json"):
                save(
                    home / "verdicts" / (e["id"] + ".json"),
                    dict(
                        id=e["id"],
                        verdict="UNRESOLVED",
                        reason="proof-or-verification-failed",
                        verified=time.time(),
                    ),
                )


if __name__ == "__main__":
    os.umask(0o077)
    worker(
        Path(os.environ["HOME_DIR"]),
        float(os.getenv("LINGER_SECONDS", "3")),
        int(os.getenv("BATCH_REQUESTS", "24")),
    )
