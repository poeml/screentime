"""Read logind session state via ``loginctl``.

The probe deliberately shells out to ``loginctl`` instead of binding to the
D-Bus API.  That is enough for observation, needs no extra dependency, and
keeps the prototype's failure modes obvious.  The productive client is meant
to use direct D-Bus subscriptions plus periodic reconciliation (DESIGN §3).

Everything returned here is *evidence, not proof*.  In particular
``locked_hint`` can be set by any process inside the session and must never be
treated as confirmation that the screen is actually locked.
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
import shutil
import signal
import subprocess
from dataclasses import dataclass, asdict, field

LOGINCTL = "loginctl"
TIMEOUT = 5.0

# Properties we care about; the rest is noise for our purpose.
PROPERTIES = (
    "Id",
    "User",
    "Name",
    "Seat",
    "TTY",
    "Display",
    "Remote",
    "RemoteHost",
    "Service",
    "Type",
    "Class",
    "Active",
    "State",
    "IdleHint",
    "IdleSinceHintMonotonic",
    "LockedHint",
    "Leader",
)


class LogindError(RuntimeError):
    """Raised when logind cannot be queried at all."""


@dataclass(frozen=True)
class Session:
    """A snapshot of one logind session."""

    id: str
    uid: int | None = None
    user: str = ""
    seat: str = ""
    tty: str = ""
    display: str = ""
    remote: bool | None = None
    remote_host: str = ""
    service: str = ""
    type: str = ""
    klass: str = ""
    active: bool | None = None
    state: str = ""
    idle_hint: bool | None = None
    idle_since_monotonic: int | None = None
    locked_hint: bool | None = None
    leader: int | None = None

    @property
    def is_greeter(self) -> bool:
        """Best-effort guess: a seat's greeter session, not a child's session."""
        return self.klass == "greeter" or self.user in ("gdm", "sddm", "lightdm")

    @property
    def is_graphical(self) -> bool:
        return self.type in ("x11", "wayland", "mir") or self.klass == "user"

    @property
    def key(self) -> str:
        return self.id

    def as_dict(self) -> dict:
        data = asdict(self)
        data["is_greeter"] = self.is_greeter
        data["is_graphical"] = self.is_graphical
        return data


def available() -> bool:
    """True if ``loginctl`` is on PATH."""
    return shutil.which(LOGINCTL) is not None


def _run(args: list[str]) -> str:
    try:
        proc = subprocess.run(
            [LOGINCTL, *args],
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise LogindError(f"cannot run {' '.join([LOGINCTL, *args])}: {exc}") from exc
    if proc.returncode < 0:
        # Killed by a signal.  loginctl writes nothing in that case, so the
        # message used to end in a bare colon and a number: "failed (-15):".
        # Signal 15 is what systemd sends the whole cgroup on a stop, which
        # means an artefact of shutting down, not a fault of logind.
        name = _signal_name(-proc.returncode)
        raise LogindError(
            f"loginctl {args[0]} was killed by {name}"
            + (f": {proc.stderr.strip()}" if proc.stderr.strip() else "")
        )
    if proc.returncode != 0:
        raise LogindError(
            f"loginctl {args[0]} failed ({proc.returncode})"
            + (f": {proc.stderr.strip()}" if proc.stderr.strip() else "")
        )
    return proc.stdout


def _signal_name(number: int) -> str:
    try:
        return signal.Signals(number).name
    except ValueError:
        return f"signal {number}"


def _bool(value: str) -> bool | None:
    value = value.strip()
    if value in ("yes", "true", "True"):
        return True
    if value in ("no", "false", "False"):
        return False
    return None


def _int(value: str) -> int | None:
    value = value.strip()
    if not value or value == "n/a":
        return None
    try:
        return int(value)
    except ValueError:
        return None


def parse_show_session(text: str) -> dict[str, str]:
    """Parse the ``Key=Value`` output of ``loginctl show-session``."""
    props: dict[str, str] = {}
    for line in text.splitlines():
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        props[key.strip()] = value.strip()
    return props


def session_from_properties(props: dict[str, str]) -> Session:
    return Session(
        id=str(props.get("Id", "")),
        # logind exposes the numeric owner as "User"; "Name" is the user name.
        # There is no "UID" property on a session, and asking for one yields
        # nothing at all, which is how every session in the first probe run
        # ended up with uid=None while its user name was correct.
        uid=_int(props.get("User", "")),
        user=props.get("Name", ""),
        seat=props.get("Seat", ""),
        tty=props.get("TTY", ""),
        display=props.get("Display", ""),
        remote=_bool(props.get("Remote", "")),
        remote_host=props.get("RemoteHost", ""),
        service=props.get("Service", ""),
        type=props.get("Type", ""),
        klass=props.get("Class", ""),
        active=_bool(props.get("Active", "")),
        state=props.get("State", ""),
        idle_hint=_bool(props.get("IdleHint", "")),
        idle_since_monotonic=_int(props.get("IdleSinceHintMonotonic", "")),
        locked_hint=_bool(props.get("LockedHint", "")),
        leader=_int(props.get("Leader", "")),
    )


def list_session_ids() -> list[str]:
    """Return every session ID logind knows about."""
    out = _run(["list-sessions", "--no-legend", "--no-pager"])
    ids = []
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        ids.append(line.split()[0])
    return ids


def get_session(session_id: str) -> Session:
    args = ["show-session", session_id, "--no-pager"]
    args += [f"--property={name}" for name in PROPERTIES]
    return session_from_properties(parse_show_session(_run(args)))


def sessions() -> dict[str, Session]:
    """Snapshot every session, keyed by session ID.

    Sessions that vanish between the list and the show call (which happens
    constantly on a busy machine) are skipped rather than treated as errors.
    """
    result: dict[str, Session] = {}
    for session_id in list_session_ids():
        try:
            result[session_id] = get_session(session_id)
        except LogindError:
            continue
    return result


def as_json(snapshot: dict[str, Session]) -> str:
    return json.dumps(
        [session.as_dict() for session in snapshot.values()],
        sort_keys=True,
    )
