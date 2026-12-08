# SPDX-License-Identifier: GPL-3.0-or-later
"""Development-only adapter to the existing authority, not a second ledger."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from django.conf import settings
from screentime.clock import sample
from screentime.store import Store, StoreError

@contextmanager
def open_ledger():
    path = Path(settings.SCREENTIME_LEDGER)
    # Require the dedicated demo filename (also for test fixtures) rather than
    # accidentally opening the default production ledger.db.
    if not settings.SCREENTIME_LEDGER or path.name != ".web-dev-ledger.db" or path.is_symlink() or not path.is_file():
        raise StoreError("A disposable .web-dev-ledger.db is required; run seed_demo")
    with Store(str(path)) as store:
        yield store


def snapshot(child_id):
    with open_ledger() as store:
        # Keep the separate reads in a single SQLite snapshot.
        store._conn.execute("BEGIN")
        try:
            now = sample().boottime
            balance = store.balance(child_id)
            return {
                "left_minutes": max(0, store.left(child_id, now)) // 60,
                "available_minutes": max(0, balance.available) // 60,
                "blocked": store.is_blocked(child_id),
                "devices": [lease.device_id for lease in store.open_leases(child_id)],
            }
        finally:
            store._conn.execute("ROLLBACK")


def grant(child_id, operation_id, minutes):
    with open_ledger() as store:
        return store.credit(operation_id, child_id, minutes * 60, "parent web grant",
                            datetime.now(timezone.utc).isoformat(timespec="seconds"))
