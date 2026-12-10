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
from . import pair_client
from .mqtt import BrokerSettings, _paho

STEPS = ("admin", "key", "paired", "saved", "service", "broker")
MAX_REQUEST = 8192

def validate(data):
    if not isinstance(data, dict) or set(data) != {"url", "user", "code", "start"}:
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
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", user) or not re.fullmatch(r"[A-Za-z0-9_-]{32}", code):
        raise ValueError("invalid login or code")
    return SimpleNamespace(url=url, user=user, start=start)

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

def execute(data, report=emit):
    args = validate(data)
    last = "admin"
    def progress(step):
        nonlocal last
        last = step
        report(step, "ok")
    progress("admin")
    try:
        final = pair_client.pair(args, read_code=lambda: data["code"], progress=progress, quiet=True)
        if not args.start:
            report("service", "skipped")
        last = "broker"
        broker_check(final)
        progress("broker")
    except Exception:
        # Never pass exception messages, subprocess output, credentials or URLs
        # through the GUI/support protocol. Last completed stage is diagnostic.
        report(last, "failed")
        return 1
    return 0

def main():
    if os.geteuid() != 0 or len(sys.argv) != 1:
        return 1
    try:
        raw = sys.stdin.buffer.read(MAX_REQUEST + 1)
        if len(raw) > MAX_REQUEST:
            raise ValueError
        return execute(json.loads(raw))
    except Exception:
        emit("admin", "failed")
        return 1
