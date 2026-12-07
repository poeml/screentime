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


def desktop_notifier(user: str):
    """Return a ``notify(summary, body)`` callable, or a log-only stand-in.

    The client runs as root, so the call must land in *the user's* session:
    notify-send is run as that user, with the DBus address of the session bus
    that logind set up under /run/user/<uid>.
    """

    def notify(summary: str, body: str) -> None:
        log.info("notification for %s: %s -- %s", user, summary, body)

    if not user:
        return notify
    binary = shutil.which("notify-send")
    if binary is None:
        log.info("notify-send not installed; warnings only go to the log")
        return notify
    try:
        uid = pwd.getpwnam(user).pw_uid
    except KeyError:
        log.info("no such user %r; warnings only go to the log", user)
        return notify
    bus = f"unix:path=/run/user/{uid}/bus"
    if not os.path.exists(os.path.join("/run/user", str(uid), "bus")):
        log.info("no session bus for %s yet; warnings only go to the log", user)
        return notify

    def send(summary: str, body: str) -> None:
        log.info("notification for %s: %s -- %s", user, summary, body)
        try:
            subprocess.run(
                [binary, "--expire-time", str(EXPIRES_SECONDS * 1000), summary, body],
                user=uid,
                env={"DBUS_SESSION_BUS_ADDRESS": bus},
                timeout=10,
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            log.warning("notification failed: %s", exc)

    return send
