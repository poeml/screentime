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


def _timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _event(row):
    row = dict(row)
    row["recorded_at"] = datetime.fromisoformat(row["recorded_at"])
    if row["recorded_at"].tzinfo is None:
        row["recorded_at"] = row["recorded_at"].replace(tzinfo=timezone.utc)
    return row


def snapshot(child_id):
    with open_ledger() as store:
        store._conn.execute("BEGIN")
        try:
            now = sample().boottime
            left = max(0, store.left(child_id, now))
            leases = store.open_leases(child_id)
            active = {lease.device_id for lease in leases if lease.remaining(now) > 0}
            devices = store._conn.execute(
                "SELECT d.device_id, d.display_name FROM devices d "
                "JOIN device_children dc ON dc.device_id = d.device_id "
                "WHERE dc.child_id = ? ORDER BY d.display_name", (child_id,)
            ).fetchall()
            entries = store._conn.execute(
                "SELECT seconds, reason, recorded_at FROM ledger "
                "WHERE child_id = ? ORDER BY julianday(recorded_at) DESC, rowid DESC LIMIT 10",
                (child_id,)
            ).fetchall()
            events = store._conn.execute(
                "SELECT 0 AS seconds, json_extract(result, '$.web_event') AS reason, "
                "json_extract(result, '$.recorded_at') AS recorded_at FROM commands "
                "WHERE json_extract(result, '$.child_id') = ? "
                "AND json_extract(result, '$.web_event') IN ('pause', 'resume') "
                "ORDER BY julianday(json_extract(result, '$.recorded_at')) DESC, rowid DESC LIMIT 10",
                (child_id,)
            ).fetchall()
            history = sorted([_event(row) for row in [*entries, *events]],
                             key=lambda row: row["recorded_at"], reverse=True)[:10]
            return {
                "left_seconds": left,
                "left_minutes": left // 60,
                "hours": left // 3600,
                "minutes": left // 60 % 60,
                "seconds": left % 60,
                "blocked": store.is_blocked(child_id),
                "has_open_leases": bool(leases),
                "devices": [{"name": d["display_name"], "reserved": d["device_id"] in active}
                            for d in devices],
                "entries": history,
            }
        finally:
            store._conn.execute("ROLLBACK")


def grant(child_id, operation_id, minutes):
    # Keep the original fingerprint for retries of existing positive grants.
    with open_ledger() as store:
        return store.credit(operation_id, child_id, minutes * 60, "parent web grant",
                            _timestamp())


class OpenReservations(StoreError):
    pass


class BalanceChanged(StoreError):
    pass


def adjust(child_id, operation_id, action, expected=None):
    """Atomic, idempotent demo-only controls.

    There is no MQTT authority here. Never release or revoke an open lease
    locally: the device might still be using it. Until the live integration
    exists, reject reductions and changes of permission with open leases.
    """
    if action in ("+5", "+15", "+30"):
        return grant(child_id, operation_id, int(action))
    if action not in ("-5", "-15", "-30", "reset", "pause", "resume"):
        raise StoreError("Unknown web action")
    if action == "reset" and (not isinstance(expected, int) or expected < 0):
        raise StoreError("Reset requires a confirmed balance")
    with open_ledger() as store:
        def body():
            store._require_child(child_id)
            if store.open_leases(child_id):
                raise OpenReservations("Open leases cannot be changed by this preview")
            left = max(0, store.balance(child_id).available)
            if action == "reset" and expected != left:
                raise BalanceChanged("Balance changed after confirmation")
            now = _timestamp()
            result = {"child_id": child_id, "seconds": 0}
            if action in ("pause", "resume"):
                blocked = action == "pause"
                if store.is_blocked(child_id) != blocked:
                    store._conn.execute(
                        "UPDATE children SET blocked = ? WHERE child_id = ?",
                        (int(blocked), child_id),
                    )
                    result.update(web_event=action, recorded_at=now)
            else:
                amount = left if action == "reset" else min(left, -int(action) * 60)
                if amount:
                    store._append_ledger(operation_id, child_id, -amount,
                                         "parent web reset" if action == "reset" else "parent web debit",
                                         now, None)
                    result["seconds"] = -amount
            return result
        return store._mutate(operation_id,
                             {"child": child_id, "web_action": action, "expected": expected},
                             body)


def ensure_child(child_id, name):
    """Create a zero-credit account without altering an existing one."""
    with open_ledger() as store:
        store._begin()
        try:
            store._conn.execute(
                "INSERT INTO children (child_id, display_name) VALUES (?, ?) "
                "ON CONFLICT(child_id) DO NOTHING", (child_id, name))
            store._conn.execute("COMMIT")
        except BaseException:
            store._conn.execute("ROLLBACK")
            raise
