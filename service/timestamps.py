"""Timestamp format shared by persisted workspace events and public receipts."""
from datetime import datetime, timezone


def utc_timestamp():
    return datetime.now(timezone.utc).isoformat()
