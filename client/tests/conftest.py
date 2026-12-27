import sys
from pathlib import Path

import pytest

HERE = Path(__file__).parent
sys.path[:0] = [str(HERE), str(HERE.parent)]

from fl2serve_client import Audit, Client, FL2Verifier, HiddenZKVerifier, Tools
from provider import Provider, lay

FAKES = Tools(
    FL2Verifier((sys.executable, "-B", str(HERE / "fake_fl2_verifier.py"))),
    HiddenZKVerifier((sys.executable, "-B", str(HERE / "fake_fl2hz.py"))),
)


class World:
    """One provider and one client that talks to it."""

    def __init__(self, root, **options):
        self.root, self.provider = root, Provider(root / "profile", **options)
        self.client = Client("http://provider.test", self.provider.profile, root / "records", transport=self.provider.transport())

    def ask(self, question="Where is my refund", **options):
        return self.client.chat.completions.create(messages=[{"role": "user", "content": question}], **{"max_tokens": 48} | options)

    def served(self, answer):
        return self.provider.served[answer.stage1.receipt["req_id"]]

    def audit(self, answer, change=None, tools=FAKES):
        """An audit of one reply. `change` bends the bundle's files before the client sees them."""
        req_id = answer.stage1.receipt["req_id"]
        files = self.provider.audit([self.provider.served[req_id]])[req_id]
        if change:
            change(files)
        return Audit(self.provider.profile, answer.record, lay(files, answer.record.folder / "audit" / "aud_test"), tools).verify()


@pytest.fixture
def world(tmp_path):
    made = []

    def make(**options):
        made.append(World(tmp_path / f"world{len(made)}", **options))
        return made[-1]

    return make


def pytest_configure(config):
    config.addinivalue_line("markers", "real: runs FL2's verifier or fl2hz themselves and not this folder's stand-ins")


def pytest_terminal_summary(terminalreporter):
    passed = [x for x in terminalreporter.getreports("passed") if x.when == "call"]
    real = sum("real" in x.keywords for x in passed)
    terminalreporter.write_line(f"{real} passed with FL2's verifier or fl2hz themselves, {len(passed) - real} without (stand-ins or no tool)")
