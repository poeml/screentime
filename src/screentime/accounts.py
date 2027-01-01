# SPDX-License-Identifier: GPL-3.0-or-later
"""Parent account operations shared by the demo and the MQTT authority."""
from datetime import datetime, timezone
import re
import time
import math
from .store import StoreError


def _timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _event(row):
    row = dict(row)
    if row["reason"] == "pause":
        row["operation_id"] = row["operation_id"].removeprefix("scheduled/")
    stamp = datetime.fromisoformat(row["recorded_at"])
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    row["recorded_at"] = stamp.astimezone(timezone.utc).isoformat()
    return row


def ensure_child(store, child_id, name):
    """Provision at zero; an existing account's balance and name are untouched."""
    if not isinstance(child_id, str) or not child_id or len(child_id) > 128:
        raise StoreError("Invalid child ID")
    if not isinstance(name, str) or not name.strip() or len(name) > 100:
        raise StoreError("Invalid child name")
    store._begin()
    try:
        store._conn.execute(
            "INSERT INTO children (child_id, display_name) VALUES (?, ?) "
            "ON CONFLICT(child_id) DO NOTHING", (child_id, name))
        store._conn.execute("COMMIT")
    except BaseException:
        store._conn.execute("ROLLBACK")
        raise
    return {"child_id": child_id}


HISTORY_PAGE_SIZE = 20
MAX_HISTORY_OFFSET = 1_000_000


PAUSE_DELAYS = {"pause30": 30, "pause60": 60, "pause300": 300}


def pause_left(store, row, now):
    if row["boot"] == store.boot:
        return row["deadline"] - now
    return min(300, row["wall_deadline"] - time.time())


def scheduled_pause(store, child_id):
    return store._conn.execute("SELECT * FROM scheduled_pauses WHERE child_id=?",
                               (child_id,)).fetchone()


def snapshot(store, child_id, now, *, live=False, history_limit=10, history_offset=0, report_zone=None):
    if (type(history_limit) is not int or not 1 <= history_limit <= 100
            or type(history_offset) is not int or not 0 <= history_offset <= MAX_HISTORY_OFFSET):
        raise ValueError("Invalid history page")
    store._conn.execute("BEGIN")
    try:
        left = max(0, store.left(child_id, now))
        leases = store.open_leases(child_id)
        pending = store.pending_adjustment(child_id) if live else None
        schedule = scheduled_pause(store, child_id)
        active = {lease.device_id for lease in leases if lease.remaining(now) > 0}
        devices = store._conn.execute(
            "SELECT d.device_id, d.display_name, s.contact_day, s.client_version FROM devices d "
            "LEFT JOIN device_status s ON s.device_id=d.device_id "
            "JOIN device_children dc ON dc.device_id = d.device_id "
            "WHERE dc.child_id = ? ORDER BY d.display_name", (child_id,)
        ).fetchall()
        # Page the combined event stream at the authority, never load the
        # whole ledger into a live PWA refresh. Stable tie-breaks are needed
        # when several bookings share a timestamp.
        rows = store._conn.execute(
            "SELECT operation_id, seconds, reason, recorded_at FROM ("
            "SELECT entry_id AS operation_id, seconds, reason, recorded_at, "
            "0 AS source_order, rowid AS row_order FROM ledger WHERE child_id = ? "
            "UNION ALL "
            "SELECT operation_id, 0 AS seconds, json_extract(result, '$.web_event') AS reason, "
            "json_extract(result, '$.recorded_at') AS recorded_at, "
            "1 AS source_order, rowid AS row_order FROM commands "
            "WHERE json_extract(result, '$.child_id') = ? "
            "AND json_extract(result, '$.web_event') IN ('pause', 'resume', 'unlimited', 'limited')"
            ") ORDER BY julianday(recorded_at) DESC, source_order, row_order DESC LIMIT ? OFFSET ?",
            (child_id, child_id, history_limit + 1, history_offset)
        ).fetchall()
        history = [_event(row) for row in rows[:history_limit]]
        overview = {}
        if report_zone is not None:
            from .history import report
            overview["days"] = report(store, child_id, now, _timestamp(), report_zone, history)
        refill = store._conn.execute("SELECT target_seconds FROM daily_refill WHERE child_id=?", (child_id,)).fetchone()
        downtime = store.downtime_settings(child_id)
        def hhmm(minutes):
            return f"{minutes // 60:02d}:{minutes % 60:02d}"
        return {
            "pause_seconds": max(0, math.ceil(pause_left(store, schedule, now))) if schedule else None,
            "downtime_enabled": bool(downtime and downtime["enabled"]),
            "downtime_start": hhmm(downtime[0]) if downtime else "22:00",
            "downtime_end": hhmm(downtime[1]) if downtime else "08:00",
            "downtime_active": bool(downtime and store.downtime_remaining(child_id, _timestamp()) == 0),
            "daily_refill_minutes": refill[0] // 60 if refill else 0,
            "left_seconds": left,
            # Relative durations only: the browser never compares its clock
            # to the authority clock. Stop each countdown at its own deadline.
            "available_seconds": store.balance(child_id).available,
            "lease_remaining_ms": [max(0, int(lease.remaining(now) * 1000)) for lease in leases if not lease.free_usage],
            "left_minutes": left // 60,
            "hours": left // 3600,
            "minutes": left // 60 % 60,
            "seconds": left % 60,
            "blocked": store.is_blocked(child_id),
            "unlimited": store.is_unlimited(child_id),
            "live_controls": live,
            "pending_action": (pending["action"] if pending else None),
            "has_open_leases": bool(leases),
            "has_provisional_usage": store.has_provisional_usage(child_id) if live else False,
            "devices": [{"id": d["device_id"], "name": d["display_name"],
                         **({"contact_day": d["contact_day"], "client_version": d["client_version"]}
                            if d["contact_day"] else {}), "reserved": d["device_id"] in active}
                        for d in devices],
            **overview,
            "entries": history,
            "history_has_more": len(rows) > history_limit,
        }
    finally:
        store._conn.execute("ROLLBACK")



# A single deliberate booking, in the same five-minute increments as the UI.
MAX_BOOKING_MINUTES = 1440


def booking_minutes(action):
    if not isinstance(action, str) or not re.fullmatch(r"[+-][1-9][0-9]{0,3}", action):
        return None
    minutes = int(action)
    if abs(minutes) > MAX_BOOKING_MINUTES or minutes % 5:
        return None
    return minutes


class OpenReservations(StoreError):
    pass


class BalanceChanged(StoreError):
    pass


def adjust(store, child_id, operation_id, action, expected=None):
    """Atomic, idempotent parent controls.

    Never release or revoke an open lease
    locally: the device might still be using it. Until the live cancellation protocol
    exists, reject reductions and changes of permission with open leases.
    """
    if store.is_retired(child_id):
        raise StoreError("Child retired")
    minutes = booking_minutes(action)
    if minutes is not None and minutes > 0:
        return store.credit(operation_id, child_id, minutes * 60, "parent web grant", _timestamp())
    if minutes is None and action not in ("reset", "pause", "resume", "unlimited", "limited"):
        raise StoreError("Unknown web action")
    if action == "reset" and (type(expected) is not int or expected < 0):
        raise StoreError("Reset requires a confirmed balance")
    def body():
        store._require_child(child_id)
        if store.is_retired(child_id):
            raise StoreError("Child retired")
        if store.open_leases(child_id):
            raise OpenReservations("Open leases cannot be changed by this preview")
        left = max(0, store.balance(child_id).available)
        if action == "reset" and expected != left:
            raise BalanceChanged("Balance changed after confirmation")
        now = _timestamp()
        result = {"child_id": child_id, "seconds": 0}
        if action in ("unlimited", "limited"):
            store._conn.execute("UPDATE children SET unlimited=? WHERE child_id=?", (int(action == "unlimited"), child_id))
            result.update(web_event=action, recorded_at=now)
        elif action in ("pause", "resume"):
            blocked = action == "pause"
            if store.is_blocked(child_id) != blocked:
                store._conn.execute(
                    "UPDATE children SET blocked = ? WHERE child_id = ?",
                    (int(blocked), child_id),
                )
                result.update(web_event=action, recorded_at=now)
        else:
            if action == "reset":
                store.cancel_old_refunds(child_id)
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




def _device_identity(device_id, principal):
    if not isinstance(device_id, str) or not re.fullmatch(r"zf-dev-[0-9a-f]{32}", device_id):
        raise StoreError("Invalid managed device ID")
    if not isinstance(principal, str) or not re.fullmatch(r"zf-pair-[0-9a-f]{32}", principal):
        raise StoreError("Invalid credential ID")


def register_device(store, child_id, device_id, name, principal):
    """One idempotent authorization per credential. Never revive a revoked one."""
    _device_identity(device_id, principal)
    if store.is_retired(child_id):
        raise StoreError("Child retired")
    if not isinstance(name, str) or not name.strip() or len(name) > 100:
        raise StoreError("Invalid device name")
    def body():
        store._require_child(child_id)
        if store.is_retired(child_id):
            raise StoreError("Child retired")
        if store._conn.execute("SELECT 1 FROM commands WHERE operation_id = ?",
                               ("web/device-revoke/" + principal,)).fetchone():
            raise StoreError("Credential already revoked")
        store._conn.execute(
            "INSERT INTO devices (device_id, display_name) VALUES (?, ?) "
            "ON CONFLICT(device_id) DO NOTHING", (device_id, name))
        store._conn.execute(
            "INSERT INTO device_children (device_id, child_id) VALUES (?, ?) "
            "ON CONFLICT(device_id, child_id) DO NOTHING", (device_id, child_id))
        # Managed enrollment approves the privileged Zeitfarm meter.
        store._conn.execute("INSERT OR IGNORE INTO trusted_meters VALUES (?,?)",
                            (device_id, child_id))
        return {"device_id": device_id, "child_id": child_id}
    return store._mutate("web/device-register/" + principal,
                         {"child": child_id, "device": device_id}, body)


def revoke_device(store, child_id, device_id, principal):
    """Refuse future renewals; never release an outstanding offline lease."""
    _device_identity(device_id, principal)
    def body():
        store._conn.execute("DELETE FROM device_children WHERE device_id = ? AND child_id = ?",
                            (device_id, child_id))
        return {"device_id": device_id, "child_id": child_id}
    return store._mutate("web/device-revoke/" + principal,
                         {"child": child_id, "device": device_id}, body)

def retire_child(store, child_id):
    """Refuse future access permanently; settle outstanding grants normally."""
    store._begin()
    try:
        store._conn.execute("DELETE FROM scheduled_pauses WHERE child_id=?", (child_id,))
        # Even an unprovisioned portal account gets a durable tombstone.
        store._conn.execute(
            "INSERT INTO children(child_id, display_name) VALUES (?, 'Retired') "
            "ON CONFLICT(child_id) DO NOTHING", (child_id,))
        store._conn.execute("UPDATE children SET retired=1, blocked=1, unlimited=0 WHERE child_id=?", (child_id,))
        store._conn.execute("DELETE FROM device_children WHERE child_id=?", (child_id,))
        pending = store.pending_adjustment(child_id)
        if store.open_leases(child_id) and pending is None:
            store._conn.execute(
                "INSERT INTO live_adjustments(operation_id, child_id, action, requested_at) VALUES (?, ?, 'pause', ?)",
                ("web/retire/" + child_id, child_id, _timestamp()))
        pending = store.pending_adjustment(child_id)
        store._conn.execute("COMMIT")
        return {"child_id": child_id, "seconds": 0, "pending": pending is not None, "retired": True}
    except BaseException:
        store._conn.execute("ROLLBACK")
        raise



class AdjustmentPending(StoreError):
    """Wait for the previous live change to finish; never overlap barriers."""


def adjust_live(store, child_id, operation_id, action, expected, now):
    """Queue a durable withdrawal before releasing any outstanding reservation.

    Positive credit and idle adjustments are still single transactions. An
    active reduction is applied only once every old lease is settled, with
    no new grants during the barrier. A pause blocks grants immediately.
    """
    minutes = booking_minutes(action)
    if minutes is None and action not in (*PAUSE_DELAYS, "cancel", "reset", "pause", "resume", "unlimited", "limited"):
        raise StoreError("Unknown web action")
    if action == "reset" and (type(expected) is not int or expected < 0):
        raise StoreError("Reset requires a confirmed balance")
    if minutes is not None and minutes > 0:
        fingerprint = {"child": child_id, "seconds": minutes * 60,
                       "reason": "parent web grant"}
    else:
        fingerprint = {"child": child_id, "web_action": action, "expected": expected}

    def body():
        store._require_child(child_id)
        if store.is_retired(child_id):
            raise StoreError("Child retired")
        schedule = scheduled_pause(store, child_id)
        if action in PAUSE_DELAYS:
            if schedule or store.is_blocked(child_id) or store.pending_adjustment(child_id):
                raise AdjustmentPending("Pause already pending")
            delay = PAUSE_DELAYS[action]
            store._conn.execute("INSERT INTO scheduled_pauses VALUES (?,?,?,?,?)",
                                (child_id, operation_id, store.boot, now + delay, time.time() + delay))
            return {"child_id": child_id, "seconds": 0, "schedule_changed": True}
        if action == "cancel":
            if not schedule or pause_left(store, schedule, now) <= 0:
                raise AdjustmentPending("No upcoming pause")
            store._conn.execute("DELETE FROM scheduled_pauses WHERE child_id=?", (child_id,))
            return {"child_id": child_id, "seconds": 0, "schedule_changed": True}
        if action == "pause":
            store._conn.execute("DELETE FROM scheduled_pauses WHERE child_id=?", (child_id,))
        if store.pending_adjustment(child_id):
            raise AdjustmentPending("A previous change is still pending")
        leases = store.open_leases(child_id)
        stamp = _timestamp()
        result = {"child_id": child_id, "seconds": 0}
        if minutes is not None and minutes > 0:
            store._append_ledger(operation_id, child_id, minutes * 60,
                                 "parent web grant", stamp, None)
            return {"entry_id": operation_id, "child_id": child_id,
                    "seconds": minutes * 60}
        left = max(0, store.left(child_id, now))
        # During usage the displayed balance counts down between opening the
        # confirmation and submitting it. Never reset a larger balance than
        # the parent confirmed.
        if action == "reset" and (expected < left or (not leases and expected != left)):
            raise BalanceChanged("Balance changed after confirmation")
        if action in ("unlimited", "limited"):
            if store.is_unlimited(child_id) == (action == "unlimited"):
                return result
            result.update(web_event=action, recorded_at=stamp)
            if not leases:
                store._conn.execute("UPDATE children SET unlimited=? WHERE child_id=?", (int(action == "unlimited"), child_id))
                return result
        if action in ("pause", "resume"):
            blocked = action == "pause"
            if action == "resume" and leases:
                raise AdjustmentPending("Outstanding reservations must settle before resuming")
            if store.is_blocked(child_id) != blocked:
                store._conn.execute("UPDATE children SET blocked = ? WHERE child_id = ?",
                                    (int(blocked), child_id))
                result.update(web_event=action, recorded_at=stamp)
            if action == "resume":
                return result
        # A saved balance edit during unlimited usage does not withdraw
        # any paid reservation: free leases never reserve those seconds.
        balance_only = (action == "reset" or minutes is not None) and not any(
            not lease.free_usage for lease in leases)
        if leases and not balance_only:
            store._conn.execute(
                "INSERT INTO live_adjustments(operation_id, child_id, action, requested_at) "
                "VALUES (?, ?, ?, ?)", (operation_id, child_id, action, stamp))
            result["pending"] = True
        elif action != "pause":
            if action == "reset":
                store.cancel_old_refunds(child_id)
            amount = left if action == "reset" else min(left, -minutes * 60)
            if amount:
                store._append_ledger(operation_id, child_id, -amount,
                                     "parent web reset" if action == "reset" else "parent web debit",
                                     stamp, None)
            result["seconds"] = -amount
        return result

    result = store._mutate(operation_id, fingerprint, body)
    # Retry of an accepted operation must report its current completion,
    # without replaying the debit or overwriting a newer operation.
    row = store._conn.execute(
        "SELECT completed_at, applied_seconds FROM live_adjustments WHERE operation_id = ?",
        (operation_id,)).fetchone()
    if row and row["completed_at"] is not None:
        result = dict(result, pending=False, seconds=row["applied_seconds"])
    return result


def finish_adjustment(store, child_id):
    """Atomically finish the debit/reset after all old grants are accounted for."""
    store._begin()
    try:
        row = store.pending_adjustment(child_id)
        if row is None or store.open_leases(child_id):
            store._conn.execute("ROLLBACK")
            return None
        action, op = row["action"], row["operation_id"]
        stamp = _timestamp()
        available = max(0, store.balance(child_id).available)
        if action == "reset":
            store.cancel_old_refunds(child_id)
        if action in ("unlimited", "limited") and not store.is_retired(child_id):
            store._conn.execute("UPDATE children SET unlimited=? WHERE child_id=?", (int(action == "unlimited"), child_id))
        amount = (0 if action in ("pause", "unlimited", "limited") else available if action == "reset"
                  else min(available, -booking_minutes(action) * 60))
        if amount:
            store._append_ledger(op, child_id, -amount,
                                 "parent web reset" if action == "reset" else "parent web debit",
                                 stamp, None)
        store._conn.execute(
            "UPDATE live_adjustments SET completed_at = ?, applied_seconds = ? "
            "WHERE operation_id = ?", (stamp, -amount, op))
        store._conn.execute("COMMIT")
        return {"operation_id": op, "child_id": child_id, "action": action,
                "seconds": -amount}
    except BaseException:
        store._conn.execute("ROLLBACK")
        raise
