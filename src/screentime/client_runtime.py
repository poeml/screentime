# SPDX-License-Identifier: GPL-3.0-or-later
"""One runtime, one persistent MQTT link, one session monitor.

All lease state transitions run on the asyncio owner thread. MQTT callbacks
only enqueue work; neither desktop notifications nor D-Bus calls block the
lease clock. The old loginctl probe remains available for diagnostics.
"""
from __future__ import annotations

import asyncio
import logging
import random
import secrets
import signal
from collections import deque
from . import wire
from gettext import NullTranslations
from .client import Client, format_duration
from .mqtt import MqttLink, MqttUnavailable
from .usage_journal import UsageJournal, STATE_DIR

log = logging.getLogger("screentime")
RETRY_SECONDS = 30
RELOCK_SECONDS = 2
ENTRY_GRACE_SECONDS = 3
ACCESS_POLL_SECONDS = 5
ACCESS_VALID_SECONDS = 8
ACCESS_IDLE_NEGATIVE_SECONDS = 30


def denial_message(reason, translations=None):
    """Human explanation, deliberately not the enforcement mechanism."""
    _ = (translations or NullTranslations()).gettext
    if reason in (wire.NO_CREDIT, "no time left"):
        return _("Your screen time is up. You can continue when you receive more time.")
    if reason == wire.TIME_UP:
        return _("Your screen time on this computer is up. Please ask a parent if you need more time.")
    if reason in ("authorisation unavailable", "no answer to the first hello in 30s", "grant expired"):
        return _("Zeitfarm cannot confirm more screen time right now. Please try again or ask a parent.")
    if reason == wire.DOWNTIME:
        return _("Your daily downtime has started. Your remaining screen time is preserved.")
    if reason in (wire.PAUSED, "parent changed screen time"):
        return _("Your screen time is paused. Your family can enable it again.")
    if reason in (wire.PENDING, "waiting for usage settlement", "replacement grant not confirmed"):
        return _("Zeitfarm is updating your time account. Please try again in a moment.")
    if reason == wire.NOT_AUTHORISED:
        return _("This computer is not currently authorised. Please ask a parent.")
    return _("No screen time is currently authorised on this computer. Please try again or ask a parent.")


class Meter:
    """Transport-independent session lifecycle; unknown is not logged out."""
    def __init__(self, config, clock, link, dry_run, lock, notification,
                 urgent_notification=None, journal=None, denial_notification=None,
                 translations=None, *, on_resume=None, preflight=False):
        self.preflight = preflight and not dry_run
        self.recheck_until = self.next_recheck = 0.0
        self.translations = translations or NullTranslations()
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
        self.returning = None
        self.handoff_until = None
        self.completed_returns = deque(maxlen=256)
        self.entry_notice_pending = False
        self.journal = journal
        self.last_clock = (clock.boottime(), clock.monotonic())
        self.on_resume = on_resume
        self.usage_retry_at = 0.0
        self.admission_retry_at = 0.0
        self.usage_wait_since = None
        self.return_client = None
        self.denial_notification = denial_notification or (lambda *args: None)
        self.denial_reason = None
        self.admission_started = None
        self.access_until = 0.0
        self.access_next_at = 0.0
        self.access_id = None
        self.access_sent_at = 0.0
        self.last_denial_notice = None
        self.final_notice_lease = None

    def close(self):
        if self.client is not None:
            client, self.client = self.client, None
            self.admission_retry_at = 0.0
            if self.journal is not None and client.metered:
                self.journal.finalize(client)
                self.usage_retry_at = 0.0
            else:
                client.goodbye()

    def _check_suspend(self):
        boot, mono = self.clock.boottime(), self.clock.monotonic()
        old_boot, old_mono = self.last_clock
        self.last_clock = (boot, mono)
        sleep = (boot - old_boot) - (mono - old_mono)
        if self.journal is not None and sleep >= 1.0:
            log.info("resume detected: %.1fs asleep; requesting a fresh grant", sleep)
            self.close()
            self.entry_notice_pending = self.session is not None
            self.retry_at = 0.0
            self.access_id = None
            self.access_until = self.access_next_at = 0.0
            if self.on_resume is not None:
                self.on_resume()

    def subscription_ready(self):
        """Make outstanding work due. A subscription never grants access."""
        self.usage_retry_at = self.admission_retry_at = self.access_next_at = 0.0
        if self.returning is not None:
            self.returning["next_send"] = 0.0
        if self.client is not None:
            self.client.subscription_ready()

    def _flush_usage(self, force=False):
        if self.journal is None:
            return False
        reports = self.journal.pending()
        if not reports:
            self.usage_wait_since = None
            return False
        now = self.clock.boottime()
        if self.usage_wait_since is None:
            self.usage_wait_since = now
        if force or now >= self.usage_retry_at:
            self.usage_retry_at = now + 2
            for lease, used in reports:
                message = wire.message(wire.USAGE_FINAL, lease + "/final-usage",
                                       lease=lease, used_s=used)
                try:
                    self.link.send(wire.topic_up(self.config.child, self.config.device),
                                   wire.encode(message))
                except OSError:
                    break
        return True

    def _flush_admissions(self, force=False):
        """Reconcile HELLOs which can no longer authorise a local session.

        Keep the barrier until the authority confirms retirement. A retry of
        HELLO itself could reserve new time while nobody is using the desktop.
        An active client owns its own in-flight request instead.
        """
        if self.journal is None or self.client is not None:
            return False
        pending = self.journal.admissions()
        if not pending:
            return False
        now = self.clock.boottime()
        if force or now >= self.admission_retry_at:
            self.admission_retry_at = now + 2
            for operation in pending:
                message = wire.message(wire.HELLO_ABANDON, operation + "/abandon", hello=operation)
                try:
                    self.link.send(wire.topic_up(self.config.child, self.config.device), wire.encode(message))
                except OSError:
                    break
        return True

    def observe(self, known, session):
        self._check_suspend()
        self.known = known
        if not known:
            return
        sid = session.id if session is not None else None
        if sid != self.session:
            if self.session is not None:
                log.info("session %s no longer chargeable (locked, inactive or ended)", self.session)
            self.close()
            self.session = sid
            if self.preflight and self.denial_reason is None:
                # A check from another foreground interval cannot admit this one.
                self.access_id = None
                self.access_until = self.access_next_at = 0.0
            self.recheck_until = 0.0
            if sid is not None and self.denial_reason is not None:
                now = self.clock.boottime()
                if self.preflight and now >= self.next_recheck and now >= self.access_until:
                    # Allow one round trip before repeating a cached denial.
                    # Switching rapidly cannot continuously extend the window.
                    self.recheck_until = now + 1
                    self.next_recheck = now + 30
                # A child actively trying to resume must not wait for the
                # slower background check. This does not authorise a lease.
                self.access_next_at = 0.0
            self.entry_notice_pending = sid is not None
            # Locking, switching user or logging out must not erase a
            # denial or restart an unauthorised entry grace interval.
            if self.dry_run or self.denial_reason is None:
                self.denied = None
                self.retry_at = 0.0
            self.relock_at = 0.0

    def _deny(self, sid, reason):
        now = self.clock.boottime()
        if not self.dry_run:
            if self.denial_reason is None:
                self.access_next_at = 0.0
                self.access_id = None
            self.denial_reason = reason
            self.access_until = 0.0
        self.denied = sid
        self.relock_at = now + RELOCK_SECONDS
        # Enforcement never waits for a notification daemon.
        self.lock(sid, reason)
        if not self.dry_run and (self.last_denial_notice is None or
                                 now - self.last_denial_notice >= 30):
            self.last_denial_notice = now
            self.denial_notification("Zeitfarm", denial_message(reason, self.translations))

    def _check_access(self, now):
        """Check eligibility while locked, without starting a lease."""
        if now < self.access_next_at:
            return
        self.access_next_at = now + ACCESS_POLL_SECONDS
        self.access_id = "access/" + secrets.token_hex(16)
        self.access_sent_at = now
        try:
            self.link.send(wire.topic_up(self.config.child, self.config.device),
                           wire.encode(wire.message(wire.ACCESS_CHECK, self.access_id)))
        except OSError:
            self.access_id = None

    def _access_status(self, message):
        now = self.clock.boottime()
        if (self.dry_run or (self.denial_reason is None and not self.preflight) or self.access_id is None or
                message["id"] != self.access_id or
                now - self.access_sent_at > ACCESS_POLL_SECONDS or
                type(message.get("possible")) is not bool):
            return
        self.access_id = None
        self.recheck_until = 0.0
        if message["possible"]:
            self.access_until = now + ACCESS_VALID_SECONDS
            self.retry_at = 0.0
        else:
            self.access_until = 0.0
            reason = message.get("reason")
            if isinstance(reason, str) and reason in wire.DENIAL_REASONS:
                self.denial_reason = reason
                if self.session is None and reason in (wire.NO_CREDIT, wire.PAUSED, wire.DOWNTIME):
                    # Only slow down confirmed negative answers on an idle
                    # desktop. Missing answers, positive hints, pending
                    # settlement and active sessions retain the fast checks.
                    # Credit/resume hints already reset access_next_at.
                    self.access_next_at = now + ACCESS_IDLE_NEGATIVE_SECONDS + random.uniform(0, 5)

    def _entry_grace(self, now):
        if self.admission_started is None:
            self.admission_started = now
        return max(0.0, ENTRY_GRACE_SECONDS - (now - self.admission_started))

    def step(self):
        self._check_suspend()
        now = self.clock.boottime()
        if self.returning is not None:
            self._return_step(now)
            self._flush_usage()
            self._flush_admissions()
            return
        if self.handoff_until is not None and now >= self.handoff_until:
            self.handoff_until = None
            if self.session is not None and (self.client is None or not self.client.running):
                self.close()
                self._deny(self.session, "replacement grant not confirmed")
                self.retry_at = now + RETRY_SECONDS
        if self._flush_usage():
            # Do not let an unconfirmed replacement run unmetered while
            # an older report waits for its acknowledgement.
            if self.client is not None:
                self.close()
            # Never acquire a second grant before the previous final report
            # has been acknowledged. No local entitlement while waiting.
            limit = RETRY_SECONDS if self.dry_run else ENTRY_GRACE_SECONDS
            if (self.session is not None and
                    (self.denial_reason is not None or now - self.usage_wait_since >= limit)
                    and (self.denied != self.session or now >= self.relock_at)):
                self._deny(self.session, wire.DOWNTIME if self.denial_reason == wire.DOWNTIME
                           else "waiting for usage settlement")
            return
        if self.client is not None and self.client.locked:
            self.close()
            self.retry_at = now + RETRY_SECONDS
        if self._flush_admissions():
            if (not self.dry_run and self.session is not None and
                    (self.denied != self.session or now >= self.relock_at)):
                self._deny(self.session, self.denial_reason or "authorisation unavailable")
            return
        if (self.preflight and self.session is not None and self.client is None
                and self.denial_reason is None):
            # A read-only round trip must precede the first billable HELLO.
            # Both operations share the existing entry deadline.
            if self._entry_grace(now) <= 0:
                self._deny(self.session, "authorisation unavailable")
                return
            if now >= self.access_until:
                self._check_access(now)
                return
            self.access_until = 0.0
        if self.client is None and not self.dry_run and self.denial_reason is not None:
            self._check_access(now)
            if self.session is None:
                return
            if self.known and now < self.recheck_until and self.access_id is not None:
                return
            if not self.known or now >= self.access_until:
                if self.denied != self.session or now >= self.relock_at:
                    self._deny(self.session, self.denial_reason)
                return
            # A fresh positive hint permits one short attempt to get a real
            # lease; it is not itself a grant and cannot unlock the desktop.
            self.access_until = 0.0
            self.admission_started = now
            self.access_id = None
        if self.session is None:
            return
        if self.client is None:
            if not self.known or now < self.retry_at:
                return
            grace = 30.0 if self.dry_run else self._entry_grace(now)
            if not self.dry_run and grace <= 0:
                self._deny(self.session, "authorisation unavailable")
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
                durable_usage=self.journal is not None,
                first_grace_seconds=grace,
                translations=self.translations,
                prepare_hello=self.journal.prepare_hello if self.journal is not None else None,
            )
            log.info("watching session %s of %s", sid, self.config.user)
        self.client.tick()
        # A critical message sent at the actual lock may be hidden by GNOME.
        # Also warn shortly BEFORE the hard deadline, without extending it.
        if not self.dry_run and self.client.running:
            left = self.client.remaining()
            if left > 10:
                self.final_notice_lease = None
            elif (0 < left <= 10 and self.final_notice_lease != self.client.lease_id
                  and self.client.expiry_reason != wire.DOWNTIME and self.client.pause_remaining() is None):
                self.final_notice_lease = self.client.lease_id
                body = ("Your screen time is almost up. The screen will lock shortly."
                        if self.client.no_more_time else
                        "The screen may lock in a few seconds unless more time is confirmed.")
                self.urgent_notification("Zeitfarm", self.translations.gettext(body))
        if self.journal is not None:
            self.journal.checkpoint(self.client)
        self._entry_notice()
        if self.client.locked:
            self.close()
            self.retry_at = now + RETRY_SECONDS

    def receive(self, topic, payload):
        source = self.link
        self._check_suspend()
        # A queued message can be the very first event after resume.
        if source is not self.link or topic != wire.topic_down(self.config.child, self.config.device):
            return
        try:
            message = wire.decode(payload, allowed=wire.SERVER_TYPES)
        except wire.WireError:
            return
        if message["type"] == wire.ACCESS_STATUS:
            self._access_status(message)
            return
        if message["type"] == wire.HELLO_ABANDON_ACK:
            operation = message.get("hello")
            if (self.journal is not None and isinstance(operation, str)
                    and message["id"] == operation + "/abandon"
                    and operation in self.journal.admissions()):
                self.journal.acknowledge_admission(operation)
                log.info("unanswered authorisation request reconciled")
                self.access_next_at = 0.0
                self.retry_at = 0.0
                self.admission_retry_at = 0.0
            return
        if message["type"] == wire.USAGE_ACK:
            lease = message.get("lease")
            if (self.journal is not None and isinstance(lease, str)
                    and message["id"] == lease + "/final-usage"):
                self.journal.acknowledge(lease)
            return
        if message["type"] == wire.PAUSE_NOTICE:
            if self.client and self.client.running:
                self.client.pause_notice(message)
            return
        if message["type"] == wire.RETURN_LEASE:
            self._begin_return(message)
            return
        if message["type"] == wire.CONTROL_DONE:
            self._control_done(message)
            return
        if self.returning is not None:
            return
        if message["type"] == wire.CREDIT_CHANGED:
            self.credit_changed(message)
            return
        if self.client is None or self.client.locked or message["type"] != wire.LEASE:
            return
        # A persistent subscription can see late answers from old sessions.
        # Only the current request or an explicit revocation of this lease
        # may change the state machine.
        reply_id = message["id"]
        revoke_id = f"revoked/{self.client.lease_id}" if self.client.lease_id else None
        if reply_id != self.client._pending_id and reply_id != revoke_id:
            return
        self.client.on_message(topic, payload)
        if self.journal is not None:
            self.journal.checkpoint(self.client, force=True, hello_id=reply_id
                                    if self.client.running or self.client.locked else None)
        if self.client.running and not self.client.locked:
            self.denied = None
            self.denial_reason = None
            self.admission_started = None
            self.access_until = 0.0
            self.access_id = None
            self.last_denial_notice = None
            self.handoff_until = None
            self._entry_notice()

    def _entry_notice(self):
        if not (self.entry_notice_pending and self.known and self.session is not None
                and self.client is not None and self.client.running
                and self.client.remaining() > 0):
            return
        self.entry_notice_pending = False
        # The upcoming downtime warning takes priority over a welcome.
        if self.client.pause_remaining() is not None:
            return
        if self.client.expiry_reason == wire.DOWNTIME and self.client.remaining() <= 300:
            return
        if self.client.unlimited:
            self.notification("Zeitfarm", self.translations.gettext("Screen time is currently unlimited."))
            return
        total = self.client.total_remaining()
        # The existing urgent final-minute warning takes priority;
        # a welcome and a critical warning must not arrive together.
        if total > 0 and not (total <= 60 and 1 in self.config.notifications.warn_minutes):
            self.notification("Zeitfarm",
                              self.translations.gettext("Screen time available: %(duration)s.") % {"duration": format_duration(total)})

    def _begin_return(self, message):
        op, lease_id, action = (message.get(k) for k in ("operation", "lease", "action"))
        if not isinstance(op, str) or not isinstance(lease_id, str):
            return
        if action not in ("pause", "reset", "unlimited", "limited") and not (
                isinstance(action, str) and action.startswith("-") and action[1:].isdigit()):
            return
        if op in self.completed_returns:
            return
        if self.returning is not None:
            # A retransmission must not restart its timer or discard usage.
            if self.returning["operation"] == op and self.returning["lease"] == lease_id:
                self._return_step(self.clock.boottime())
            return
        c = self.client
        if c is not None and c.lease_id is not None and c.lease_id != lease_id:
            return  # obsolete request; never withdraw a replacement grant
        now = self.clock.boottime()
        used = c.used_seconds() if c is not None and c.lease_id == lease_id else 0
        # A debit is a short handoff, not a new unmetered grace period.
        limit = min(now + 3, c.deadline) if c and c.deadline is not None else now
        self.return_client = c if c is not None and c.metered else None
        self.client = None  # invalidate pending requests before acknowledging
        self.returning = {"operation": op, "lease": lease_id, "action": action,
                          "used": used, "next_send": now, "next_lock": now}
        self.handoff_until = limit if action.startswith("-") or action in ("unlimited", "limited") else None
        log.info("withdrawing reservation for parent action %s", action)
        log.debug("withdrawing lease %s", lease_id)
        self._return_step(now)

    def _return_step(self, now):
        item = self.returning
        must_stop = item["action"] in ("pause", "reset") or (
            self.handoff_until is not None and now >= self.handoff_until)
        if (must_stop and self.session is not None and now >= item["next_lock"]
                and (self.denied != self.session or now >= self.relock_at)):
            self._deny(self.session, wire.PAUSED if item["action"] == "pause" else wire.PENDING)
            item["next_lock"] = now + RELOCK_SECONDS
        # Unknown logind state is not confirmation of a stopped session.
        # Dry-run deliberately acknowledges a simulated stop, not a real lock.
        if not self.known or (must_stop and self.session is not None and not self.dry_run):
            return
        if self.return_client is not None:
            # Keep metering until a pause/reset is actually observed as
            # inactive; for a debit the existing bounded handoff applies.
            self.journal.finalize(self.return_client)
            self.return_client = None
            self.usage_retry_at = 0.0
        if self.journal is not None and any(lease == item["lease"] for lease, _ in self.journal.pending()):
            return  # final report, then the existing control confirmation
        if now < item["next_send"]:
            return
        item["next_send"] = now + 2
        message = wire.message(
            wire.RETURNED, item["operation"] + "/" + item["lease"] + "/returned",
            operation=item["operation"], lease=item["lease"], used_s=item["used"],
        )
        try:
            self.link.send(wire.topic_up(self.config.child, self.config.device), wire.encode(message))
        except OSError:
            pass  # keep the barrier and retry with the same operation

    def _control_done(self, message):
        item = self.returning
        if item is None or message.get("operation") != item["operation"]:
            return
        if type(message.get("blocked")) is not bool:
            return
        if self.return_client is not None:
            return  # expiry is not a locally confirmed stop
        # Completion is about the account, not proof of a physical lock.
        # If it arrived after expiry rather than after our ACK, keep denying
        # a still-active session for suspension/reset.
        if (message["blocked"] or item["action"] == "reset") and self.session is not None and self.denied != self.session:
            self._deny(self.session, wire.PAUSED if message["blocked"] else wire.PENDING)
        self.completed_returns.append(item["operation"])
        self.returning = None
        now = self.clock.boottime()
        if message["blocked"] or item["action"] == "reset":
            self.handoff_until = None
            self.retry_at = now + RETRY_SECONDS
        else:
            self.retry_at = 0.0
        log.info("parent adjustment completed: %s", item["action"])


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
        unlimited = message.get("unlimited") is True
        mode_changed = message.get("mode_changed") is True
        if mode_changed:
            # Invalidate advisory eligibility issued before the mode changed.
            self.access_until = 0.0
            self.access_id = None
            self.access_next_at = 0.0
        if unlimited:
            body = self.translations.gettext("Screen time is currently unlimited.")
        elif mode_changed:
            body = self.translations.gettext("The screen time limit is active again.")
        elif added:
            body = self.translations.gettext("You received %(duration)s of screen time.") % {"duration": format_duration(added)}
        else:
            body = self.translations.gettext("Screen time has been enabled again.")
        if not unlimited:
            body += " " + self.translations.gettext("Account balance: %(duration)s.") % {"duration": format_duration(left)}
        if blocked:
            body += " " + self.translations.gettext("Usage is still suspended.")
        self.notification("Zeitfarm", body)
        # A top-up during entry already shows the balance. Do not follow it
        # immediately with a second welcome for the same active interval.
        if self.session is not None and not blocked and (left or unlimited):
            self.entry_notice_pending = False
        if blocked or not (left or unlimited):
            return
        # A credit hint only wakes the read-only eligibility check; it does
        # not authorise an unlock or reset the enforcement latch.
        self.access_next_at = 0.0
        log.info("account credit changed; requesting fresh authorisation")
        if self.client is not None and self.client.locked:
            self.close()
        if self.client is None:
            self.retry_at = 0.0
        else:
            self.client.refresh_credit()


async def run_client(config, clock, broker, dry_run):
    # GUI dependencies belong to the Linux adapter. Meter is shared with macOS.
    from . import notify
    from .i18n import DesktopTranslations, watch_language
    from .session_bus import SessionMonitor
    from .lock_display import LockDisplay

    loop = asyncio.get_running_loop()
    wake = asyncio.Event()
    stopping = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stopping.set)
    language_changed = asyncio.Event()
    def session_changed():
        wake.set()
        language_changed.set()

    monitor = SessionMonitor(config.user, session_changed)
    jobs = set()
    lock_jobs = {}
    translations = DesktopTranslations(config.user, cache_dir=STATE_DIR)
    notifier = notify.desktop_notifier(config.user)
    urgent_notifier = notify.desktop_notifier(config.user, critical=True)
    denial_notifier = notify.desktop_notifier(config.user, transient=True)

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
        log.warning("requesting lock of session %s: %s", sid, reason)
        job = task(monitor.lock_session(sid))
        display.lock_requested(sid)
        lock_jobs[sid] = job
        def forget(finished):
            if lock_jobs.get(sid) is finished:
                lock_jobs.pop(sid, None)
        job.add_done_callback(forget)

    def notification(title, body):
        task(asyncio.to_thread(notifier, title, body))

    def urgent_notification(title, body):
        if title == "Zeitfarm · Pause":
            task(asyncio.to_thread(urgent_notifier, title, body))
            return
        task(asyncio.to_thread(urgent_notifier, translations.gettext("%(title)s — time almost up") % {"title": title},
                               translations.gettext("%(body)s Save your work now.") % {"body": body}))

    async def show_denial(title, body, reason):
        # The lock itself is immediate. A desktop hint is not authoritative:
        # let queued access/grant replies supersede it before delivery.
        await asyncio.sleep(.2)
        if (meter.denial_reason != reason or meter.access_until > clock.boottime()
                or (meter.client is not None and meter.client.running and not meter.client.locked)):
            return
        await asyncio.to_thread(denial_notifier, title, body)

    def denial_notification(title, body):
        task(show_denial(title, body, meter.denial_reason))

    display = LockDisplay(config.user)
    journal = UsageJournal.for_client(config, clock)

    def reconnect():
        # A half-open TCP connection can still look connected to Paho for
        # minutes. Retire the entire owner (including its outbound queue).
        # Never join the old network thread on the lock/lease event loop.
        old = meter.link
        meter.link = MqttLink(broker)
        task(asyncio.to_thread(old.stop))
        log.info("reconnecting to broker after resume")
        start_link(meter.link, resuming=True)

    meter = Meter(config, clock, MqttLink(broker), dry_run, lock, notification,
                  urgent_notification, journal, denial_notification, translations,
                  on_resume=reconnect)

    def received(source, topic, payload):
        if source is not meter.link or stopping.is_set():
            return
        try:
            meter.receive(topic, payload)
        except (ValueError, KeyError) as exc:
            log.warning("invalid lease response: %s", exc)
        wake.set()

    def ready(source):
        if source is meter.link and not stopping.is_set():
            meter.subscription_ready()
            wake.set()

    def start_link(source, *, resuming=False):
        source.subscribe(wire.topic_down(config.child, config.device),
                         lambda t, p: loop.call_soon_threadsafe(received, source, t, p))

        def start():
            if source is not meter.link or stopping.is_set():
                return
            try:
                source.start_persistent(on_ready=lambda: loop.call_soon_threadsafe(ready, source))
            except (OSError, MqttUnavailable) as exc:
                # Paho retries network errors itself. Local TLS setup can fail
                # before its thread starts. Keep enforcing during that outage.
                if not resuming:
                    raise
                log.warning("cannot set up broker after resume: %s", exc)
                loop.call_later(5, start)

        start()

    start_link(meter.link)

    async def resolve_language():
        try:
            await watch_language(monitor, translations, language_changed)
        except Exception:
            log.exception("desktop language watcher failed; retaining cached/fallback language")

    language_watcher = asyncio.create_task(resolve_language())
    watcher = asyncio.create_task(monitor.run())
    stopper = asyncio.create_task(stopping.wait())
    try:
        while not stopping.is_set():
            wake.clear()
            meter.observe(monitor.known, monitor.session)
            meter.step()
            # Dry runs publish the active balance, but no lock-screen denial.
            display.update(None if dry_run else meter.denial_reason,
                           meter.access_until > clock.boottime(), client=meter.client,
                           session=meter.session)
            # Idle: no one-second polling. A signal or MQTT answer wakes us.
            # Active/denied: keep the local CLOCK_BOOTTIME deadline precise.
            wait = (1 if meter.session is not None or meter.returning is not None
                    or journal.pending() or journal.admissions() or meter.denial_reason is not None else 10)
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
        language_watcher.cancel()
        await asyncio.gather(language_watcher, return_exceptions=True)
        display.close()
        meter.close()
        # A normal shutdown durably queues the final report even if the
        # network disappears before MQTT can acknowledge it.
        if meter.return_client is not None:
            journal.finalize(meter.return_client)
        meter._flush_usage(force=True)
        meter._flush_admissions(force=True)
        watcher.cancel()
        stopper.cancel()
        await asyncio.gather(watcher, stopper, return_exceptions=True)
        await asyncio.to_thread(meter.link.stop)
        journal.close()
        if jobs:
            await asyncio.gather(*list(jobs), return_exceptions=True)
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.remove_signal_handler(sig)
    return 0
