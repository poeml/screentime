# SPDX-License-Identifier: GPL-3.0-or-later
"""Select exactly one authority; local disposable ledger or trusted MQTT."""
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from django.conf import settings
from screentime.clock import sample
from screentime.store import Store, StoreError
from screentime import accounts, web_rpc
from screentime.mqtt import BrokerSettings
from screentime.accounts import OpenReservations, BalanceChanged, AdjustmentPending
from screentime.web_rpc import AuthorityUnavailable

@contextmanager
def open_ledger():
    if settings.SCREENTIME_AUTHORITY != "local":
        raise StoreError("Local ledger disabled in MQTT mode")
    path = Path(settings.SCREENTIME_LEDGER)
    # Require the dedicated demo filename (also for test fixtures) rather than
    # accidentally opening the default production ledger.db.
    if not settings.SCREENTIME_LEDGER or path.name != ".web-dev-ledger.db" or path.is_symlink() or not path.is_file():
        raise StoreError("A disposable .web-dev-ledger.db is required; run seed_demo")
    with Store(str(path)) as store:
        # This is explicitly the disposable local demo, not production.
        store.migrate()
        yield store


def _call(method, child_id, **fields):
    return web_rpc.call(BrokerSettings(**settings.SCREENTIME_WEB_BROKER), method, child_id, **fields)


def snapshot(child_id, *, history_offset=None):
    if settings.SCREENTIME_AUTHORITY == "mqtt":
        state = (_call("snapshot", child_id) if history_offset is None
                 else _call("history_snapshot", child_id, offset=history_offset, zone=settings.TIME_ZONE))
    else:
        with open_ledger() as store:
            now = sample().boottime
            schedule = accounts.scheduled_pause(store, child_id)
            if schedule and accounts.pause_left(store, schedule, now) <= 0:
                accounts.adjust_live(store, child_id, "scheduled/" + schedule["operation_id"], "pause", None, now)
            options = {} if history_offset is None else {
                "report_zone": settings.TIME_ZONE, "history_limit": accounts.HISTORY_PAGE_SIZE, "history_offset": history_offset}
            state = accounts.snapshot(store, child_id, sample().boottime, **options)
    for entry in state["entries"]:
        entry["recorded_at"] = datetime.fromisoformat(entry["recorded_at"])
    return state


def ensure_child(child_id, name):
    if settings.SCREENTIME_AUTHORITY == "mqtt":
        return _call("ensure", child_id, name=name)
    with open_ledger() as store:
        return accounts.ensure_child(store, child_id, name)


def adjust(child_id, operation_id, action, expected=None):
    if settings.SCREENTIME_AUTHORITY == "mqtt":
        return _call("adjust", child_id, operation=operation_id, action=action, expected=expected)
    with open_ledger() as store:
        if action in (*accounts.PAUSE_DELAYS, "cancel") or (
                action == "pause" and accounts.scheduled_pause(store, child_id)):
            if store.open_leases(child_id):
                raise OpenReservations()
            return accounts.adjust_live(store, child_id, operation_id, action, expected, sample().boottime)
        return accounts.adjust(store, child_id, operation_id, action, expected)


def register_device(child_id, device_id, name, principal):
    if settings.SCREENTIME_AUTHORITY != "mqtt":
        raise StoreError("Device pairing requires the MQTT authority")
    return _call("register_device", child_id, device=device_id, name=name, principal=principal)


def revoke_device(child_id, device_id, principal):
    if settings.SCREENTIME_AUTHORITY != "mqtt":
        raise StoreError("Device pairing requires the MQTT authority")
    return _call("revoke_device", child_id, device=device_id, principal=principal)


def retire_child(child_id):
    if settings.SCREENTIME_AUTHORITY == "mqtt":
        return _call("retire_child", child_id)
    with open_ledger() as store:
        return accounts.retire_child(store, child_id)


def set_daily_refill(child_id, operation_id, minutes):
    if settings.SCREENTIME_AUTHORITY == "mqtt":
        return _call("daily_refill", child_id, operation=operation_id, minutes=minutes)
    with open_ledger() as store:
        return store.set_daily_refill(operation_id, child_id, minutes * 60)


def set_downtime(child_id, operation_id, start, end, enabled):
    if settings.SCREENTIME_AUTHORITY == "mqtt":
        return _call("downtime_config", child_id, operation=operation_id, start=start, end=end, enabled=enabled)
    with open_ledger() as store:
        return store.set_downtime(operation_id, child_id, start, end, enabled=enabled)
