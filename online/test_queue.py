"""A capacity error can be retried without changing a claim or dropping an ID."""

import pytest
from worker import split_if_full, materialize, take
from decision import save, read


def refused(p, n=5):
    save(p / "jobs.json", [dict(id=str(i), choice=[i, 7]) for i in range(n)])
    (p / "proof.log").write_text("The requests have no place in one batch.\n")


def test_resume_partition(tmp_path):
    p = tmp_path / "b"
    refused(p)
    assert split_if_full(p)
    (tmp_path / "b-1/jobs.json").unlink()
    materialize(p)
    assert read(tmp_path / "b-0/jobs.json") + read(tmp_path / "b-1/jobs.json") == read(
        p / "jobs.json"
    )
    save(tmp_path / "b-0/jobs.json", [])
    with pytest.raises(ValueError, match="changed job"):
        materialize(p)


@pytest.mark.parametrize(
    "marker", ["out", "public", "failed.json", "verified.json", "hz"]
)
def test_no_split_after_proving(tmp_path, marker):
    p = tmp_path / "b"
    refused(p)
    (p / marker).touch()
    assert not split_if_full(p)


def test_no_retry_other_failures(tmp_path):
    p = tmp_path / "b"
    refused(p, 1)
    assert not split_if_full(p)
    refused(p)
    (p / "proof.log").write_text("Verification refused\n")
    assert not split_if_full(p)


def test_room_limit(monkeypatch):
    monkeypatch.setattr("worker.jobs", lambda *_: [(n, 11) for n in range(60)])
    assert take(None, None) == (list(range(29)), 319)


@pytest.mark.asyncio
async def test_dispatch_and_recovery(tmp_path, monkeypatch):
    import asyncio
    from types import SimpleNamespace
    import live
    import prefill
    from unittest.mock import AsyncMock

    home = tmp_path
    reqs = [("%032x" % i) for i in range(25)]
    for r in reqs:
        save(home / "selected" / (r + ".json"), {"id": r})
    save(home / "pending" / (reqs[0] + ".json"), {"id": reqs[0], "choice": None})
    seen = []

    async def fetch(key):
        return SimpleNamespace(client="customer", key=key)

    async def search(ref, served, stops):
        seen.append(served.key)
        if served.key == reqs[1]:
            raise ValueError("no-visible-answer")
        return [3, 17]

    s = SimpleNamespace(
        store=SimpleNamespace(ask=fetch), model=SimpleNamespace(stops=[])
    )
    ref = SimpleNamespace(close=AsyncMock())
    monkeypatch.setattr(live.store, "load", lambda x: x)
    monkeypatch.setattr(prefill, "prefill", search)
    monkeypatch.delenv("REFERENCE_MODE", raising=False)
    session = asyncio.create_task(live.dispatch(home, s, ref))
    try:
        for _ in range(100):
            if len(seen) == 24:
                break
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.2)
        assert sorted(seen) == reqs[1:]
        assert (
            read(home / "declined" / (reqs[1] + ".json"))["reason"]
            == "no-visible-answer"
        )
        assert read(home / "pending" / (reqs[-1] + ".json"))["choice"] == [3, 17]
        assert read(home / "pending" / (reqs[0] + ".json"))["choice"] is None
    finally:
        session.cancel()
        await asyncio.gather(session, return_exceptions=True)
    ref.close.assert_awaited_once()
