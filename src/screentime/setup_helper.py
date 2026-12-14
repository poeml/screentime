# SPDX-License-Identifier: GPL-3.0-or-later
"""Fixed-operation root helper. No shell, arbitrary commands or raw logs."""
import json
import os
import re
import sys
import threading
import tomllib
from types import SimpleNamespace
from urllib.parse import urlsplit
from . import pair_client, device_pair, setup_inventory, setup_gnome, setup_manage
from .mqtt import BrokerSettings, _paho

STEPS = ("admin", "key", "paired", "saved", "service", "broker", "gnome")
MAX_REQUEST = 8192

def validate(data):
    required = {"url", "user", "code", "start"}
    if (not isinstance(data, dict) or not required <= set(data)
            or set(data) - required - {"gnome", "enforce"}
            or type(data.get("gnome", False)) is not bool
            or type(data.get("enforce", False)) is not bool):
        raise ValueError("invalid request")
    url, user, code, start = (data[k] for k in ("url", "user", "code", "start"))
    if not all(isinstance(v, str) for v in (url, user, code)) or type(start) is not bool:
        raise ValueError("invalid types")
    if len(url) > 1024 or any(c.isspace() for c in url):
        raise ValueError("invalid URL")
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment or not re.fullmatch(r"(?:/[A-Za-z0-9_-]+)*/?", parsed.path)):
        raise ValueError("invalid portal URL")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", user) or (code and not re.fullmatch(r"[A-Za-z0-9_-]{32}", code)):
        raise ValueError("invalid login or code")
    return SimpleNamespace(url=url, user=user, start=start, enforce=data.get("enforce", False))

def broker_check(final):
    """Confirm MQTT CONNACK over verified mutual TLS; never request a lease."""
    with (final / "client.toml").open("rb") as stream:
        settings = BrokerSettings(**tomllib.load(stream)["broker"])
    mqtt = _paho()
    client = mqtt.Client(protocol=mqtt.MQTTv5)
    client.tls_set_context(settings.tls())
    ready = threading.Event()
    accepted = []
    def connected(client, userdata, flags, reason, properties=None):
        accepted.append(not getattr(reason, "is_failure", False) and
                        (not isinstance(reason, int) or reason == 0))
        ready.set()
    client.on_connect = connected
    client.connect_async(settings.host, settings.port, settings.keepalive)
    client.loop_start()
    try:
        if not ready.wait(15) or not accepted[0]:
            raise RuntimeError("broker not confirmed")
    finally:
        client.disconnect()
        client.loop_stop()

def emit(step, status):
    print(json.dumps({"step": step, "status": status}), flush=True)

def execute(data, report=emit, show_pair=None, cancel=None):
    args = validate(data)
    last = "admin"
    def progress(step):
        nonlocal last
        report(step, "ok")
        last = STEPS[min(STEPS.index(step) + 1, len(STEPS) - 1)]
    progress("admin")
    try:
        if data["code"]:
            final = pair_client.pair(args, read_code=lambda: data["code"], progress=progress, quiet=True)
        else:
            final = device_pair.pair_qr(args, show_pair or emit_pair, progress=progress, quiet=True, cancel=cancel)
        if not args.start:
            report("service", "skipped")
        last = "broker"
        broker_check(final)
        progress("broker")
        if data.get("gnome", True):
            state = setup_gnome.configure(args.user, "enable")
            report("gnome", "ok" if state == "enabled" else "skipped" if state == "missing" else "failed")
        else:
            report("gnome", "skipped")
    except device_pair.PairFlowError as exc:
        report(last, "failed")
        return {"cancelled": 2, "expired": 3, "declined": 4, "unavailable": 5}.get(exc.status, 1)
    except Exception:
        # Never pass exception messages, subprocess output, credentials or URLs
        # through the GUI/support protocol. Last completed stage is diagnostic.
        report(last, "failed")
        return 1
    return 0

def emit_pair(url, code):
    print(json.dumps({"pair_url": url, "control_code": code}), flush=True)


def change_extension(data):
    """Only change an existing paired account, never an arbitrary user."""
    if (not isinstance(data, dict) or set(data) != {"operation", "id", "enabled"}
            or data["operation"] != "gnome" or not isinstance(data["id"], str)
            or type(data["enabled"]) is not bool):
        raise ValueError("invalid extension request")
    rows = setup_inventory.inventory()
    row = next((r for r in rows if r["id"] == data["id"] and r["configured"]), None)
    if row is None:
        raise ValueError("unknown pairing")
    state = setup_gnome.configure(row["user"], "enable" if data["enabled"] else "disable")
    return state == ("enabled" if data["enabled"] else "disabled")

def main():
    if os.geteuid() != 0 or len(sys.argv) != 1:
        return 1
    try:
        raw = sys.stdin.buffer.readline(MAX_REQUEST + 1)
        if len(raw) > MAX_REQUEST:
            raise ValueError
        data = json.loads(raw)
        if data == {"operation": "inventory"}:
            print(json.dumps({"inventory": setup_inventory.inventory()}), flush=True)
            return 0
        if isinstance(data, dict) and data.get("operation") == "gnome":
            ok = change_extension(data)
            print(json.dumps({"inventory": setup_inventory.inventory()}), flush=True)
            return 0 if ok else 1
        if data == {"operation": "archive_legacy"}:
            try:
                setup_manage.archive_legacy()
                rc = 0
            except Exception:
                rc = 1
            print(json.dumps({"inventory": setup_inventory.inventory()}), flush=True)
            return rc
        if isinstance(data, dict) and data.get("operation") in ("edit", "remove"):
            try:
                cleanup = setup_manage.manage(data)
                rc = 6 if data['operation'] == 'remove' and cleanup is False else 0
            except Exception:
                rc = 1
            print(json.dumps({"inventory": setup_inventory.inventory()}), flush=True)
            return rc
        cancel = threading.Event()
        def watch_input():
            try:
                os.read(0, 1)
            except OSError:
                pass
            finally:
                cancel.set()
        threading.Thread(target=watch_input, daemon=True).start()
        rc = execute(data, cancel=cancel)
        # Re-read even on partial failure: a configuration may already exist.
        try:
            print(json.dumps({"inventory": setup_inventory.inventory()}), flush=True)
        except Exception:
            pass
        return rc
    except Exception:
        emit("admin", "failed")
        return 1
