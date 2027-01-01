"""``screentime.client`` – the half that runs on the child's machine.

DESIGN §5.  The client owns exactly one decision: *is there time left, and if
not, end the session.*  Everything else — how much time exists, how long one
grant is, whether the child is blocked — is the server's answer.  A client that
could decide any of that would be a client a child could edit.

The state machine is deliberately small, and three properties matter more than
the code:

*It counts on its own clock.*  A lease arrives as a *duration* and is turned
into a local deadline with ``CLOCK_BOOTTIME``.  Server and client never compare
timestamps, and a lease keeps running when the network is gone (ADR 0003).

*Retries are free.*  Every request reuses one operation id until it is
answered, so a reply lost in a tunnel cannot buy a second reservation.

*Silence is not failure.*  No answer means "keep going until the deadline you
already hold", not "lock".  Only an explicit ``lock`` from the server, or a
deadline that actually passed, ends a session.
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
import math
import secrets
from threading import Lock
from gettext import NullTranslations
from typing import Any, Callable, Protocol

from . import wire
from .protocol import RENEW_FRACTION

log = logging.getLogger("screentime.client")

#: How long to wait before repeating an unanswered request.  The lease itself
#: keeps the session alive meanwhile, so this only bounds how stale the client's
#: picture of its budget can get.
RETRY_SECONDS = 30.0
#: How long to wait before asking again after a reply that extended nothing.
RENEW_BACKOFF_SECONDS = 30.0
#: How long the first lease may take to arrive.  Until a lease exists the child
#: holds no deadline and nothing is authorised; a hello that goes unanswered
#: for this long locks, instead of leaving the session open.  A *running*
#: lease is unaffected (ADR 0003): silence there means "keep the deadline".
FIRST_LEASE_GRACE_SECONDS = 30.0
#: Retries before saying out loud that the request goes unanswered (90 s).
UNANSWERED_TRIES = 3
#: How often a failing send may be reported.  The transport is retried every
#: tick -- a second -- and saying so each time turns one broken link into one
#: journal entry per second, for as long as the outage lasts.
SEND_WARNING_SECONDS = 60.0


def format_duration(seconds: float) -> str:
    """Compact human-readable duration, rounded to whole seconds for display only."""
    minutes, seconds = divmod(max(0, round(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    parts = []
    if hours:
        parts.append(f"{hours} h")
    if minutes:
        parts.append(f"{minutes} min")
    if seconds or not parts:
        parts.append(f"{seconds} s")
    return " ".join(parts)


class Link(Protocol):
    """What the client needs from a transport."""

    def send(self, topic: str, payload: str) -> None:
        ...


class Clock(Protocol):
    def boottime(self) -> float:
        ...

    def monotonic(self) -> float:
        ...

    def realtime(self) -> str:
        ...


class Client:
    """Turns heartbeats into a local deadline, and a deadline into a lock."""

    def __init__(
        self,
        child_id: str,
        device_id: str,
        session: str,
        link: Link,
        clock: Clock,
        lock: Callable[[str], None] | None = None,
        notify: Callable[[str, str], None] | None = None,
        warn_seconds: list[float] | None = None,
        status_seconds: float = 900.0,
        status_from_seconds: float = 7200.0,
        notice_title: str = "Screen time",
        notify_urgent: Callable[[str, str], None] | None = None,
        durable_usage: bool = False,
        first_grace_seconds: float = FIRST_LEASE_GRACE_SECONDS,
        translations=None,
        prepare_hello: Callable[[str], None] | None = None,
    ) -> None:
        self.translations = translations or NullTranslations()
        self.child_id = child_id
        self.device_id = device_id
        self.session = session
        self.link = link
        self.clock = clock
        self._lock_hook = lock or (lambda reason: log.warning("would lock: %s", reason))

        #: Absolute local deadline (boottime seconds), or ``None`` before the
        #: first grant.
        self.deadline: float | None = None
        #: One block, as the server sends it; renew when a third is left.
        self.chunk = 0.0
        #: The lease's whole reservation, which grows with every renewal.
        #: The renew threshold is a fraction of a block, but what a session
        #: may report as used is bounded by the whole reservation: a lease
        #: three blocks old has consumed up to three blocks, and settling it
        #: as one would give the rest back for free.
        self.reserved = 0.0
        #: The operation id of the last lease reply, to ignore duplicates:
        #: QoS 1 delivers a reply at least once, and a repeated "renewed"
        #: replayed onto a fresh deadline would hand out another block.
        self._last_reply_id: str | None = None
        #: True when the server said there is no further time for this lease.
        #: The block that is running keeps running to its deadline -- refusing
        #: a renewal is not a revocation of time already granted -- but no
        #: further request goes out.
        self.no_more_time = False
        self._refresh_requested = False
        self.unlimited = False
        #: When "continued" was last written to the journal, for rate limiting.
        self._last_continued_log = 0.0
        #: Do not ask again before this much is left.  Set when a reply said
        #: "continued" without moving the deadline: asking once a second for
        #: the rest of the block is what a client does when it has no other way
        #: to say "I heard you, and I am still waiting".
        self._renew_after: float | None = None
        #: When the first hello went out, to bound the wait for the first lease.
        self._first_ask: float | None = None
        #: Begin of the current lease on the local clock, for the usage report.
        self.lease_id: str | None = None
        self.lease_started = 0.0
        self.lease_started_mono = 0.0
        self.durable_usage = durable_usage
        self.prepare_hello = prepare_hello
        self.first_grace_seconds = first_grace_seconds
        self.metered = False
        self.expiry_reason = "grant expired"
        self.available = 0.0
        self.locked = False
        self._lock_guard = Lock()

        self._pending_id: str | None = None
        self._pending_at: float = 0.0
        self._pending_since: float = 0.0
        self._pending_tries = 0
        self._warned_unanswered = False
        self._send_failures = 0
        self._send_warned_at: float | None = None
        self._counter = 0
        #: Distinguishes this run from every earlier one.  The counter alone
        #: restarts at 1 with the process, so a client that was restarted
        #: re-sent ``<device>/hello/1`` -- an id the server had already seen,
        #: now carrying a different session and lease.  The server keeps
        #: operation ids to make retries free, and rightly refuses to treat two
        #: different requests as one; the outcome was a server that answered no
        #: hello at all after every restart.  A per-run tag keeps retries
        #: idempotent inside a run (which is what the guarantee is for) and
        #: makes the first request of a new run a new request.
        self._run = secrets.token_hex(16)

        # Warnings are the courtesy of the meter: they say what the deadline
        # will do anyway.  They are fired once per lease, in descending order
        # of urgency as the clock runs down.  ``status_seconds`` is the wider
        # rhythm ("30 minutes left"); the 15-minute warning replaces the
        # status message at the same mark, so the two never double up.
        self._notify_hook = notify or (lambda title, body: log.info("%s: %s", title, body))
        self._notify_urgent = notify_urgent or self._notify_hook
        self._warn_seconds = sorted(
            {float(s) for s in (warn_seconds or (15 * 60, 5 * 60, 1 * 60)) if s > 0},
            reverse=True,
        )
        self._status_seconds = float(status_seconds)
        #: How far from the end the status reports begin; 0 means no limit.
        self._status_from = float(status_from_seconds)
        self._notice_title = notice_title
        self._fired: set[float] = set()
        self._downtime_fired: set[int] = set()
        #: Highest remaining time seen since the last fresh grant.  A mark
        #: fires when the remaining time crosses it downward -- that is,
        #: ``remaining <= mark < peak``.  Without the peak, a mark far above
        #: the remaining time would count as "reached" and fire at once.
        self._peak = 0.0
        self.pause_at = None
        self.pause_id = None
        self.pause_marks = set()

    # -- what the state machine reports ------------------------------------

    def remaining(self) -> float:
        """Seconds left on the current lease, on the local clock."""
        if self.deadline is None:
            return 0.0
        return max(0.0, self.deadline - self.clock.boottime())

    def total_remaining(self) -> float:
        """Everything the child has left: the balance plus the running lease.

        The countdown is about the child's time, not about the size of a
        block.  Measured against the lease alone, a 15-minute block would
        announce "only 5 minutes left" and then "only 1 minute left" in every
        single block, however many hours of balance are still there, and the
        15-minute warning could never be reached at all.
        """
        if self.deadline is None:
            return 0.0
        return max(0.0, self.available + self.remaining())

    @property
    def running(self) -> bool:
        return self.deadline is not None and not self.locked

    # -- the loop ----------------------------------------------------------

    def _lock_once(self, reason: str) -> None:
        # The daemon tick and the MQTT callback run on different threads.
        with self._lock_guard:
            if self.locked:
                return
            self.locked = True
        self._lock_hook(reason)

    def refresh_credit(self) -> None:
        """A push is only a request to check with the authority."""
        if not self.locked:
            self._refresh_requested = True

    def subscription_ready(self) -> None:
        """Retry an unanswered admission on the next tick, with its original ID and deadline."""
        if self.deadline is None and self._pending_id is not None:
            self._pending_at = self.clock.boottime() - RETRY_SECONDS

    def pause_remaining(self):
        if self.pause_at is None:
            return None
        left = max(0, self.pause_at - self.clock.boottime())
        if ((self.no_more_time or self.expiry_reason == wire.DOWNTIME) and left > self.remaining()
                or not self.unlimited and left > self.total_remaining()):
            return None
        return left

    def pause_notice(self, message):
        if not self.lease_id or message.get("lease") != self.lease_id or "delay" not in message:
            return
        delay = message["delay"]
        if delay is None:
            if self.pause_at is not None:
                self._notify_hook("Zeitfarm", self.translations.gettext("The planned pause was cancelled."))
            self.pause_at = self.pause_id = None
            self.pause_marks.clear()
            return
        if type(delay) not in (int, float) or not 0 <= delay <= 300:
            return
        deadline = self.clock.boottime() + delay
        if self.pause_id == message["id"]:
            self.pause_at = min(self.pause_at, deadline)
        else:
            self.pause_id, self.pause_at = message["id"], deadline
            self.pause_marks.clear()
        self._check_notifications(self.clock.boottime())

    def tick(self) -> None:
        """One pass: ask for time, renew, or expire.  Call this every second."""
        now = self.clock.boottime()
        if self.locked:
            return
        if self.pause_at is not None and now >= self.pause_at and self.pause_at <= self.deadline:
            self._lock_once(wire.PAUSED)
            return
        if self.deadline is not None and now >= self.deadline:
            # The lease ran out with no answer.  That is not a server refusal,
            # it is simply the end of what was granted, and it ends the session
            # exactly as a lock would — the child was told when it started.
            self._lock_once(self.expiry_reason)
            return

        self._check_notifications(now)

        if self.deadline is None:
            if self._first_ask is None:
                self._first_ask = now
            if now - self._first_ask > self.first_grace_seconds:
                # No lease, no authorisation.  This is not the "silence is not
                # failure" case: that promise is about a deadline already
                # held.  Before the first grant, waiting forever would mean
                # free use for anyone who can keep the broker away.
                self._lock_once("no answer to the first hello in 30s"
                                if self.first_grace_seconds == FIRST_LEASE_GRACE_SECONDS
                                else "authorisation unavailable")
            else:
                self._ask(wire.HELLO, now)
        elif self._refresh_requested:
            # Even a refused renewal may become possible after a top-up.
            # Keep the existing request ID if a reply is still outstanding.
            self._ask(wire.BEAT, now)
        elif not self.no_more_time and self.remaining() <= self.chunk * RENEW_FRACTION:
            if self._renew_after is not None and self.remaining() > self._renew_after:
                return  # asked already, and told nothing had changed
            self._ask(wire.BEAT, now)

    def _check_notifications(self, now: float) -> None:
        """Fire each warning once as the remaining time crosses its mark."""
        if self.deadline is None or self.locked:
            return
        pause = self.pause_remaining()
        if pause is not None:
            crossed = {mark for mark in (300, 60, 10) if 0 < pause <= mark} - self.pause_marks
            if crossed:
                self.pause_marks.update(crossed)
                minutes, seconds = divmod(math.ceil(pause), 60)
                body = self.translations.gettext(
                    "Your parents are pausing screen time in %(time)s. Save your work. You keep your remaining credit."
                ) % {"time": f"{minutes}:{seconds:02d}"}
                self._notify_urgent("Zeitfarm · Pause", body)
            return
        if self.expiry_reason == wire.DOWNTIME:
            remaining = self.remaining()
            crossed = [mark for mark in (300, 60) if 0 < remaining <= mark
                       and mark not in self._downtime_fired]
            if crossed:
                self._downtime_fired.update(crossed)
                body = self.translations.gettext("Your daily downtime begins in %(duration)s.") % {
                    "duration": self._localized_quantity(remaining)}
                log.info("notifying: %s", body)
                hook = self._notify_urgent if remaining <= 60 else self._notify_hook
                hook(self.translations.gettext(self._notice_title), body)
            return
        if self.unlimited:
            return
        remaining = self.total_remaining()
        if remaining <= 0:
            return
        top_warn = self._warn_seconds[0] if self._warn_seconds else 0.0
        marks = list(self._warn_seconds)
        # Status reports sit one interval above the first warning and repeat
        # every interval below it -- "30 minutes left", "45", and so on,
        # downwards.  At the 15-minute mark the warning takes over.
        if self._status_seconds > 0:
            marks.extend(
                m for m in self._status_marks()
                if m > top_warn and (not self._status_from or m <= self._status_from)
            )
        crossed = [
            mark for mark in sorted(marks, reverse=True)
            if mark not in self._fired and remaining <= mark < self._peak
        ]
        # A short grant or a recovered lease may start inside the final minute.
        if 60.0 in self._warn_seconds and remaining <= 60 and 60.0 not in self._fired and 60.0 not in crossed:
            crossed.append(60.0)
        if not crossed:
            return
        # Ticks normally arrive a second apart, so exactly one mark is crossed
        # and it is announced.  When a whole stretch is skipped -- the client
        # was suspended, the lease renewed in one step -- announcing the marks
        # would be a burst of stale news, none of them true.  One plain
        # report of the actual remaining time says it honestly instead.
        for mark in crossed:
            self._fired.add(mark)
        if len(crossed) == 1 and not (crossed[0] == 60 and remaining < 30):
            self._fire(crossed[0], remaining)
        else:
            self._fire(None, remaining)

    def _status_marks(self) -> list[float]:
        """Status marks at multiples of the interval, lowest first."""
        marks = []
        step = self._status_seconds
        if step <= 0:
            return marks
        mark = 2 * step
        while mark < 24 * 3600:
            marks.append(mark)
            mark += step
        return marks

    def _fire(self, mark: float | None, remaining: float) -> None:
        if mark in self._warn_seconds:
            body = self.translations.gettext("Only %(duration)s of screen time left.") % {"duration": self._localized_quantity(mark)}
        elif mark is not None:
            body = self.translations.gettext("Screen time remaining: %(duration)s.") % {"duration": self._localized_quantity(mark)}
        else:
            body = self.translations.gettext("Screen time remaining: %(duration)s.") % {"duration": self._localized_quantity(remaining)}
        log.info("notifying: %s", body)
        hook = self._notify_urgent if remaining <= 60 and (mark is None or mark in self._warn_seconds) else self._notify_hook
        hook(self.translations.gettext(self._notice_title), body)

    def _localized_quantity(self, seconds: float) -> str:
        if seconds < 30:
            count = max(1, int(seconds))
            return self.translations.ngettext("%(n)d second", "%(n)d seconds", count) % {"n": count}
        count = self._minutes(seconds)
        return self.translations.ngettext("%(n)d minute", "%(n)d minutes", count) % {"n": count}

    @classmethod
    def _quantity(cls, seconds: float) -> str:
        """Minutes, in words a child reads without noticing the wrong plural."""
        if seconds < 30:
            count = max(1, int(seconds))
            return "1 second" if count == 1 else f"{count} seconds"
        minutes = cls._minutes(seconds)
        return "1 minute" if minutes == 1 else f"{minutes} minutes"

    @staticmethod
    def _minutes(seconds: float) -> int:
        return max(1, int(round(seconds / 60)))

    def _ask(self, kind: str, now: float) -> None:
        if self._pending_id is not None and now - self._pending_at < RETRY_SECONDS:
            return  # still waiting; the same id will be re-sent below
        if self._pending_id is None:
            self._counter += 1
            self._pending_id = f"{self.device_id}/{kind}/{self._run}-{self._counter}"
            self._pending_since = now
            self._pending_tries = 0
            self._warned_unanswered = False
        else:
            self._pending_tries += 1
            # Publishing into a broker that nobody listens on is silent: the
            # transport is up, the request leaves, no answer comes back.  One
            # sentence after a minute and a half names the likely culprit
            # instead of leaving a client that looks connected and does nothing.
            if self._pending_tries == UNANSWERED_TRIES and not self._warned_unanswered:
                self._warned_unanswered = True
                log.warning(
                    "no answer to %s after %.0fs - is screentime-server running "
                    "and connected to this broker?",
                    kind, now - self._pending_since,
                )
        self._pending_at = now
        request = wire.message(
            kind,
            self._pending_id,
            session=self.session,
            lease=self.lease_id,
            **({"durable_usage": True} if self.durable_usage else {}),
        )
        # Persist the admission before publishing: a broker may receive it
        # even if the reply never reaches this process. No grant is usable
        # until the runtime checkpoints its matching response.
        if kind == wire.HELLO and self.prepare_hello is not None:
            self.prepare_hello(self._pending_id)
        try:
            self.link.send(wire.topic_up(self.child_id, self.device_id), wire.encode(request))
            # Sending works: the next outage starts with a fresh first line.
            self._send_warned_at = None
            self._send_failures = 0
        except OSError as exc:
            # A transport that is down is not an event: the lease already held
            # keeps running, and the next tick tries again.  The id is kept, so
            # a message that did arrive but whose reply was lost cannot be
            # applied twice.
            #
            # Retrying happens once a second, so reporting every failure would
            # put one line per second in the journal for the whole outage --
            # hundreds of identical lines, none of them news.  The first failure
            # is news; after that, only the count, once a minute.
            self._pending_at = now - RETRY_SECONDS
            self._send_failures += 1
            if self._send_warned_at is None:
                self._send_warned_at = now
                log.info("could not send %s: %s", kind, exc)
            elif now - self._send_warned_at >= SEND_WARNING_SECONDS:
                # The total, not the last minute's worth: during a long outage
                # a number that keeps reading the same looks like a stuck
                # counter, and the trend is the useful part.
                log.info(
                    "still cannot send %s after %d attempts: %s",
                    kind, self._send_failures, exc,
                )
                self._send_warned_at = now

    # -- answers -----------------------------------------------------------

    def on_message(self, topic: str, payload: bytes | str) -> None:
        try:
            parts = wire.parse_topic(topic)
            message = wire.decode(payload, allowed=wire.SERVER_TYPES)
        except wire.WireError as exc:
            log.warning("ignoring message: %s", exc)
            return
        if parts.get("device") != self.device_id or parts["child"] != self.child_id:
            log.warning("message for %s, ignoring", topic)
            return
        if message["type"] == wire.LEASE:
            self.on_lease(message)

    def on_lease(self, message: dict[str, Any]) -> None:
        if self.locked:
            return  # terminal for this instance, even on duplicate delivery
        # A duplicate of the reply already applied: QoS 1 may deliver it
        # twice, and applying "renewed" twice would move the deadline again.
        reply_id = message.get("id")
        if isinstance(reply_id, str) and reply_id == self._last_reply_id:
            log.info("duplicate reply for %s ignored", reply_id)
            return
        credit_refresh = self._refresh_requested
        self._refresh_requested = False
        self._pending_id = None  # whatever it was, it has been answered
        self._pending_tries = 0
        self._warned_unanswered = False
        now = self.clock.boottime()
        action = message.get("action")
        remaining = wire.seconds(message.get("remaining_s"), "remaining_s")

        if action == wire.LOCK and remaining <= 0:
            self._last_reply_id = reply_id if isinstance(reply_id, str) else None
            reason = message.get("reason")
            self._lock_once(reason if isinstance(reason, str) and reason in wire.DENIAL_REASONS
                            else "no time left" if not message.get("available_s") else "refused")
            return

        # ``granted_s`` is the lease's whole reservation, which grows with
        # every renewal; ``chunk_s`` is one block.  The renew threshold is a
        # fraction of the block, so using the reservation meant a lease a few
        # renewals old asked for more time every single second -- the server
        # answered "continued" without extending, and the next tick asked
        # again.  One line per second in the journal, forever.
        granted = wire.seconds(message.get("granted_s"), "granted_s")
        block = wire.seconds(message.get("chunk_s", 0), "chunk_s") or granted or remaining
        previous_total = self.total_remaining()
        previous_lease = self.lease_id
        self.available = wire.seconds(message.get("available_s", 0), "available_s")
        lease_id = message.get("lease")
        if not isinstance(lease_id, str):
            log.warning("lease reply without a lease id")
            return

        if action == wire.GRANTED or lease_id != self.lease_id:
            # A restart may recover a lease already partly spent.
            self.lease_started = now - max(0.0, granted - remaining)
            self.metered = self.durable_usage and message.get("metered") is True
            if self.metered:
                self.lease_started_mono = self.clock.monotonic() - max(0.0, granted - remaining)
            # A fresh grant means a fresh story to tell.  A renewal of the
            # same lease keeps what was already said, and keeps the peak:
            # the child was never above the renewed remaining time.
            self._fired = set()
            self._downtime_fired.clear()
        self.lease_id = lease_id
        self.unlimited = message.get("unlimited") is True
        self.chunk = block
        self.reserved = granted
        previous_deadline = self.deadline
        self.deadline = now + remaining
        if action in (wire.LOCK, wire.CONTINUED) and previous_deadline is not None and previous_lease == lease_id:
            self.deadline = min(previous_deadline, self.deadline)
        # A real increase in the authoritative balance re-arms crossed warning
        # thresholds; a renewal alone must not repeat them.
        total = self.total_remaining()
        if credit_refresh and total > previous_total + 2:
            self._fired.difference_update([mark for mark in self._fired if mark < total])
        self.no_more_time = action == wire.LOCK
        reason = message.get("reason")
        self.expiry_reason = (reason if (self.no_more_time or reason in (wire.PAUSED, wire.DOWNTIME)) and isinstance(reason, str)
                              and reason in wire.DENIAL_REASONS else "grant expired")
        if self.expiry_reason != wire.DOWNTIME:
            self._downtime_fired.clear()
        self._last_reply_id = reply_id if isinstance(reply_id, str) else None
        # A grant also synchronises a missed announcement or cancellation.
        if "pause_delay" in message:
            self.pause_notice({"id": message.get("pause_id", reply_id),
                               "lease": lease_id, "delay": message["pause_delay"]})
        if action == wire.LOCK:
            self._peak = max(self._peak, self.total_remaining())
            log.info("No extension granted; local time expires in %s (total credit left: %s)",
                     format_duration(self.remaining()), format_duration(self.total_remaining()))
            log.debug("lease %s: %s", lease_id, action)
            return
        if action == wire.CONTINUED:
            # No extension came back.  Wait half a minute before asking again:
            # if the server is going to keep saying "continued", a request per
            # second changes nothing except the size of the journal.
            self._renew_after = remaining - RENEW_BACKOFF_SECONDS
        else:
            self._renew_after = None
        # The peak is the child's whole balance, so a renewal -- which trades
        # balance for lease at a constant total -- does not move it.
        self._peak = max(self._peak, self.total_remaining())
        # A "continued" reply says nothing changed, and the client only asks
        # when it is due a renewal -- which normally happens once per block.
        # If it ever asks more often than that, one line a minute is enough to
        # see it; every one of them would bury the rest of the journal.
        log.debug("lease %s: %s; %.3fs local, %.3fs unreserved",
                  lease_id, action, self.remaining(), self.available)
        if action != wire.CONTINUED or now - self._last_continued_log >= 60:
            if action == wire.CONTINUED:
                self._last_continued_log = now
            log.info(
                "Screen time left: %s (%s reserved locally, %s unreserved)",
                format_duration(self.total_remaining()),
                format_duration(self.remaining()),
                format_duration(self.available),
            )

    # -- ending ------------------------------------------------------------

    def used_seconds(self) -> int:
        """How much of the current lease this session actually consumed.

        Bounded by the whole reservation, not by one block: a lease that was
        renewed twice has consumed up to three blocks, and reporting only the
        last one would hand the other two back to the balance on settle.
        """
        if self.deadline is None:
            return 0
        if self.metered:
            # MONOTONIC excludes sleep; BOOTTIME still limits the grant.
            spent = math.ceil(self.clock.monotonic() - self.lease_started_mono)
        else:
            spent = int(self.clock.boottime() - self.lease_started)
        return max(0, min(spent, int(self.reserved)))

    def goodbye(self) -> None:
        """Report what was used, then stop.  Safe to call when nothing ran."""
        if self.lease_id is None or self.locked or self.metered:
            return
        request = wire.message(
            wire.BYE,
            f"{self.lease_id}/bye",
            session=self.session,
            lease=self.lease_id,
            used_s=self.used_seconds(),
        )
        try:
            self.link.send(wire.topic_up(self.child_id, self.device_id), wire.encode(request))
        except OSError as exc:
            # The server will charge the full block instead.  That is the
            # conservative outcome, and it is not worth blocking shutdown for.
            log.info("could not say goodbye: %s", exc)
