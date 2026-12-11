"""``screentime.config`` – the two small files both daemons read.

Configuration is not policy.  Nothing here may decide how much time a child
has or how long a grant is: those are server facts in the ledger (ADR 0005).
What is here is wiring — where the broker is, which key to present, which
database to open — and it may live on the machine it belongs to.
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

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

CLIENT_CONFIG = Path("/etc/screentime/client.toml")
SERVER_CONFIG = Path("/etc/screentime/server.toml")
STATE_DIR = Path("/var/lib/screentime")


class ConfigError(ValueError):
    """A configuration file that cannot be used, with a reason a human understands."""


@dataclass
class NotificationsConfig:
    """How much of a countdown the child gets to see.

    Warnings fire once, at fixed minutes before the deadline.  Status reports
    repeat on a wider rhythm while a lease runs.  Neither changes what the
    deadline does; they only say it in advance.
    """

    warn_minutes: list[float] = field(default_factory=lambda: [15.0, 5.0, 1.0])
    status_minutes: float = 15.0
    #: How far ahead of the end the status reports begin.  Without a limit a
    #: child on four hours of balance would sit through fifteen popups in a
    #: row; the warnings are what matters, and the reports lead up to them.
    status_from_minutes: float = 120.0
    title: str = "Screen time"

    def validate(self) -> "NotificationsConfig":
        bad = [m for m in self.warn_minutes if m <= 0]
        if bad:
            raise ConfigError(f"warn_minutes must be positive, got {bad}")
        if self.status_from_minutes < 0:
            raise ConfigError("status_from_minutes must be 0 (from the start) or positive")
        if self.status_from_minutes and self.status_minutes > self.status_from_minutes:
            raise ConfigError(
                "status_minutes is larger than status_from_minutes: no report would ever fit"
            )
        if self.status_minutes < 0:
            raise ConfigError("status_minutes must be 0 (off) or positive")
        return self

    @property
    def status_from_seconds(self) -> float:
        """The window as seconds; 0 means "no limit"."""
        return self.status_from_minutes * 60.0


@dataclass
class ClientConfig:
    child: str = ""
    device: str = ""
    user: str = ""
    enforce: bool = False
    notifications: NotificationsConfig = field(default_factory=NotificationsConfig)
    broker: dict = field(default_factory=dict)

    def validate(self) -> "ClientConfig":
        missing = [name for name in ("child", "device") if not getattr(self, name)]
        if missing:
            raise ConfigError(f"missing in client config: {', '.join(missing)}")
        self.notifications.validate()
        if self.enforce and not self.user:
            raise ConfigError(
                "enforce = true needs user = : without knowing which login to "
                "watch, the client would meter nothing and lock nothing"
            )
        return self


@dataclass
class ServerConfig:
    database: str = str(STATE_DIR / "ledger.db")
    chunk_seconds: int = 900
    web_commands: bool = False
    metrics_interval: int = 60
    broker: dict = field(default_factory=dict)

    def validate(self) -> "ServerConfig":
        if type(self.web_commands) is not bool:
            raise ConfigError("web_commands must be boolean")
        if type(self.metrics_interval) is not int or (self.metrics_interval != 0 and not 5 <= self.metrics_interval <= 3600):
            raise ConfigError("metrics_interval must be 0 (off) or 5..3600 seconds")
        if self.chunk_seconds <= 0 or self.chunk_seconds % 300:
            raise ConfigError("chunk_seconds must be a positive multiple of 300")
        return self


def _read(path: Path) -> dict:
    try:
        with open(path, "rb") as handle:
            return tomllib.load(handle)
    except FileNotFoundError as exc:
        raise ConfigError(f"no configuration at {path}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path} is not valid TOML: {exc}") from exc


def _split(path: Path, section: str) -> tuple[dict, dict]:
    """Return ``(settings, broker)`` from a file with a ``[broker]`` section.

    The broker section is a sibling of the named section, not a child of it:
    TOML has no nesting beyond the table it is written in, and pretending
    otherwise would make every file surprising.
    """
    root = _read(path)
    broker = root.get("broker", {})
    if not isinstance(broker, dict):
        raise ConfigError(f"{path}: [broker] must be a table")
    # A missing host used to default to "localhost", which then failed TLS
    # verification against a certificate issued for a DNS name -- reported as
    # "broker not reachable", for as long as the service ran.
    host = broker.get("host")
    if not isinstance(host, str) or not host.strip():
        raise ConfigError(
            f"{path}: [broker] host is missing.  Set it to the DNS name in the "
            f"broker certificate -- the name clients dial, not \"localhost\""
        )
    body = root.get(section, root)
    if not isinstance(body, dict):
        raise ConfigError(f"{path}: [{section}] must be a table")
    body = {k: v for k, v in body.items() if k != "broker"}
    return body, broker


def load_client(path: Path = CLIENT_CONFIG) -> ClientConfig:
    data, broker = _split(path, "client")
    # Notification keys are pulled out and grouped: one table in the file,
    # one object in the code.  Unknown keys stay rejected, so a typo in
    # warn_minutes is an error and not a silent default.
    notice_keys = set(NotificationsConfig.__dataclass_fields__)
    unknown = set(data) - set(ClientConfig.__dataclass_fields__) - notice_keys
    if unknown:
        raise ConfigError(f"{path}: unknown keys in [client]: {', '.join(sorted(unknown))}")
    notice = NotificationsConfig(**{k: v for k, v in data.items() if k in notice_keys})
    config = ClientConfig(
        broker=broker,
        notifications=notice,
        **{k: v for k, v in data.items() if k in ClientConfig.__dataclass_fields__},
    )
    return config.validate()


def load_server(path: Path = SERVER_CONFIG) -> ServerConfig:
    data, broker = _split(path, "screentime")
    config = ServerConfig(broker=broker, **{k: v for k, v in data.items() if k in ServerConfig.__dataclass_fields__})
    return config.validate()
