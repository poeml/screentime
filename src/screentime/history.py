# SPDX-License-Identifier: GPL-3.0-or-later
"""Daily accounting, without creating an activity log or exposing session times."""
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .store import span


def instant(value):
    dt = datetime.fromisoformat(value)
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def report(store, child, now, stamp, zone, entries):
    try:
        tz = ZoneInfo(zone)
    except (ValueError, TypeError, ZoneInfoNotFoundError) as exc:
        raise ValueError("Invalid history timezone") from exc
    today = instant(stamp).astimezone(tz).date()
    days = {today - timedelta(days=i): dict(seconds=0, credits=0, deductions=0,
            spent=0, corrections=0, pending=False, free=False, devices={}) for i in range(30)}
    db = store._conn
    live = {x.lease_id: x.elapsed(now) for x in store.open_leases(child)}
    rows = db.execute("""
        SELECT l.device_id, l.opened_at, l.free_usage, l.settled_seconds, l.lease_id,
               m.lease_id AS metered, m.final_used, w.boot, l.opened_boottime
        FROM leases l LEFT JOIN metered_leases m ON m.lease_id=l.lease_id
        LEFT JOIN usage_windows w ON w.lease_id=l.lease_id
        WHERE l.child_id=?
    """, (child,))
    windows = {}
    for row in rows:
        start = instant(row["opened_at"])
        key = row["device_id"]
        day = start.astimezone(tz).date()
        if row["free_usage"]:
            if day in days:
                days[day]["free"] = True
            continue
        pending = row["lease_id"] in live or (row["metered"] is not None and row["final_used"] is None)
        duration = live.get(row["lease_id"], row["settled_seconds"] or 0)
        if row["final_used"] is not None:
            duration = row["final_used"]
        # Estimate day boundaries from opening plus consumed seconds, not the
        # receipt time of a delayed final report. Calendar days may be 23/25 h.
        origin = start
        end = start + timedelta(seconds=duration)
        while start < end and day <= today:
            tomorrow = day + timedelta(days=1)
            boundary = datetime.combine(tomorrow, datetime.min.time(), tz).astimezone(timezone.utc)
            stop = min(end, boundary)
            seconds = round((stop - start).total_seconds())
            if day in days:
                if row["boot"] is None:
                    days[day]["seconds"] += seconds
                else:
                    a = int(row["opened_boottime"]) + round((start-origin).total_seconds())
                    windows.setdefault((day, row["boot"]), []).append((a, a+seconds))
                days[day]["pending"] |= pending
                devices = days[day]["devices"]
                devices[key] = devices.get(key, 0) + seconds
            start, day = stop, tomorrow
    for (day, boot), intervals in windows.items():
        days[day]["seconds"] += span(intervals)
    # Retention carry is included in balance(). Reverse actual ledger deltas.
    balance = store.balance(child).balance
    wanted = {e["operation_id"]: e for e in entries if e["seconds"]}
    running = balance
    for row in db.execute("""
        SELECT entry_id, recorded_at, seconds, lease_id FROM ledger WHERE child_id=?
        AND julianday(recorded_at)>=julianday(?) ORDER BY julianday(recorded_at) DESC, rowid DESC""",
        (child, (instant(stamp)-timedelta(days=31)).isoformat())):
        date = instant(row["recorded_at"]).astimezone(tz).date()
        delta = row["seconds"]
        if date in days:
            if row["entry_id"] in wanted:
                wanted[row["entry_id"]]["saldo"] = running
            running -= delta
            if row["lease_id"] is None:
                field = "credits" if delta > 0 else "deductions"
            else:
                field = "corrections" if delta > 0 else "spent"
            days[date][field] += abs(delta)
    for date, data in days.items():
        data["date"] = date.isoformat()
        data["closing"] = balance
        balance += data["deductions"] + data["spent"] - data["credits"] - data["corrections"]
        data["opening"] = balance
    return list(days.values())
