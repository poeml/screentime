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
            left = max(0, store.left(child_id, now))
            minutes = left // 60
            # This is lifetime credit, not a daily quota. The ring is the
            # remaining share of all credited time, not an arbitrary capacity.
            percent = min(100, (100 * left // balance.credited) if balance.credited else 0)
            devices = store._conn.execute(
                "SELECT d.device_id, d.display_name FROM devices d "
                "JOIN device_children dc ON dc.device_id = d.device_id "
                "WHERE dc.child_id = ? ORDER BY d.display_name", (child_id,)
            ).fetchall()
            active = {lease.device_id for lease in store.open_leases(child_id)
                      if lease.remaining(now) > 0}
            entries = store._conn.execute(
                "SELECT seconds, reason, recorded_at FROM ledger "
                "WHERE child_id = ? ORDER BY recorded_at DESC, rowid DESC LIMIT 10",
                (child_id,)
            ).fetchall()
            return {
                "left_minutes": minutes,
                "hours": minutes // 60,
                "minutes": minutes % 60,
                "percent": percent,
                "available_minutes": max(0, balance.available) // 60,
                "credited_minutes": balance.credited // 60,
                "blocked": store.is_blocked(child_id),
                "devices": [{"name": d["display_name"], "reserved": d["device_id"] in active}
                            for d in devices],
                "entries": [dict(row) for row in entries],
            }
        finally:
            store._conn.execute("ROLLBACK")


def grant(child_id, operation_id, minutes):
    with open_ledger() as store:
        return store.credit(operation_id, child_id, minutes * 60, "parent web grant",
                            datetime.now(timezone.utc).isoformat(timespec="seconds"))
