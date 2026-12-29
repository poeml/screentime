"""``screentime.mqtt`` – the only module that knows what a broker is.

Everything above this file talks to :class:`screentime.server.Broker` or
:class:`screentime.client.Link`.  This is one implementation of both, and the
only place where ``paho`` is imported — so the tests, and any other transport
somebody writes later, never need it.

TLS is not optional.  Once the broker is reachable from the internet (ADR 0003)
a plaintext connection is not a small risk, it is a lost device away from an
open time account.  Each machine gets its own client certificate, and the
broker maps that certificate to the topic tree it may use.
"""

# Copyright (C) 2026 Dr. Peter Pöml
#
# SPDX-License-Identifier: GPL-3.0-or-later
#
# This program is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free Software
# Foundation, either version 3 of the License, or (at your option) any later
# version.  See LICENSE for the full text.
#

from __future__ import annotations

import json
import logging
from . import __version__
import os
import ssl
from dataclasses import dataclass, field
from typing import Callable

log = logging.getLogger("screentime.mqtt")


class MqttUnavailable(RuntimeError):
    """``paho-mqtt`` is not installed, or the connection could not be made."""


@dataclass
class BrokerSettings:
    """Where the broker is and how to prove who we are."""

    #: No default on purpose: a certificate carries a DNS name, and dialling
    #: "localhost" against it fails verification with a message about hostname
    #: mismatch that reads like a network fault.
    host: str = ""
    port: int = 8883
    ca_file: str | None = None
    cert_file: str | None = None
    key_file: str | None = None
    username: str | None = None
    password: str | None = None
    keepalive: int = 60
    client_id: str | None = None
    extra: dict = field(default_factory=dict)

    def tls(self) -> ssl.SSLContext:
        """A TLS context that insists on a verified server and presents ours."""
        if not self.ca_file:
            raise MqttUnavailable(
                "no ca_file configured: refusing to connect without a verified "
                "server certificate"
            )
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ca_file = _credential(self.ca_file)
        try:
            context.load_verify_locations(ca_file)
        except OSError as exc:
            raise MqttUnavailable(_unreadable(ca_file, exc)) from exc
        context.verify_mode = ssl.CERT_REQUIRED
        context.check_hostname = True
        if self.cert_file:
            cert_file = _credential(self.cert_file)
            key_file = _credential(self.key_file)
            try:
                context.load_cert_chain(cert_file, key_file)
            except OSError as exc:
                raise MqttUnavailable(_unreadable(key_file or cert_file, exc)) from exc
        return context


def _credential(path: str | None) -> str | None:
    """The copy systemd handed the service, when there is one.

    ``LoadCredential=`` lets a unit run as an unprivileged user -- here a
    DynamicUser -- while the key on disk stays 0600 root:root: systemd reads it
    and passes a copy the service alone can open.  The configured path is used
    unchanged outside systemd, so running a daemon by hand still works.
    """
    if not path:
        return path
    directory = os.environ.get("CREDENTIALS_DIRECTORY")
    if not directory:
        return path
    candidate = os.path.join(directory, os.path.basename(path))
    return candidate if os.path.exists(candidate) else path


def _unreadable(path: str | None, exc: OSError) -> str:
    """Name the file, because errno 13 alone sends people looking for a broker."""
    return (
        f"cannot use {path}: {exc} (running as uid {os.getuid()}).  "
        f"Permissions, not the network: check the owner and mode of that file, "
        f"and whether the unit passes it in with LoadCredential="
    )


def _paho():
    try:
        import paho.mqtt.client as mqtt
    except ImportError as exc:  # pragma: no cover - exercised by packaging tests
        raise MqttUnavailable(
            "paho-mqtt is required; install python3-paho-mqtt"
        ) from exc
    return mqtt


class _Connection:
    """The parts both ends share: connect, TLS, subscribe, publish, loop."""

    def __init__(self, settings: BrokerSettings, client_id: str | None = None):
        self.settings = settings
        self._handlers: list[tuple[str, Callable[[str, bytes], None]]] = []
        self._client = None
        self._client_id = client_id or settings.client_id
        self._closing = False

    def _build(self):
        mqtt = _paho()
        client = mqtt.Client(
            client_id=self._client_id or "",
            protocol=mqtt.MQTTv5,
        )
        if self._client_id is None:
            client_id = f"screentime-{id(self):x}"
            client._client_id = client_id.encode()
        client.tls_set_context(self.settings.tls())
        if self.settings.username:
            client.username_pw_set(self.settings.username, self.settings.password)
        client.on_connect = self._on_connect
        client.on_message = self._on_message
        client.on_disconnect = self._on_disconnect
        return client

    def _on_disconnect(self, client, userdata, reason_code, *args):
        if not self._closing:
            log.warning("broker connection lost: %s", reason_code)
        else:
            log.debug("broker disconnected normally")

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if getattr(reason_code, "is_failure", False):
            log.error("broker refused the connection: %s", reason_code)
            return
        for topic, _ in self._handlers:
            client.subscribe(topic)
        log.info("connected to %s:%s", self.settings.host, self.settings.port)

    def _on_message(self, client, userdata, message):
        # Never execute retained administrative requests on subscription.
        if getattr(message, "retain", False) and (message.topic.startswith("screentime/web/v1/request/") or message.topic.endswith(("/down", "/up"))):
            return
        for topic, handler in self._handlers:
            if _matches(topic, message.topic):
                try:
                    handler(message.topic, message.payload)
                except Exception:
                    # This runs on paho's network thread.  An exception here
                    # does not fail one message: it ends the thread, and the
                    # socket stays open and unread -- a client sees CLOSE-WAIT,
                    # the service still says "active (running)", and nothing
                    # is ever answered again.  One bad message from one device
                    # must not silence the whole server.
                    log.exception(
                        "handler failed on %s; carrying on", message.topic
                    )

    def subscribe(self, topic: str, handler: Callable[[str, bytes], None]) -> None:
        self._handlers.append((topic, handler))
        if self._client is not None:
            self._client.subscribe(topic)

    def connect(self) -> None:
        if not self.settings.host:
            raise MqttUnavailable(
                "no broker host configured: set [broker] host to the DNS name in "
                "the broker certificate, not localhost"
            )
        if self._client is None:
            self._client = self._build()
        try:
            self._client.connect(
                self.settings.host, self.settings.port, self.settings.keepalive
            )
        except ssl.SSLCertVerificationError as exc:
            raise MqttUnavailable(
                f"TLS verification failed for {self.settings.host}:{self.settings.port} "
                f"({exc}).  If the name does not match, [broker] host is wrong: use "
                f"the DNS name in the broker certificate, not localhost"
            ) from exc

    def publish(self, topic: str, payload: str, *, retain: bool = False) -> None:
        if self._client is None:
            raise MqttUnavailable("not connected")
        self._client.publish(topic, payload, qos=1, retain=retain)

    def loop_start(self) -> None:
        if self._client is None:
            self.connect()
        self._client.loop_start()

    def loop_forever(self) -> None:
        if self._client is None:
            self.connect()
        self._client.loop_forever()

    def stop(self) -> None:
        if self._client is not None:
            self._closing = True
            self._client.disconnect()
            self._client.loop_stop()


def _matches(pattern: str, topic: str) -> bool:
    """MQTT wildcard match for the two wildcards this project uses."""
    p, t = pattern.split("/"), topic.split("/")
    for i, part in enumerate(p):
        if part == "#":
            return True
        if i >= len(t):
            return False
        if part != "+" and part != t[i]:
            return False
    return len(p) == len(t)


class MqttBroker(_Connection):
    """The server's side.  Raises into the message loop only on connect."""

    def start(self) -> None:
        self.connect()
        self.loop_start()


class MqttLink(_Connection):
    """One asynchronous client connection, kept across local sessions."""
    def __init__(self, settings, client_id=None):
        super().__init__(settings, client_id)
        self._ready = False
        self._on_ready = None

    def _on_disconnect(self, client, userdata, reason_code, *args):
        self._ready = False
        super()._on_disconnect(client, userdata, reason_code, *args)

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        self._ready = False
        if getattr(reason_code, "is_failure", False):
            log.error("broker refused the connection: %s", reason_code)
            return
        for topic, _ in self._handlers:
            result, _ = client.subscribe(topic, qos=1)
            if result != 0:
                log.warning("cannot subscribe to %s: %s", topic, result)
        log.info("connected to %s:%s", self.settings.host, self.settings.port)

    def _on_subscribe(self, client, userdata, mid, granted_qos, *args):
        self._ready = bool(granted_qos) and all(not getattr(code, "is_failure", False)
                          and (not isinstance(code, int) or code < 128)
                          for code in granted_qos)
        if not self._ready:
            log.warning("broker rejected the device subscription")
        elif self._on_ready is not None and not self._closing:
            # Runs on Paho's network thread. The owner schedules the actual
            # retries on the meter's thread, and only after SUBACK.
            self._on_ready()

    def start_persistent(self, *, on_ready=None):
        if not self.settings.host:
            raise MqttUnavailable("no broker host configured")
        self._on_ready = on_ready
        self._client = self._build()
        self._client.on_subscribe = self._on_subscribe
        self._client.reconnect_delay_set(min_delay=1, max_delay=30)
        self._client.connect_async(self.settings.host, self.settings.port,
                                   self.settings.keepalive)
        self._client.loop_start()

    def send(self, topic: str, payload: str) -> None:
        if self._client is None or not self._ready or not self._client.is_connected():
            raise OSError("broker subscription not ready")
        # Only the running client knows which release is actually loaded.
        if topic.endswith("/up"):
            data = json.loads(payload)
            data["client_version"] = __version__
            payload = json.dumps(data, separators=(",", ":"), sort_keys=True)
        result = self._client.publish(topic, payload, qos=1, retain=False)
        if result.rc != 0:
            raise OSError(f"MQTT publish failed: {result.rc}")
