# SPDX-License-Identifier: GPL-3.0-or-later
"""Recurring local-time suspension, evaluated as real instants."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

UTC = timezone.utc


def validate(start, end, zone):
    if (start is None) != (end is None):
        raise ValueError("Both downtime boundaries must be supplied")
    if start is not None and (type(start) is not int or type(end) is not int
                             or not 0 <= start < 1440 or not 0 <= end < 1440
                             or start == end):
        raise ValueError("Invalid downtime boundaries")
    try:
        ZoneInfo(zone)
    except (ZoneInfoNotFoundError, TypeError, ValueError) as exc:
        raise ValueError("Invalid downtime timezone") from exc


def _boundary(day, minute, zone, *, end=False):
    """Choose earliest start/latest end if repeated, first valid minute if skipped."""
    local = datetime.combine(day, datetime.min.time()) + timedelta(minutes=minute)
    while True:
        candidates = set()
        for fold in (0, 1):
            instant = local.replace(tzinfo=zone, fold=fold).astimezone(UTC)
            if instant.astimezone(zone).replace(tzinfo=None) == local:
                candidates.add(instant)
        if candidates:
            return max(candidates) if end else min(candidates)
        local += timedelta(minutes=1)


def seconds_until_downtime(recorded_at, start, end, zone):
    """Zero during downtime; otherwise real seconds to the next start.

    Half-open intervals: start inclusive, end exclusive. DST ambiguity is
    resolved conservatively so the repeated hour cannot reopen a session.
    """
    now = datetime.fromisoformat(recorded_at.replace("Z", "+00:00"))
    if now.tzinfo is None:
        raise ValueError("Downtime requires an offset-aware clock")
    now = now.astimezone(UTC)
    zone = ZoneInfo(zone)
    day = now.astimezone(zone).date()
    starts = []
    for offset in (-1, 0, 1, 2):
        date = day + timedelta(days=offset)
        a = _boundary(date, start, zone)
        b = _boundary(date + timedelta(days=int(end < start)), end, zone, end=True)
        if a <= now < b:
            return 0.0
        if a > now and a < b:
            starts.append(a)
    return (min(starts) - now).total_seconds()
