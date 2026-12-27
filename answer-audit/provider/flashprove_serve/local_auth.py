"""Authentication shared by the customer adapter and its local clients."""

import os


def local_token() -> str:
    """Prefer the documented name. An explicitly empty value is an error."""
    value = os.getenv("FL2SERVE_LOCAL_TOKEN", os.getenv("PILOT_TOKEN"))
    if not value or not value.strip():
        raise ValueError("Set FL2SERVE_LOCAL_TOKEN for the local application")
    return value
