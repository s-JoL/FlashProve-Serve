"""fl2serve-gateway serve CONFIG       workers and the audit pool, under one parent
fl2serve-gateway profile CONFIG     prints the public profile, for clients to pin
fl2serve-gateway rotate-key CONFIG  makes a new signing key, which running workers take up within seconds"""

import asyncio
import contextlib
import logging
import multiprocessing
import os
import signal
import socket
import sys
import time

from aiohttp import web

from .audit import Pool
from .config import load
from .keys import Keys
from .metrics import Metrics
from .server import Service

log = logging.getLogger("fl2serve")


def loop_factory():
    try:
        import uvloop
    except ImportError:
        return None
    return uvloop.new_event_loop


def begin():
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(process)d %(levelname)s %(message)s")


async def until_stopped(work=None):
    stop, loop = asyncio.Event(), asyncio.get_running_loop()
    for name in signal.SIGTERM, signal.SIGINT:
        loop.add_signal_handler(name, stop.set)
    waiting = asyncio.create_task(stop.wait())
    if work is None:
        return await waiting
    task = asyncio.create_task(work)
    await asyncio.wait({waiting, task}, return_when=asyncio.FIRST_COMPLETED)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


def worker(path, sock, metrics):
    async def main():
        service = Service(load(path), Metrics(*metrics))
        runner = web.AppRunner(service.app(), access_log=None, handler_cancellation=True, shutdown_timeout=30)
        await runner.setup()
        await web.SockSite(runner, sock).start()
        await until_stopped()
        await runner.cleanup()

    begin()
    asyncio.run(main(), loop_factory=loop_factory())


def pool(path):
    async def main():
        service = Service(load(path))
        model = service.model
        pool = Pool(service.config, service.store, model.stops, model.forbidden_sys, model.forbidden_think, model.opening)
        await until_stopped(pool.run())
        service.store.close()

    begin()
    asyncio.run(main())


def serve(path):
    begin()
    config = load(path)
    Service(config).store.close()  # Finds faults of the configuration once, and makes the keys ahead of the workers.
    server, spawn = config.server, multiprocessing.get_context("spawn")
    sock = socket.create_server((server.host, server.port), backlog=4096)
    table = server.state / "metrics"
    table.unlink(missing_ok=True)
    jobs = [(worker, (path, sock, (table, server.workers, i))) for i in range(server.workers)]
    jobs += [(pool, (path,))] * bool(config.audit.prove)
    start = lambda job: (process := spawn.Process(target=job[0], args=job[1]), process.start())[0]
    going, stopped = [*map(start, jobs)], []
    for name in signal.SIGTERM, signal.SIGINT:
        signal.signal(name, lambda *_: stopped.append(1))
    log.info("http://%s:%d with %d workers", server.host, server.port, server.workers)
    while not stopped:
        time.sleep(0.5)
        for i, process in enumerate(going):
            if not process.is_alive() and not stopped:
                log.error("process %d ended with %s and is started again", process.pid, process.exitcode)
                time.sleep(1)
                going[i] = start(jobs[i])
    [process.terminate() for process in going]
    [process.join() for process in going]


def main():
    commands = {"serve": serve, "profile": lambda path: print(Service(load(path)).profile.decode()), "rotate-key": None}
    commands["rotate-key"] = lambda path: print(Keys(load(path).server.state / "keys").rotate())
    if len(sys.argv) != 3 or sys.argv[1] not in commands:
        sys.exit(__doc__)
    commands[sys.argv[1]](sys.argv[2])
