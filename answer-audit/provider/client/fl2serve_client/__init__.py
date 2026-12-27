"""Client of FlashProve-Serve (hidden-zk/PROTOCOL.md)."""

from .audit import Audit, ChatAudit, Tools
from .billing import reconcile, reconcile_file
from .challenge import choose
from .client import Client
from .profile import Profile
from .record import Record, chat_turns, records
from .tools import FL2Verifier, HiddenZKVerifier
from .verdict import CheckFailed, Report, Unsettled, Verdict

__version__ = "1.0.0"
__all__ = [
    "Audit", "ChatAudit", "CheckFailed", "Client", "FL2Verifier", "HiddenZKVerifier", "Profile", "Record", "Report", "Tools", "Unsettled",
    "Verdict", "chat_turns", "choose", "reconcile", "reconcile_file", "records",
]
