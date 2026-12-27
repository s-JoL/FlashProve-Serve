"""Bound a prover process group and record its termination without logging argv."""
import asyncio
import json
import os
from pathlib import Path
import signal
import time


def record(file, **data):
    file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(os.open(file, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600), "ab") as f:
        f.write((json.dumps({"utc":time.time(), **data}, separators=(",",":"))+"\n").encode())
        f.flush()
        os.fsync(f.fileno())


def send(group, sig):
    try:
        os.killpg(group, sig)
    except ProcessLookupError:
        return False
    return True


async def end(process, write, grace=6.0):
    """The leader can exit before its shell or the node runner finishes cleanup."""
    start = time.monotonic()
    signalled = send(process.pid, signal.SIGTERM)
    forcible = False
    while signalled and send(process.pid, 0):
        if time.monotonic() >= start + grace:
            forcible = send(process.pid, signal.SIGKILL)
            break
        await asyncio.sleep(.03)
    await process.wait()
    write("cleanup", term=signalled, kill=forcible, returncode=process.returncode)


async def command(words, log, stage, deadline, timeout, error):
    root = next(p for p in log.parents if p.name == "private").parent
    events = root.parents[1]/"guarded"/(root.name+".jsonl")
    def write(event, **info):
        record(events, stage=stage, event=event, **info)

    left = deadline-time.time()
    if left <= 0:
        write("not_started", reason="deadline_elapsed")
        raise error("deadline_elapsed")
    env = dict(os.environ, SERVE_AUDIT_ROUND=root.name, SERVE_AUDIT_STAGE=stage)
    started = time.monotonic()
    with open(log, "ab") as said:
        running = asyncio.create_task(asyncio.create_subprocess_exec(
            *words, stdin=asyncio.subprocess.DEVNULL, stdout=said, stderr=said,
            start_new_session=True, env=env))
        try:
            process = await asyncio.shield(running)
        except asyncio.CancelledError:
            process = await running
            write("cancel", during="launch", pid=process.pid)
            await end(process, write)
            raise
        except OSError as exc:
            write("launch_error", errno=exc.errno)
            raise error(stage+"_missing") from None
        try:
            write("started", pid=process.pid, timeout_s=min(timeout,left), deadline=deadline)
            async with asyncio.timeout(min(deadline-time.time(), timeout-(time.monotonic()-started))):
                result = await process.wait()
        except TimeoutError:
            why = "deadline_elapsed" if time.time() >= deadline else stage+"_timeout"
            write("timeout", reason=why)
            raise error(why) from None
        except asyncio.CancelledError:
            write("cancel", during="run")
            raise
        finally:
            if process.returncode is None or send(process.pid, 0):
                await end(process, write)
            write("exit", returncode=process.returncode, elapsed_s=time.monotonic()-started)
    if result:
        why = {75:"resource_hold", 76:"monitor_failed", 77:"site_halted"}.get(result)
        raise error(why or stage+"_failed")
