"""``screentime.enforce`` – ending a session, and nothing else.

The client decides *when*; this module knows *how*.  Keeping them apart means
the decision can be tested without a running GNOME session, and the mechanism
can be replaced (``loginctl`` now, a PAM hook later) without touching the
state machine.

The mechanism here is the gentle one: ask logind to lock the session's screen.
If logind cannot, terminate the session — a locked account with a lock screen
that never appears would be worse than a logout.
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

import logging
import subprocess

from . import logind
from .session import classify

log = logging.getLogger("screentime.enforce")


def active_session(user: str) -> logind.Session | None:
    """The session that may be charged to ``user`` right now, if any."""
    try:
        snapshot = logind.sessions()
    except logind.LogindError as exc:
        log.warning("cannot read logind: %s", exc)
        return None
    for session in snapshot.values():
        if session.user != user or not session.active:
            continue
        if not classify(session):
            continue
        return session
    return None


def _loginctl(*args: str) -> bool:
    try:
        result = subprocess.run(
            ("loginctl", *args), capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.warning("loginctl %s failed: %s", " ".join(args), exc)
        return False
    if result.returncode != 0:
        log.warning("loginctl %s: %s", " ".join(args), result.stderr.strip())
    return result.returncode == 0


def lock_session(session_id: str) -> bool:
    """Lock the screen of ``session_id``; terminate it if that is refused."""
    if _loginctl("lock-session", session_id):
        log.info("locked session %s", session_id)
        return True
    log.warning("could not lock session %s, terminating it", session_id)
    if _loginctl("terminate-session", session_id):
        log.info("terminated session %s", session_id)
        return True
    return False
