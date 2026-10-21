"""Who works in the editor now: kept in the memory of the Flask process only.

Every call of the change feed refreshes its user; users without a call during the
last ACTIVE_SECONDS are not shown. Nothing is written to the database.
"""
import threading
import time

from gear_xls.storage.db import utc_now

ACTIVE_SECONDS = 45
_lock = threading.Lock()
_seen = {}


def touch(login, display_name, role, editing, now=None):
    entry = {"login": login, "display_name": display_name or login, "role": role,
             "editing": bool(editing), "last_seen": utc_now()}
    with _lock:
        _seen[login] = (time.monotonic() if now is None else now, entry)


def active(now=None):
    """Users seen during the last ACTIVE_SECONDS, by display name."""
    now = time.monotonic() if now is None else now
    with _lock:
        for login in [login for login, (seen, _) in _seen.items() if now - seen > ACTIVE_SECONDS]:
            del _seen[login]
        entries = [dict(entry) for _, entry in _seen.values()]
    return sorted(entries, key=lambda entry: str(entry["display_name"]).casefold())


def active_count(now=None):
    return len(active(now))
