"""Decide which logind sessions may be charged screen time.

The probe records every session logind knows about.  Most of them are not a
child sitting in front of the screen: an SSH login, the GDM greeter, a session
that is shutting down.  Charging any of those would make the balance depend on
who happens to be logged in remotely.

Every rule below comes from something observed in the probe runs; the
observations are recorded in docs/probe-findings.md.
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

from dataclasses import dataclass

from .logind import Session

# Session states in which nobody can be looking at the screen.  ``closing``
# was observed lingering for minutes after a logout; ``online`` is the greeter
# sitting behind an active session.
INERT_STATES = frozenset({"closing", "online"})

# Services that never mean someone at the machine, whatever else is reported.
NON_LOCAL_SERVICES = frozenset({"sshd", "systemd-logind", "cron"})

GRAPHICAL_TYPES = frozenset({"x11", "wayland", "mir"})


@dataclass(frozen=True)
class Verdict:
    """Why a session does or does not count, for the log and for the tests."""

    counts: bool
    reason: str

    def __bool__(self) -> bool:
        return self.counts


def classify(session: Session) -> Verdict:
    """Decide whether ``session`` may be charged screen time.

    The order of the checks is the order of certainty: ownership first, then
    the things that can never count, then the screen itself.
    """
    if session.uid is None:
        # Without an owner the session cannot be charged to anybody.  This was
        # every session in the first probe run, which is how it was found.
        return Verdict(False, "no uid")
    if session.is_greeter:
        return Verdict(False, "greeter")
    if session.remote:
        return Verdict(False, "remote session")
    if session.service in NON_LOCAL_SERVICES:
        return Verdict(False, f"service {session.service}")
    if not session.seat:
        return Verdict(False, "no seat")
    if session.type not in GRAPHICAL_TYPES:
        return Verdict(False, f"not graphical ({session.type or 'unknown'})")
    if session.state in INERT_STATES:
        return Verdict(False, f"state {session.state}")
    if session.state != "active":
        return Verdict(False, f"state {session.state or 'unknown'}")
    if session.active is not True:
        return Verdict(False, "not active")
    if session.locked_hint is not False:
        # ``None`` means logind did not say.  Not knowing that the screen is
        # unlocked is not the same as the screen being unlocked, and idle
        # hints proved to be no substitute, so an unknown lock state does not
        # count as usage.
        return Verdict(False, "lock state unknown" if session.locked_hint is None else "locked")
    return Verdict(True, "active, unlocked, graphical")


def chargeable(sessions: dict[str, Session], uid: int | None = None) -> dict[str, Session]:
    """The subset of ``sessions`` that may be charged, optionally for one uid."""
    return {
        sid: session
        for sid, session in sessions.items()
        if classify(session).counts and (uid is None or session.uid == uid)
    }


def users_in_use(sessions: dict[str, Session]) -> dict[int, list[str]]:
    """Map uid to the session IDs that are currently being used.

    Several children can share one machine, so this is a mapping and not a
    single answer.
    """
    result: dict[int, list[str]] = {}
    for sid, session in chargeable(sessions).items():
        result.setdefault(session.uid, []).append(sid)
    return {uid: sorted(ids) for uid, ids in sorted(result.items())}
