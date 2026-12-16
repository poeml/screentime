# SPDX-License-Identifier: GPL-3.0-or-later
"""Narrow trusted-service command channel; not the public device protocol."""
import json
import logging
import re
import sqlite3
import time
import uuid

from . import accounts
from .mqtt import BrokerSettings, _paho
from .store import StoreError, NotFound, DowntimeConflict

ROOT = "screentime/web/v1"
REQUEST = ROOT + "/request/"
REPLY = ROOT + "/reply/"
log = logging.getLogger(__name__)


class AuthorityUnavailable(StoreError):
    """No authoritative answer; an operation may already have committed."""


def dispatch(store, now, raw, *, recorded_at=None):
    if not isinstance(raw, dict) or type(raw.get("v")) is not int or raw["v"] != 1:
        raise ValueError("Invalid service protocol")
    child = raw.get("child")
    if not isinstance(child, str) or not child or len(child) > 128 or any(c in child for c in "/+#\x00"):
        raise ValueError("Invalid child")
    method = raw.get("method")
    if method == "snapshot":
        return accounts.snapshot(store, child, now, live=True)
    if method == "history_snapshot":
        return accounts.snapshot(store, child, now, live=True,
                                 history_limit=accounts.HISTORY_PAGE_SIZE,
                                 history_offset=raw.get("offset"))
    if method == "retire_child":
        return accounts.retire_child(store, child)
    if method == "ensure":
        return accounts.ensure_child(store, child, raw.get("name"))
    if method == "register_device":
        return accounts.register_device(store, child, raw.get("device"), raw.get("name"), raw.get("principal"))
    if method == "revoke_device":
        return accounts.revoke_device(store, child, raw.get("device"), raw.get("principal"))
    if method in ("downtime", "downtime_config"):
        op = raw.get("operation")
        if not isinstance(op, str) or not op.startswith("web/") or len(op) > 200:
            raise ValueError("Invalid operation")
        if "start" not in raw or "end" not in raw:
            raise ValueError("Missing downtime boundaries")
        if method == "downtime_config":
            if type(raw.get("enabled")) is not bool:
                raise ValueError("Invalid downtime enabled flag")
            return store.set_downtime(op, child, raw["start"], raw["end"], enabled=raw["enabled"],
                                      now_boottime=now, recorded_at=recorded_at)
        return store.set_downtime(op, child, raw["start"], raw["end"],
                                  now_boottime=now, recorded_at=recorded_at)
    if method == "daily_refill":
        op = raw.get("operation")
        minutes = raw.get("minutes")
        if not isinstance(op, str) or not op.startswith("web/") or len(op) > 200 or type(minutes) is not int or not 0 <= minutes <= 1440 or store.is_retired(child):
            raise ValueError("Invalid daily refill")
        return store.set_daily_refill(op, child, minutes * 60)
    if method == "adjust":
        op = raw.get("operation")
        if not isinstance(op, str) or not op.startswith("web/") or len(op) > 200:
            raise ValueError("Invalid operation")
        return accounts.adjust_live(store, child, op, raw.get("action"), raw.get("expected"), now)
    raise ValueError("Unknown method")


def respond(store, now, topic, payload, broker, on_adjust=None, *, recorded_at=None):
    request = topic.removeprefix(REQUEST)
    if not topic.startswith(REQUEST) or not re.fullmatch(r"[a-f0-9]{32}", request):
        return
    try:
        if len(payload) > 16384:
            raise ValueError("Oversized request")
        raw = json.loads(payload)
        # A retry returns the original ledger result, but should not announce
        # an old credit as new. Server serializes dispatch and notification.
        fresh_adjust = False
        if isinstance(raw, dict) and raw.get("method") == "adjust":
            op = raw.get("operation")
            if isinstance(op, str):
                fresh_adjust = store._conn.execute(
                    "SELECT 1 FROM commands WHERE operation_id = ?", (op,)
                ).fetchone() is None
        data = dispatch(store, now, raw, recorded_at=recorded_at)
        result = {"v": 1, "ok": True, "data": data}
        if (fresh_adjust or raw.get("method") == "retire_child") and on_adjust is not None:
            try:
                on_adjust(raw, data)
            except Exception:
                # The booking committed. A failed advisory publication must
                # never turn that success into a failed booking.
                log.exception("Could not publish account change hint")
    except DowntimeConflict:
        log.info("Downtime change refused: outstanding permission overlaps proposed downtime")
        result = {"v": 1, "ok": False, "error": "downtime_conflict"}
    except accounts.AdjustmentPending:
        result = {"v": 1, "ok": False, "error": "adjustment_pending"}
    except accounts.OpenReservations:
        result = {"v": 1, "ok": False, "error": "open_reservations"}
    except accounts.BalanceChanged:
        result = {"v": 1, "ok": False, "error": "balance_changed"}
    except NotFound:
        result = {"v": 1, "ok": False, "error": "not_found"}
    except (StoreError, ValueError, TypeError):
        log.warning("Rejected web command", exc_info=True)
        result = {"v": 1, "ok": False, "error": "refused"}
    except (sqlite3.Error, OSError):
        log.exception("Web authority database error")
        result = {"v": 1, "ok": False, "error": "unavailable"}
    broker.publish(REPLY + request, json.dumps(result), retain=False)


def call(settings: BrokerSettings, method, child, timeout=5.0, **fields):
    """One clean connection, wait for SUBACK before sending; never retain.

    A retry uses a new correlation topic, but the same ledger operation ID.
    No cached balances or fallback to another ledger.
    """
    try:
        mqtt = _paho()
        from paho.mqtt.packettypes import PacketTypes
        from paho.mqtt.properties import Properties
    except (RuntimeError, ImportError) as exc:
        raise AuthorityUnavailable("MQTT library unavailable") from exc
    token = uuid.uuid4().hex
    target = REPLY + token
    client = mqtt.Client(client_id="zeitfarm-" + token, protocol=mqtt.MQTTv5)
    result = []
    subscribed = False
    failure = []
    sub_mid = None

    def on_connect(client, userdata, flags, reason, properties=None):
        nonlocal sub_mid
        if getattr(reason, "is_failure", False) or reason != 0:
            failure.append("Connection refused")
            return
        rc, sub_mid = client.subscribe(target, qos=1)
        if rc != mqtt.MQTT_ERR_SUCCESS:
            failure.append("Subscribe failed")

    def on_subscribe(client, userdata, mid, reasons, properties=None):
        nonlocal subscribed
        if mid == sub_mid:
            if not reasons or any(getattr(r, "is_failure", False) or
                                  (isinstance(r, int) and r >= 128) for r in reasons):
                failure.append("Subscription refused")
            else:
                subscribed = True

    def on_message(client, userdata, message):
        if message.topic == target and not message.retain:
            try:
                reply = json.loads(message.payload)
                if isinstance(reply, dict) and reply.get("v") == 1 and type(reply.get("ok")) is bool:
                    result.append(reply)
            except (ValueError, TypeError):
                failure.append("Invalid authority reply")

    client.on_connect = on_connect
    client.on_subscribe = on_subscribe
    client.on_message = on_message
    deadline = time.monotonic() + timeout

    def wait(predicate):
        while not predicate():
            remaining = deadline - time.monotonic()
            if failure or remaining <= 0:
                raise AuthorityUnavailable("No MQTT authority confirmation")
            if client.loop(timeout=min(.2, remaining)) != mqtt.MQTT_ERR_SUCCESS:
                raise AuthorityUnavailable("MQTT connection lost")

    try:
        client.tls_set_context(settings.tls())
        client.connect_timeout = timeout
        client.connect(settings.host, settings.port, keepalive=15, clean_start=True)
        wait(lambda: subscribed)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AuthorityUnavailable("No time left to send request")
        props = Properties(PacketTypes.PUBLISH)
        props.MessageExpiryInterval = max(1, int(remaining))
        info = client.publish(REQUEST + token, json.dumps({
            "v": 1, "method": method, "child": child, **fields,
        }), qos=1, retain=False, properties=props)
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            raise AuthorityUnavailable("MQTT publish failed")
        wait(lambda: bool(result))
    except AuthorityUnavailable:
        raise
    except (OSError, RuntimeError, ValueError) as exc:
        raise AuthorityUnavailable("MQTT authority unavailable") from exc
    finally:
        client.disconnect()
    reply = result[0]
    if reply["ok"]:
        if not isinstance(reply.get("data"), dict):
            raise AuthorityUnavailable("Invalid authority data")
        return reply["data"]
    errors = {
        "downtime_conflict": DowntimeConflict,
        "open_reservations": accounts.OpenReservations,
        "adjustment_pending": accounts.AdjustmentPending,
        "balance_changed": accounts.BalanceChanged,
        "not_found": NotFound,
        "refused": StoreError,
        "unavailable": AuthorityUnavailable,
    }
    raise errors.get(reply.get("error"), AuthorityUnavailable)("Authority refused request")
