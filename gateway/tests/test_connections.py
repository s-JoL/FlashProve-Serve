"""Real loopback HTTP, simulated model server. No request replay after an uncertain disconnect."""
import pytest
from aiohttp import web
from fake_vllm import FakeVLLM


@pytest.mark.parametrize("reuse,expected", [(0, [200, 200]), (30, [200, 502])])
async def test_engine_drops_a_reused_connection(start, monkeypatch, reuse, expected):
    original = FakeVLLM.completions
    previous = set()
    calls = []

    async def engine(self, request):
        calls.append(request.transport)
        if request.transport in previous:
            await request.read()
            request.transport.close()
            return web.Response(status=502)
        previous.add(request.transport)
        return await original(self, request)

    monkeypatch.setattr(FakeVLLM, "completions", engine)
    g = await start(upstream={"idle_reuse_s": reuse})
    g.fake.script = lambda body: ([g.model.closes, *g.ids("ok"), g.model.stops[0]], "stop")
    result = [await g.ask() for _ in range(2)]
    assert [status for status, _ in result] == expected
    assert len(calls) == 2 and len(previous) == (1 if reuse else 2)
    for status, stream in result:
        if status == 200:
            assert stream.text == "ok" and stream.receipt
        else:
            assert stream["code"] == "upstream_error"


@pytest.mark.parametrize("mode", ["fp", "passthrough"])
async def test_redirect_never_replays_chat(start, monkeypatch, mode):
    async def redirect(self, request):
        self.bodies.append(await request.json())
        return web.Response(status=307, headers={"Location": "/v1/chat/completions"})

    monkeypatch.setattr(FakeVLLM, "completions", redirect)
    monkeypatch.setattr(FakeVLLM, "chat", redirect)
    g = await start(system=None, access={"passthrough": True})
    body = {"model": g.service.name, "messages": [{"role": "user", "content": "question"}], "stream": True}
    async with await g.call("POST", "/v1/chat/completions", headers={"X-FP-Mode": mode}, json=body) as ans:
        assert ans.status == 502 and ans.headers["x-should-retry"] == "false"
        assert (await ans.json())["error"]["code"] == "upstream_error"
    assert len(g.fake.bodies) == 1


@pytest.mark.parametrize("seconds", [-1, float("inf"), float("nan")])
async def test_pool_policy_validation(start, seconds):
    with pytest.raises(ValueError, match="idle_reuse_s"):
        await start(upstream={"idle_reuse_s": seconds})
