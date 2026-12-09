# SPDX-License-Identifier: GPL-3.0-or-later
"""One runtime, one persistent MQTT link, one session monitor.

All lease state transitions run on the asyncio owner thread. MQTT callbacks
only enqueue work; neither desktop notifications nor D-Bus calls block the
lease clock. The old loginctl probe remains available for diagnostics.
"""
from __future__ import annotations

import asyncio
import logging
import signal
from collections import deque
from . import notify, wire
from .client import Client
from .mqtt import MqttLink
from .session_bus import SessionMonitor

log = logging.getLogger("screentime")
RETRY_SECONDS = 30
RELOCK_SECONDS = 5


class Meter:
    """Transport-independent session lifecycle; unknown is not logged out."""
    def __init__(self, config, clock, link, dry_run, lock, notification, urgent_notification=None):
        self.config = config
        self.clock = clock
        self.link = link
        self.dry_run = dry_run
        self.lock = lock
        self.notification = notification
        self.urgent_notification = urgent_notification or notification
        self.client = None
        self.session = None
        self.known = False
        self.denied = None
        self.retry_at = 0.0
        self.relock_at = 0.0
        self.seen_credit = deque(maxlen=256)

    def close(self):
        if self.client is not None:
            self.client.goodbye()
            self.client = None

    def observe(self, known, session):
        self.known = known
        if not known:
            return
        sid = session.id if session is not None else None
        if sid != self.session:
            self.close()
            self.session = sid
            self.denied = None
            self.retry_at = 0.0

    def _deny(self, sid, reason):
        self.denied = sid
        self.relock_at = self.clock.boottime() + RELOCK_SECONDS
        self.lock(sid, reason)

    def step(self):
        now = self.clock.boottime()
        if self.client is not None and self.client.locked:
            self.close()
            self.retry_at = now + RETRY_SECONDS
        if self.session is None:
            return
        if self.denied == self.session and not self.dry_run and now >= self.relock_at:
            # Until logind reports the session no longer chargeable, do not
            # grant an extra grace window for every failed lock.
            self._deny(self.session, "session still active after denial")
        if self.client is None:
            if not self.known or now < self.retry_at:
                return
            sid = self.session
            n = self.config.notifications
            self.client = Client(
                self.config.child, self.config.device, sid, self.link, self.clock,
                lock=lambda reason: self._deny(sid, reason), notify=self.notification,
                warn_seconds=[m * 60 for m in n.warn_minutes],
                status_seconds=n.status_minutes * 60,
                status_from_seconds=n.status_from_seconds, notice_title=n.title,
                notify_urgent=self.urgent_notification,
            )
            log.info("watching session %s of %s", sid, self.config.user)
        self.client.tick()
        if self.client.locked:
            self.close()
            self.retry_at = now + RETRY_SECONDS

    def receive(self, topic, payload):
        if topic != wire.topic_down(self.config.child, self.config.device):
            return
        try:
            message = wire.decode(payload, allowed=wire.SERVER_TYPES)
        except wire.WireError:
            return
        if message["type"] == wire.CREDIT_CHANGED:
            self.credit_changed(message)
            return
        if self.client is None or message["type"] != wire.LEASE:
            return
        # A persistent subscription can see late answers from old sessions.
        # Only the current request or an explicit revocation of this lease
        # may change the state machine.
        reply_id = message["id"]
        revoke_id = f"revoked/{self.client.lease_id}" if self.client.lease_id else None
        if reply_id != self.client._pending_id and reply_id != revoke_id:
            return
        self.client.on_message(topic, payload)
        if self.client.running and not self.client.locked:
            self.denied = None


    @staticmethod
    def _duration(seconds):
        minutes, seconds = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)
        parts = []
        if hours:
            parts.append(f"{hours} h")
        if minutes:
            parts.append(f"{minutes} min")
        if seconds or not parts:
            parts.append(f"{seconds} s")
        return " ".join(parts)

    def credit_changed(self, message):
        op = message["id"]
        if op in self.seen_credit:
            return
        added = wire.whole_seconds(message.get("credited_s"), "credited_s")
        left = wire.whole_seconds(message.get("left_s"), "left_s")
        blocked = message.get("blocked")
        resumed = message.get("resumed")
        if type(blocked) is not bool or type(resumed) is not bool:
            return
        if added <= 0 and not resumed:
            return
        self.seen_credit.append(op)
        if added:
            body = f"You received {self._duration(added)} of screen time. "
        else:
            body = "Screen time has been enabled again. "
        body += f"Account balance: {self._duration(left)}."
        if blocked:
            body += " Usage is still suspended."
        self.notification("Zeitfarm", body)
        if blocked or not left:
            return
        log.info("account credit changed; requesting fresh authorisation")
        if self.client is not None and self.client.locked:
            self.close()
        if self.client is None:
            self.retry_at = 0.0
        else:
            self.client.refresh_credit()


async def run_client(config, clock, broker, dry_run):
    loop = asyncio.get_running_loop()
    wake = asyncio.Event()
    stopping = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stopping.set)
    monitor = SessionMonitor(config.user, wake.set)
    link = MqttLink(broker)
    jobs = set()
    lock_jobs = {}
    notifier = notify.desktop_notifier(config.user)
    urgent_notifier = notify.desktop_notifier(config.user, critical=True)

    def task(coro):
        job = asyncio.create_task(coro)
        jobs.add(job)
        def done(finished):
            jobs.discard(finished)
            if not finished.cancelled():
                exc = finished.exception()
                if exc is not None:
                    log.error("background client action failed: %s", exc)
        job.add_done_callback(done)
        return job

    def lock(sid, reason):
        if dry_run:
            log.warning("would end session %s: %s (dry run)", sid, reason)
            return
        previous = lock_jobs.get(sid)
        if previous is not None and not previous.done():
            return
        # Use logind asynchronously; never start concurrent lock requests
        # for the same session.
        job = task(monitor.lock_session(sid))
        lock_jobs[sid] = job
        def forget(finished):
            if lock_jobs.get(sid) is finished:
                lock_jobs.pop(sid, None)
        job.add_done_callback(forget)

    def notification(title, body):
        task(asyncio.to_thread(notifier, title, body))

    def urgent_notification(title, body):
        task(asyncio.to_thread(urgent_notifier, title + " — time almost up",
                               body + " Save your work now."))

    meter = Meter(config, clock, link, dry_run, lock, notification, urgent_notification)

    def received(topic, payload):
        try:
            meter.receive(topic, payload)
        except (ValueError, KeyError) as exc:
            log.warning("invalid lease response: %s", exc)
        wake.set()

    def from_network(topic, payload):
        loop.call_soon_threadsafe(received, topic, payload)

    link.subscribe(wire.topic_down(config.child, config.device), from_network)
    link.start_persistent()
    watcher = asyncio.create_task(monitor.run())
    stopper = asyncio.create_task(stopping.wait())
    try:
        while not stopping.is_set():
            wake.clear()
            meter.observe(monitor.known, monitor.session)
            meter.step()
            # Idle: no one-second polling. A signal or MQTT answer wakes us.
            # Active/denied: keep the local CLOCK_BOOTTIME deadline precise.
            wait = 1 if meter.session is not None else 10
            waiter = asyncio.create_task(wake.wait())
            try:
                await asyncio.wait((waiter, stopper, watcher), timeout=wait,
                                   return_when=asyncio.FIRST_COMPLETED)
                if watcher.done():
                    watcher.result()
                    raise RuntimeError("session monitor stopped")
            finally:
                waiter.cancel()
                await asyncio.gather(waiter, return_exceptions=True)
    finally:
        meter.close()
        watcher.cancel()
        stopper.cancel()
        await asyncio.gather(watcher, stopper, return_exceptions=True)
        await asyncio.to_thread(link.stop)
        if jobs:
            await asyncio.gather(*list(jobs), return_exceptions=True)
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.remove_signal_handler(sig)
    return 0
