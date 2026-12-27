import asyncio
import os
from pathlib import Path

from interventions import install
from live import serve

os.umask(0o077)
asyncio.run(serve(Path(os.environ["HOME_DIR"]), 1, install))
