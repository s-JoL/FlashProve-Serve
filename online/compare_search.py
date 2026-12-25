"""Time both searches serially on exactly the same signed inputs after serving."""

import asyncio
import os
import sqlite3
import time
from pathlib import Path

from decision import ensure, read, save
from fl2serve.config import Upstream as Settings
from fl2serve.store import find
from fl2serve.upstream import Upstream
from live import alternative
from prefill import prefill


async def compare(home):
    db = sqlite3.connect((home / "state/private.db").as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    ref = Upstream(
        Settings(
            os.environ["UPSTREAM"],
            "ds-r1-8b",
            Path(os.environ["UPSTREAM_KEY"]).read_text().strip(),
            swap=(2822, 3775),
        )
    )
    try:
        files = sorted((home / "load").glob("wave-*.json"))
        ensure(len(files) == 32, "incomplete schedule")
        out = []
        for file in files:
            for row in read(file)["rows"]:
                if not row.get("selected"):
                    continue
                req = row["req"]
                if not (home / "pending" / (req + ".json")).exists():
                    continue
                s = find(db, req)
                order = [("prefill", prefill), ("decode", alternative)]
                if len(out) % 2:
                    order.reverse()
                result = dict(req=req, first=order[0][0])
                for method, search in order:
                    start = time.perf_counter()
                    candidate = await search(ref, s, [128001])
                    result[method] = dict(
                        seconds=time.perf_counter() - start, choice=candidate
                    )
                out.append(result)
                if len(out) % 5 == 0:
                    print(len(out), flush=True)
        save(home / "load/search.json", out)
    finally:
        db.close()
        await ref.close()


if __name__ == "__main__":
    os.umask(0o077)
    asyncio.run(compare(Path(os.environ["HOME_DIR"])))
