"""An isolated single-tenant OpenAI adapter, provider gateway and durable audit queues."""

import asyncio
import hashlib
import json
import os
import secrets
import shutil
import time
from pathlib import Path
from types import SimpleNamespace

from aiohttp import web
from decision import ensure, read, save, visible
from fl2serve import config as cfg
from fl2serve import store
from fl2serve.keys import private_file
from fl2serve.server import Service
from fl2serve.upstream import Upstream
from fl2serve.witness import tape_of
from fl2serve_client import Client, Profile
from flashprove_serve.serve import application


class Queue:
    def __init__(self, home, rate):
        ensure(0 <= rate <= 1, "bad sample probability")
        self.home, self.rate = home, rate

    def recover(self):
        # A crash between the receipt and the selection write must not redraw.
        for path in (self.home / "accepted").glob("*.json"):
            if (
                not (self.home / "selected" / path.name).exists()
                and read(path)["selected"]
            ):
                self.request(path.stem)

    def begin(self):
        return secrets.token_hex(16)

    def fail(self, seq, reason):
        save(
            self.home / "failed" / (seq + ".json"),
            dict(reason=reason, time=time.time()),
        )

    def accept(self, seq, record, receipt):
        req = receipt["req_id"]
        chosen = secrets.randbelow(10**9) < round(self.rate * 10**9)
        meta = dict(
            id=req, folder=record.folder.name, received=time.time(), selected=chosen
        )
        save(self.home / "accepted" / (req + ".json"), meta)
        if chosen:
            self.request(req)
        return True

    def request(self, req):
        name = req + ".json"
        ensure(
            len(req) == 32
            and all(x in "0123456789abcdef" for x in req)
            and (self.home / "accepted" / name).is_file(),
            "unknown receipt",
        )
        private_file(
            self.home / "selected" / name,
            json.dumps(dict(id=req, selected=time.time())).encode(),
        )


def adapter(client, queue, secret):
    wrapped = application(client, queue, None, secret)
    app = web.Application(
        middlewares=list(wrapped.middlewares), client_max_size=1 << 20
    )
    for route in wrapped.router.routes():
        path = route.resource.canonical
        if path in ("/v1/chat/completions", "/v1/models"):
            app.router.add_route(route.method, path, route.handler)

    async def audit(r):
        req = r.match_info["req"]
        name = req + ".json"
        if not (queue.home / "accepted" / name).is_file():
            raise web.HTTPNotFound()
        if r.method == "POST":
            queue.request(req)
        result = queue.home / "verdicts" / name
        if result.is_file():
            return web.json_response(read(result))
        selected = queue.home / "selected" / name
        return web.json_response(
            dict(id=req, verdict="PENDING" if selected.exists() else "NOT_SAMPLED")
        )

    for method in ["POST", "GET"]:
        app.router.add_route(method, "/v1/answer-audits/{req:[a-f0-9]{32}}", audit)
    return app


async def alternative(ref, served, stops):
    tape, _ = tape_of(served)
    ids = visible(tape, served.signed)
    n = tape.prompt_len + tape.think_len + 1
    prompt = (served.prompt + served.reply)[:n]
    request = SimpleNamespace(
        prompt=prompt,
        max_tokens=len(ids),
        temperature=served.signed["temperature"],
        seed=bytes.fromhex(served.signed["seed"]),
        req_id=secrets.token_hex(16),
    )
    stream = await ref.generate(request, stops)
    observed = []
    try:
        while (chunk := await stream.read()) is not None:
            observed.extend(chunk)
    finally:
        stream.close()
    for j, (a, b) in enumerate(zip(ids, observed)):
        if a != b:
            return [j, b] if 0 <= b < 128000 else None
    return None


async def dispatch(home, gateway, ref):
    from prefill import prefill

    mode = os.getenv("REFERENCE_MODE", "prefill")
    ensure(mode in ("decode", "prefill"), "invalid reference mode")
    search = prefill if mode == "prefill" else alternative
    tasks = {}
    sem = asyncio.Semaphore(4)

    async def prepare(req):
        async with sem:
            key = req + ".json"
            try:
                served = await gateway.store.ask(store.load(req))
                ensure(
                    served is not None and served.client == "customer",
                    "missing-request",
                )
                now = time.time()
                choice = await search(ref, served, gateway.model.stops)
                save(
                    home / "pending" / key,
                    dict(
                        id=req, choice=choice, started=now, ready=time.time(), mode=mode
                    ),
                )
            except Exception as exc:
                msg = (
                    str(exc)
                    if isinstance(exc, ValueError)
                    and str(exc)
                    in (
                        "no-visible-answer",
                        "no-ordinary-visible-answer",
                        "unsupported-private-spans",
                    )
                    else "reference-unavailable"
                )
                save(home / "declined" / key, dict(id=req, reason=msg))

    try:
        while True:
            for name, task in list(tasks.items()):
                if task.done():
                    task.result()
                    del tasks[name]
            for path in sorted((home / "selected").glob("*.json")):
                if len(tasks) >= 16:
                    break
                if path.name in tasks or any(
                    (home / d / path.name).exists()
                    for d in ["pending", "declined", "verdicts"]
                ):
                    continue
                tasks[path.name] = asyncio.create_task(prepare(path.stem))
            await asyncio.sleep(0.15)
    finally:
        for job in tasks.values():
            job.cancel()
        await asyncio.gather(*tasks.values(), return_exceptions=True)
        await ref.close()


async def bind(app, port):
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    return runner


def bootstrap(home):
    model = Path(os.environ["MODEL_DIR"])
    pinned = Path(os.environ["PIN_DIR"])
    from flashprove_serve.numbering import check_tokenizer

    check_tokenizer(model)
    template = read(pinned / "profile.json")
    ensure(
        not template["fl2"]["toy"] and template["fl2"]["start_token"] == 131071,
        "unsupported profile",
    )
    key = private_file(home / "adapter.key", secrets.token_hex(32).encode()).decode()
    provider = private_file(
        home / "provider.key", secrets.token_hex(32).encode()
    ).decode()
    upstream = cfg.Upstream(
        os.environ["UPSTREAM"],
        "ds-r1-8b",
        Path(os.environ["UPSTREAM_KEY"]).read_text().strip(),
        swap=(2822, 3775),
    )
    system = home / "system.txt"
    if not system.exists():
        private_file(system, b"Answer briefly.")
    config = cfg.Config(
        server=cfg.Server(state=home / "state"),
        upstream=upstream,
        model=cfg.Model(
            id=template["id"],
            folder=model,
            name="ds-r1-8b",
            max_context=996,
            default_max_tokens=384,
        ),
        hidden_system=cfg.HiddenSystem("default", {"default": system}),
        access=cfg.Access(
            clients={"customer": hashlib.sha256(provider.encode()).hexdigest()}
        ),
        profile=cfg.Profile(
            temperatures=(0,), fl2=template["fl2"], hidden_zk=template["hidden_zk"]
        ),
    )
    cfg.check(config)
    gateway = Service(config)
    profile = home / "profile"
    if not profile.exists():
        profile.mkdir()
        for name in ("tokenizer.json", "tokenizer_config.json"):
            shutil.copyfile(model / name, profile / name)
        shutil.copytree(pinned / "kit", profile / "kit")
        (profile / "profile.json").write_bytes(gateway.profile)
    pin = private_file(
        home / "trusted.sha256", gateway.profile_sha256.encode()
    ).decode()
    ensure(pin == gateway.profile_sha256, "pinned profile changed")
    expected = os.getenv("EXPECTED_PROFILE_SHA256")
    if expected:
        ensure(secrets.compare_digest(expected, pin), "wrong customer profile pin")
    return gateway, Profile.load(profile, pin), key, provider


def reference_settings(upstream):
    # An isolated, provider-internal replica can keep replay work off the serving card.
    # Never copy the serving credential or private request to an arbitrary URL.
    from dataclasses import replace
    from urllib.parse import urlsplit

    url = os.getenv("REFERENCE_URL")
    if not url:
        return upstream
    u = urlsplit(url)
    ensure(
        u.hostname == "127.0.0.1"
        and u.scheme == "http"
        and u.port
        and not u.username
        and not u.password
        and not u.path
        and not u.query
        and not u.fragment,
        "expected a loopback origin",
    )
    secret = Path(os.environ["REFERENCE_KEY_FILE"]).read_text().strip()
    ensure(secret, "empty replica credential")
    return replace(upstream, url=url, api_key=secret)


async def serve(home, rate=0.05, fixture=None):
    home.mkdir(parents=True, exist_ok=True)
    gateway, profile, key, provider = bootstrap(home)
    port = int(os.getenv("PROVIDER_PORT", "19283"))
    runners = [await bind(gateway.app(), port)]
    ref = Upstream(reference_settings(gateway.config.upstream))
    extras = await fixture(gateway, home) if fixture else None
    client = Client(f"http://127.0.0.1:{port}", profile, home / "records", provider)
    queue = Queue(home, rate)
    queue.recover()
    runners.append(
        await bind(adapter(client, queue, key), int(os.getenv("ADAPTER_PORT", "19284")))
    )
    if fixture:
        runners.append(
            await bind(
                adapter(client, Queue(home, 0), key),
                int(os.getenv("CONTROL_PORT", "19285")),
            )
        )
        if os.getenv("SAMPLED_PORT"):
            runners.append(
                await bind(
                    adapter(client, Queue(home, 0.05), key),
                    int(os.environ["SAMPLED_PORT"]),
                )
            )
    task = asyncio.create_task(dispatch(home, gateway, ref))
    print("READY", profile.sha256, flush=True)
    try:
        while not (home / "stop").exists():
            if task.done():
                await task
            await asyncio.sleep(0.2)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        for r in reversed(runners):
            await r.cleanup()
        if extras:
            await extras.close()
        client.close()


if __name__ == "__main__":
    os.umask(0o077)
    asyncio.run(
        serve(Path(os.environ["HOME_DIR"]), float(os.getenv("SAMPLE_RATE", "0.05")))
    )
