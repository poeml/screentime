# SPDX-License-Identifier: GPL-3.0-or-later
"""Persistent logind bus. Signals invalidate the snapshot; reconciliation
covers missed signals. An unreadable snapshot is not an empty snapshot."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from .logind import Session, LogindError
from .session import classify, GRAPHICAL_TYPES, NON_LOCAL_SERVICES

log = logging.getLogger("screentime.logind")
LOGIN = "org.freedesktop.login1"
ROOT = "/org/freedesktop/login1"
MANAGER = LOGIN + ".Manager"
SESSION = LOGIN + ".Session"
PROPS = "org.freedesktop.DBus.Properties"
RECONCILE_SECONDS = 10
RETRY_SECONDS = 3
CALL_TIMEOUT = 3


def from_properties(values):
    """Convert native D-Bus variants rather than loginctl's text output."""
    p = {key: value.value for key, value in values.items()}
    return Session(
        id=p["Id"], uid=int(p["User"][0]), user=p["Name"],
        seat=p.get("Seat", ("", "/"))[0], tty=p.get("TTY", ""),
        display=p.get("Display", ""), remote=p.get("Remote"),
        remote_host=p.get("RemoteHost", ""), service=p.get("Service", ""),
        type=p.get("Type", ""), klass=p.get("Class", ""),
        active=p.get("Active"), state=p.get("State", ""),
        idle_hint=p.get("IdleHint"),
        idle_since_monotonic=p.get("IdleSinceHintMonotonic"),
        locked_hint=p.get("LockedHint"), leader=p.get("Leader"),
    )


class SessionMonitor:
    def __init__(self, user, changed):
        self.user = user
        self.changed = changed
        self.known = False
        self.session = None
        self.desktop_session = None
        self.dirty = asyncio.Event()
        self.bus = None
        self.failures = 0

    async def call(self, destination, path, interface, member, signature="", body=None):
        from dbus_next import Message, MessageType
        reply = await asyncio.wait_for(self.bus.call(Message(
            destination=destination, path=path, interface=interface,
            member=member, signature=signature, body=body or [],
        )), CALL_TIMEOUT)
        if reply.message_type != MessageType.METHOD_RETURN:
            raise LogindError(f"{member}: {reply.error_name}: {reply.body}")
        return reply.body

    def signal(self, message):
        from dbus_next import MessageType
        if message.message_type == MessageType.SIGNAL:
            if (message.interface == "org.freedesktop.DBus" and
                    message.member == "NameOwnerChanged" and message.body[0] == LOGIN):
                self.dirty.set()
            elif (message.path or "").startswith(ROOT):
                if message.member in ("SessionNew", "SessionRemoved", "PrepareForSleep",
                                      "Lock", "Unlock"):
                    self.dirty.set()
                elif message.member == "PropertiesChanged" and len(message.body) == 3:
                    interface, changed, invalidated = message.body
                    relevant = {"Active", "State", "LockedHint", "Type", "Class",
                                "Seat", "Sessions", "ActiveSession", "PreparingForSleep"}
                    if relevant.intersection(set(changed) | set(invalidated)):
                        self.dirty.set()
        return False

    async def connect(self):
        from dbus_next import BusType
        from dbus_next.aio import MessageBus
        self.bus = MessageBus(bus_type=BusType.SYSTEM)
        await asyncio.wait_for(self.bus.connect(), CALL_TIMEOUT)
        self.bus.add_message_handler(self.signal)
        rules = [
            "type='signal',sender='org.freedesktop.login1',path_namespace='/org/freedesktop/login1'",
            "type='signal',sender='org.freedesktop.DBus',interface='org.freedesktop.DBus',member='NameOwnerChanged',arg0='org.freedesktop.login1'",
        ]
        for rule in rules:
            await self.call("org.freedesktop.DBus", "/org/freedesktop/DBus",
                            "org.freedesktop.DBus", "AddMatch", "s", [rule])

    async def snapshot(self):
        rows, = await self.call(LOGIN, ROOT, MANAGER, "ListSessions")
        matches = []
        desktops = []
        for sid, uid, name, seat, path in rows:
            if name != self.user or not seat:
                continue
            props, = await self.call(LOGIN, path, PROPS, "GetAll", "s", [SESSION])
            session = from_properties(props)
            if session.id != sid or session.uid != uid or session.user != self.user:
                raise LogindError("logind session changed during snapshot")
            if (not session.is_greeter and not session.remote and session.seat
                    and session.service not in NON_LOCAL_SERVICES
                    and session.type in GRAPHICAL_TYPES and session.state in ('active', 'online')):
                desktops.append(session)
            if session.locked_hint is None and classify(replace(session, locked_hint=False)):
                raise LogindError("active graphical session has unknown lock state")
            if classify(session):
                matches.append(session)
        # Locale discovery needs a logged-in desktop, not a chargeable session.
        self.desktop_session = min(desktops, key=lambda session: session.id, default=None)
        return sorted(matches, key=lambda session: session.id)[0] if matches else None

    async def lock_session(self, sid):
        """Use logind directly; the legacy command is only an outage fallback."""
        if self.bus is not None and self.bus.connected:
            try:
                await self.call(LOGIN, ROOT, MANAGER, "LockSession", "s", [sid])
                log.info("requested lock of session %s", sid)
                return True
            except Exception as exc:
                log.warning("logind LockSession %s failed: %s", sid, exc)
            try:
                await self.call(LOGIN, ROOT, MANAGER, "TerminateSession", "s", [sid])
                log.info("terminated session %s", sid)
                return True
            except Exception as exc:
                log.warning("logind TerminateSession %s failed: %s", sid, exc)
        from .enforce import lock_session
        return await asyncio.to_thread(lock_session, sid)

    def close(self):
        if self.bus is not None:
            self.bus.disconnect()
            self.bus = None

    async def run(self):
        # A missing runtime dependency is a packaging error, not an outage.
        import dbus_next
        try:
            while True:
                self.dirty.clear()
                try:
                    if self.bus is None or not self.bus.connected:
                        self.close()
                        await self.connect()
                    self.session = await self.snapshot()
                    self.known = True
                    if self.failures:
                        log.info("logind session monitoring recovered")
                    self.failures = 0
                    self.changed()
                except Exception as exc:
                    self.known = False
                    self.failures += 1
                    if self.failures == 1 or self.failures % 20 == 0:
                        log.warning("logind snapshot unavailable: %s", exc)
                    self.close()
                    self.changed()
                    await asyncio.sleep(RETRY_SECONDS)
                    continue
                try:
                    await asyncio.wait_for(self.dirty.wait(), RECONCILE_SECONDS)
                except asyncio.TimeoutError:
                    pass
        finally:
            self.close()
