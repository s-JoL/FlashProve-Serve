"""Cancellation can race a database commit during disconnect or pool shutdown."""
import asyncio
import threading

import pytest

from fl2serve.store import Store


@pytest.mark.asyncio
@pytest.mark.parametrize("fail", (False, True))
async def test_cancelled_waiter_does_not_stop_writer(tmp_path, fail):
    store = Store(tmp_path)
    entered, resume = threading.Event(), threading.Event()

    def delayed(db):
        entered.set()
        assert resume.wait(5)
        if fail:
            raise ValueError("failed operation")
        db.execute("INSERT INTO spent VALUES(?, ?)", ("once", 1))

    try:
        waiter = store.ask(delayed)
        assert await asyncio.to_thread(entered.wait, 5)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        await asyncio.sleep(0)  # propagate cancellation before notifying the submitter
        resume.set()
        count = store.ask(lambda db: db.execute("SELECT count(*) FROM spent").fetchone()[0])
        assert await asyncio.wait_for(count, 5) == int(not fail)
        assert store.thread.is_alive()
    finally:
        resume.set()
        store.close()
