"""``screentime.notify`` – telling the child what is coming.

A notification is not enforcement.  It goes to the graphical session of the
user being watched, through the session's own DBus, and it works only if a
desktop with a notification daemon is running.  Failure is a log line, never
an error: a missing notifier must not take the meter down with it.
"""

# Copyright (C) 2026 Dr. Peter Poeml
#
# SPDX-License-Identifier: GPL-3.0-or-later
#
# This program is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free Software
# Foundation, either version 3 of the License, or (at your option) any later
# version.  See LICENSE for the full text.
#

from __future__ import annotations

import logging
import os
import pwd
import shutil
import subprocess

log = logging.getLogger("screentime.notify")

#: Seconds a notification stays on screen unless the desktop has other rules.
EXPIRES_SECONDS = 20


def _channel(user: str) -> tuple[str, int, str] | None:
    """Where a notification to ``user`` would go, or ``None`` and a reason.

    Resolved on every send, not once at start-up: the session bus of a fresh
    login does not exist yet when the client begins, and a client that decided
    "no bus, log only" in that moment would stay silent for the whole session.
    """
    if not user:
        log.info("no user configured; notifications only go to the log")
        return None
    binary = shutil.which("notify-send")
    if binary is None:
        log.info("notify-send not installed (apt install libnotify-bin); "
                 "notifications only go to the log")
        return None
    try:
        uid = pwd.getpwnam(user).pw_uid
    except KeyError:
        log.info("no such user %r; notifications only go to the log", user)
        return None
    bus = f"unix:path=/run/user/{uid}/bus"
    if not os.path.exists(f"/run/user/{uid}/bus"):
        log.info("no session bus for %s yet; notifications only go to the log", user)
        return None
    return binary, uid, bus


def deliver(user: str, summary: str, body: str, *, critical: bool = False, transient: bool = False) -> tuple[bool, str]:
    """Send one notification and say whether it really arrived.

    The hook used by the client swallows failure on purpose -- a desktop
    without a notification daemon must not stop the meter.  This is the same
    send, with the answer kept, for ``screentime-client --notify-test``.
    """
    channel = _channel(user)
    if channel is None:
        return False, "not delivered: nothing to send with (see the reason above)"
    binary, uid, bus = channel
    if uid < 1000:
        return False, "not delivered: refusing notification as a system account"
    env = {
        "DBUS_SESSION_BUS_ADDRESS": bus,
        "XDG_RUNTIME_DIR": f"/run/user/{uid}",
        "PATH": "/usr/local/bin:/usr/bin:/bin",
    }
    try:
        result = subprocess.run(
            ["/usr/bin/systemd-run", "--wait", "--collect", "--quiet",
             "--expand-environment=no", f"--uid={uid}",
             "--property=NoNewPrivileges=yes", "--property=RuntimeMaxSec=10s",
             "--property=PrivateTmp=yes", "--property=ProtectSystem=strict",
             "--property=WorkingDirectory=/",
             f"--setenv=DBUS_SESSION_BUS_ADDRESS={bus}",
             f"--setenv=XDG_RUNTIME_DIR=/run/user/{uid}",
             "--", binary, "--app-name=Zeitfarm",
             "--icon=" + ("dialog-warning" if critical else "appointment-soon"),
             "--urgency=" + ("critical" if critical else "normal"),
             "--expire-time", "0" if critical else str(EXPIRES_SECONDS * 1000),
             *(["--hint=boolean:transient:true"] if transient else []),
             "--", summary, body],
            env={"PATH": env["PATH"]},
            timeout=15,
            check=False,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"not delivered: could not launch notification service: {exc}"
    if result.returncode != 0:
        return False, (
            f"not delivered: notification service exited {result.returncode}: "
            f"{(result.stderr or '').strip() or 'no message'}"
        )
    return True, f"delivered as {user} over {bus}"


def desktop_notifier(user: str, *, critical: bool = False, transient: bool = False):
    """Return a ``notify(summary, body)`` callable, or a log-only stand-in.

    The system manager launches notify-send as the target user in a transient
    service. The meter never changes its own UID or needs CAP_SETUID.
    """

    def send(summary: str, body: str) -> None:
        log.info("notification for %s: %s -- %s", user, summary, body)
        options = {}
        if critical:
            options["critical"] = True
        if transient:
            options["transient"] = True
        ok, detail = deliver(user, summary, body, **options)
        # Silence here was the worst part: notify-send exits non-zero when
        # there is no notification daemon on the bus, and every warning in the
        # log still claimed one had been shown.
        (log.info if ok else log.warning)("notification %s", detail)

    return send
