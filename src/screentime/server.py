"""``screentime.server`` – the side of the link that owns the account.

DESIGN §2: the server keeps the ledger, decides how much time arrives in one
grant, and speaks to clients and to home.  It is deliberately thin: the
bookkeeping is :mod:`screentime.store`, the state machine is
:mod:`screentime.protocol`, and the vocabulary is :mod:`screentime.wire`.  What
lives here is the translation between a message and a method call.

Nothing here needs a live broker.  :class:`Server` takes a *broker* object with
``publish`` and ``subscribe``, so every rule below is tested against a
dictionary in memory (:class:`tests.test_server.FakeBroker`) and MQTT is one
implementation of an interface rather than the only way to run the code.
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
import sqlite3
from datetime import datetime
from time import perf_counter
from threading import RLock
from typing import Any, Protocol

from . import wire, web_rpc, accounts
from .protocol import GRANULARITY_SECONDS, TTL_SECONDS, LeaseKeeper
from .store import USAGE_RETENTION, NotAuthorised, NotFound, Store, StoreError

log = logging.getLogger("screentime.server")


class Broker(Protocol):
    """What the server needs from a transport."""

    def publish(self, topic: str, payload: str, *, retain: bool = False) -> None:
        ...

    def subscribe(self, topic: str, handler) -> None:
        ...


class Server:
    """Answers heartbeats, applies commands, and keeps parents informed."""

    def __init__(
        self,
        store: Store,
        clock,
        broker: Broker,
        default_chunk: int = TTL_SECONDS,
        web_commands: bool = False,
        metrics=None,
    ) -> None:
        self.store = store
        self.clock = clock
        self.broker = broker
        self.keeper = LeaseKeeper(store, clock, ttl=default_chunk)
        self.web_commands = web_commands
        self._lock = RLock()
        self.metrics = metrics
        self._next_purge = 0.0

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        """Subscribe, then settle whatever lapsed while this process was down."""
        self.broker.subscribe(f"{wire.TOPIC_ROOT}/v{wire.PROTOCOL_VERSION}/+/+/up", self.on_message)
        self.broker.subscribe(f"{wire.TOPIC_ROOT}/v{wire.PROTOCOL_VERSION}/+/cmd", self.on_message)
        if self.web_commands:
            self.broker.subscribe(web_rpc.REQUEST + "+", self.on_message)
        with self._lock:
            for result in self.keeper.recover():
                log.info("settled lapsed lease at startup: %s", result)

            # A service restart keeps CLOCK_BOOTTIME. Rebase once after a host reboot.
            for row in self.store._conn.execute(
                    "SELECT * FROM scheduled_pauses WHERE boot<>?", (self.store.boot,)).fetchall():
                now = self.clock.boottime()
                self.store._conn.execute("UPDATE scheduled_pauses SET boot=?, deadline=? WHERE child_id=?",
                    (self.store.boot, now + accounts.pause_left(self.store, row, now), row["child_id"]))
            self._due_pauses()

    def _due_pauses(self):
        now = self.clock.boottime()
        for row in self.store._conn.execute(
                "SELECT * FROM scheduled_pauses WHERE deadline<=?", (now,)).fetchall():
            child = row["child_id"]
            if self.store.pending_adjustment(child):
                continue  # existing withdrawal already prevents new grants
            op = "scheduled/" + row["operation_id"]
            result = accounts.adjust_live(self.store, child, op, "pause", None, now)
            self._web_adjusted({"operation": op}, result)

    def check_pauses(self):
        with self._lock:
            self._due_pauses()

    def _pause_notice(self, child, device, lease, row, operation):
        delay = max(0, accounts.pause_left(self.store, row, self.clock.boottime())) if row else None
        self.broker.publish(wire.topic_down(child, device), wire.encode(
            wire.message(wire.PAUSE_NOTICE, operation, lease=lease, delay=delay)))

    def _measured(self, kind, action):
        """Measure lock contention separately from work; retain serialization."""
        if self.metrics is None:
            with self._lock:
                return action()
        started = perf_counter()
        acquired = started
        failed = True
        try:
            with self._lock:
                acquired = perf_counter()
                result = action()
                if kind == "message":
                    kind = result or "invalid"
                failed = False
        finally:
            finished = perf_counter()
            self.metrics.record("error" if kind == "message" else kind,
                                acquired - started, finished - acquired, failed)
        return result

    def sweep(self) -> None:
        """Charge leases whose deadline passed.  Call this every few seconds."""
        def work():
            self._due_pauses()
            for _ in self.keeper.sweep():
                pass
            for row in self.store._conn.execute(
                    "SELECT child_id FROM live_adjustments WHERE completed_at IS NULL").fetchall():
                self._advance_adjustment(row["child_id"])
            now = self.clock.boottime()
            if now >= self._next_purge:
                try:
                    self.store.purge_usage(self.clock.realtime())
                except (sqlite3.Error, StoreError, ValueError):
                    log.exception("Usage retention failed, retrying in five minutes")
                    self._next_purge = now + 300
                else:
                    self._next_purge = now + 3600
        self._measured("sweep", work)

    # -- dispatch ----------------------------------------------------------

    def on_message(self, topic: str, payload: bytes | str) -> None:
        def work():
            self._due_pauses()
            if self.web_commands and topic.startswith(web_rpc.REQUEST):
                web_rpc.respond(self.store, self.clock.boottime(), topic, payload, self.broker,
                                on_adjust=self._web_adjusted)
                return "web_rpc"
            return self._dispatch(topic, payload)
        self._measured("message", work)

    def _dispatch(self, topic: str, payload: bytes | str) -> str | None:
        try:
            parts = wire.parse_topic(topic)
        except wire.WireError as exc:
            log.warning("ignoring message: %s", exc)
            return
        child_id = parts["child"]
        device_id = parts.get("device")
        kind = parts["kind"]

        if kind == "up" and device_id:
            try:
                message = wire.decode(payload, allowed=wire.CLIENT_TYPES)
            except wire.WireError as exc:
                log.warning("bad request from %s/%s: %s", child_id, device_id, exc)
                return
            self._from_client(child_id, device_id, message)
            try:
                self.store.record_contact(child_id, device_id, message.get("client_version"),
                                          self.clock.realtime())
            except (sqlite3.Error, ValueError):
                log.warning("Unable to refresh device status", exc_info=True)
            return message["type"]
        elif kind == "cmd" and device_id is None:
            try:
                message = wire.decode(payload, allowed=wire.PARENT_TYPES)
            except wire.WireError as exc:
                log.warning("bad command for %s: %s", child_id, exc)
                return
            self._from_parent(child_id, message)
            return message["type"]
        else:
            log.warning("unexpected topic %s", topic)

    # -- clients -----------------------------------------------------------

    def _from_client(self, child_id: str, device_id: str, message: dict[str, Any]) -> None:
        kind = message["type"]
        session = message.get("session")
        if session is not None and not isinstance(session, str):
            log.warning("bad session id from %s: %r", device_id, session)
            return

        if kind == wire.HELLO_ABANDON:
            self._abandon_hello(child_id, device_id, message)
            return
        if kind == wire.HELLO and self.store.request_spent(message["id"]):
            # Reject delayed QoS delivery even when another lease now exists.
            self._publish_lock(child_id, device_id, message["id"])
            return
        if kind == wire.ACCESS_CHECK:
            self._access_check(child_id, device_id, message["id"])
            return
        if kind == wire.USAGE_FINAL:
            self._final_usage(child_id, device_id, message)
            return
        if kind == wire.RETURNED:
            self._returned(child_id, device_id, message)
            return
        if kind == wire.BYE:
            self._close(child_id, device_id, message)
            if self.store.pending_adjustment(child_id):
                self._advance_adjustment(child_id)
            return

        pending = self.store.pending_adjustment(child_id)
        if pending:
            leases = [lease for lease in self.store.open_leases(child_id)
                      if lease.device_id == device_id]
            if leases:
                for lease in leases:
                    self._request_return(pending, lease)
            else:
                self._publish_lock(child_id, device_id, message["id"],
                                   wire.PAUSED if pending["action"] == "pause" else wire.PENDING)
            return

        # A queued heartbeat for an abandoned lease must not create another
        # reservation after its durable final report was accepted.
        if kind == wire.BEAT and message.get("durable_usage") is True:
            lease_id = message.get("lease")
            try:
                old = self.store.lease(lease_id) if isinstance(lease_id, str) else None
            except NotFound:
                old = None
            if (old is None or old.state != "open" or
                    (old.child_id, old.device_id) != (child_id, device_id)):
                self._publish_lock(child_id, device_id, message["id"])
                return

        # ``hello`` and ``beat`` are the same request to the server.  Keeping
        # them distinct on the wire lets the client say what it thinks is
        # happening without the server having to guess, and lets a future
        # policy treat a fresh session differently from a renewal.
        try:
            answer = self.keeper.keep_alive(
                message["id"], child_id, device_id, session,
                metered=(message.get("durable_usage") is True and
                         self.store.trusts_meter(child_id, device_id)),
            )
        except (NotFound, NotAuthorised) as exc:
            # An unknown child, an unauthorised device pair, a malformed
            # policy: all of them mean "no time", and none of them is worth an
            # exception in a message loop.
            log.info("refusing %s/%s: %s", child_id, device_id, exc)
            answer = None
        except ValueError as exc:
            log.warning("policy for %s is unusable: %s", child_id, exc)
            answer = None
        except StoreError as exc:
            # A store refusal is about this request, not about the server: a
            # client reusing an operation id for different arguments, or one
            # holding a lease it may not.  Nothing here is worth an exception
            # in a message loop -- an uncaught one took the broker connection
            # down and left every later request unanswered.
            log.warning(
                "refusing %s from %s/%s: %s", kind, child_id, device_id, exc
            )
            return
        if answer is None:
            self._publish_lock(child_id, device_id, message["id"],
                               self._access_reason(child_id, device_id) or wire.NO_GRANT)
            return
        reply = wire.message(
            wire.LEASE,
            message["id"],
            action=answer.action,
            lease=answer.lease_id,
            granted_s=float(answer.reserved_seconds),
            remaining_s=max(0.0, float(answer.remaining_seconds)),
            # The lease's own block, not the current policy: the client's
            # renew threshold is a fraction of this number, and comparing it
            # against a different length on either side leaves a band where
            # the client asks and the server answers "continued" forever.
            chunk_s=float(answer.chunk_seconds),
            available_s=float(self.store.grantable(child_id, answer.deadline_boottime)
                              if answer.lease_id else self.store.balance(child_id).available),
            metered=bool(answer.lease_id and self.store.is_metered(answer.lease_id)),
            unlimited=bool(answer.lease_id and self.store.lease(answer.lease_id).free_usage),
            **({"reason": answer.reason or (wire.TIME_UP if answer.lease_id and answer.remaining_seconds > 0
                            else self._access_reason(child_id, device_id) or wire.NO_GRANT)}
               if answer.reason or answer.action == wire.LOCK else {}),
        )
        if answer.lease_id:
            schedule = accounts.scheduled_pause(self.store, child_id)
            reply["pause_delay"] = (max(0, accounts.pause_left(self.store, schedule, self.clock.boottime()))
                                    if schedule else None)
            if schedule:
                reply["pause_id"] = schedule["operation_id"]
        self.broker.publish(wire.topic_down(child_id, device_id), wire.encode(reply))
        self._publish_state(child_id)

    def _abandon_hello(self, child, device, message):
        operation = message.get("hello")
        if not isinstance(operation, str) or message["id"] != operation + "/abandon":
            return
        try:
            lease = self.store.abandon_hello(child, device, operation)
            if lease is not None:
                # Reuse the normal final-usage path, including the limits on
                # late refunds, reset and duplicate final reports. The request
                # tombstone was committed first; retry is safe after a crash.
                self.store.final_usage(child, device, lease, 0, self.clock.realtime())
                log.info("closed unconfirmed grant for %s/%s", child, device)
        except StoreError as exc:
            log.warning("abandoned HELLO rejected for %s/%s: %s", child, device, exc)
            return
        self.broker.publish(wire.topic_down(child, device), wire.encode(
            wire.message(wire.HELLO_ABANDON_ACK, message["id"], hello=operation)), retain=False)
        self._publish_state(child)
        if self.store.pending_adjustment(child):
            self._advance_adjustment(child)

    def _access_reason(self, child_id, device_id):
        """Read-only preflight: no reserve, renew or release.
        
        The positive answer is merely a hint that a fresh HELLO may succeed.
        The real grant still performs every policy and balance check.
        """
        if not self.store._conn.execute(
                "SELECT 1 FROM device_children WHERE child_id=? AND device_id=?",
                (child_id, device_id)).fetchone():
            return wire.NOT_AUTHORISED
        if self.store.is_blocked(child_id):
            return wire.PAUSED
        if self.store.pending_adjustment(child_id):
            return wire.PENDING
        horizon = self.store.downtime_remaining(child_id, self.clock.realtime())
        if horizon is not None and horizon < 1:
            return wire.DOWNTIME
        if any(lease.device_id == device_id for lease in self.store.open_leases(child_id)):
            return wire.NO_GRANT
        if not self.store.is_unlimited(child_id) and self.store.grantable(child_id, self.clock.boottime()) <= 0:
            return wire.NO_CREDIT if self.store.left(child_id, self.clock.boottime()) <= 0 else wire.NO_GRANT
        return None

    def _access_check(self, child, device, operation):
        reason = self._access_reason(child, device)
        if reason == wire.NO_GRANT:
            now = self.clock.boottime()
            horizon = self.store.downtime_remaining(child, self.clock.realtime())
            if any(lease.device_id == device and lease.remaining(now) > 0
                   and (horizon is None or lease.remaining(now) <= horizon + 1)
                   for lease in self.store.open_leases(child)):
                # Eligibility is only a hint: a HELLO must still pass the real
                # session and policy checks before a usable grant comes back.
                reason = None
        self.broker.publish(wire.topic_down(child, device), wire.encode(
            wire.message(wire.ACCESS_STATUS, operation, possible=reason is None,
                         reason=reason)), retain=False)

    def _publish_lock(self, child_id: str, device_id: str, operation_id: str,
                      reason: str = wire.NO_GRANT) -> None:
        reply = wire.message(
            wire.LEASE,
            operation_id,
            action=wire.LOCK,
            lease=None,
            granted_s=0.0,
            remaining_s=0.0,
            chunk_s=0.0,
            available_s=0.0,
            reason=reason,
        )
        self.broker.publish(wire.topic_down(child_id, device_id), wire.encode(reply))
        self._publish_state(child_id)

    def _final_usage(self, child, device, message):
        lease_id = message.get("lease")
        if not isinstance(lease_id, str):
            return
        try:
            used = wire.whole_seconds(message.get("used_s"), "used_s")
            result = self.store.final_usage(child, device, lease_id, used, self.clock.realtime())
        except NotFound:
            # A device may have been offline beyond the correction window.
            # Only retire a report for this sender's expired, timestamped ID.
            prefix = f"{child}@{device}/"
            if not lease_id.startswith(prefix):
                return
            try:
                opened = datetime.fromisoformat(lease_id[len(prefix):].split("~")[0])
                if opened > datetime.fromisoformat(self.clock.realtime()) - USAGE_RETENTION:
                    return
            except (TypeError, ValueError):
                return
            self.broker.publish(wire.topic_down(child, device), wire.encode(
                wire.message(wire.USAGE_ACK, message["id"], lease=lease_id,
                             used_s=used, expired=True)), retain=False)
            return
        except (wire.WireError, StoreError) as exc:
            log.warning("final usage rejected for %s/%s: %s", child, device, exc)
            return
        # ACK only a committed transaction; the client may retry indefinitely.
        self.broker.publish(wire.topic_down(child, device), wire.encode(
            wire.message(wire.USAGE_ACK, message["id"], lease=lease_id,
                         used_s=result["used_seconds"])), retain=False)
        self._publish_state(child)
        if self.store.pending_adjustment(child):
            self._advance_adjustment(child)

    def _close(self, child_id: str, device_id: str, message: dict[str, Any]) -> None:
        """A client says goodbye and reports what it used."""
        used = wire.whole_seconds(message.get("used_s", 0), "used_s")
        lease_id = message.get("lease")
        if not isinstance(lease_id, str):
            self._ack(child_id, message["id"], ok=False, error="bye without a lease id")
            return
        try:
            lease = self.store.lease(lease_id)
        except NotFound:
            self._ack(child_id, message["id"], ok=False, error="no such lease")
            return
        if lease.device_id != device_id or lease.child_id != child_id:
            self._ack(child_id, message["id"], ok=False, error="lease belongs elsewhere")
            return
        if lease.state == "open":
            if self.store.is_metered(lease_id):
                return  # require the durable final report, not a legacy BYE
            self.keeper.report_used(lease_id, used)
        self._ack(child_id, message["id"], ok=True)
        self._publish_state(child_id)

    # -- parents -----------------------------------------------------------

    def _from_parent(self, child_id: str, message: dict[str, Any]) -> None:
        kind = message["type"]
        if self.store.pending_adjustment(child_id):
            self._ack(child_id, message["id"], ok=False, error="adjustment pending")
            return
        if kind == wire.POLICY_SET:
            try:
                chunk = wire.whole_seconds(message.get("chunk_s"), "chunk_s")
                if chunk < GRANULARITY_SECONDS or chunk % GRANULARITY_SECONDS:
                    raise ValueError(
                        f"a grant must be a whole number of "
                        f"{GRANULARITY_SECONDS // 60}-minute blocks, not {chunk}s"
                    )
                self.store.set_policy(message["id"], child_id, chunk)
            except (wire.WireError, ValueError, NotFound) as exc:
                self._ack(child_id, message["id"], ok=False, error=str(exc))
                return
            self._ack(child_id, message["id"], ok=True)
            self._publish_state(child_id)
        elif kind == wire.REVOKE:
            reason = message.get("reason", "revoked")
            try:
                leases = self.store.open_leases(child_id)
                # Tell the client before settling, and directly: waiting for its
                # next heartbeat would leave the screen on for up to a whole
                # renewal interval after the parent pressed the button.
                for lease in leases:
                    self._publish_lock(child_id, lease.device_id, f"revoked/{lease.lease_id}", wire.PAUSED)
                self.keeper.revoke(child_id, str(reason))
                # A revocation that only settled the current lease would be
                # followed by a fresh grant a second later, because the budget
                # is intact.  The refusal has to outlive the lease.
                self.store.set_blocked(f"block/{message['id']}", child_id, True)
            except NotFound as exc:
                self._ack(child_id, message["id"], ok=False, error=str(exc))
                return
            self._ack(child_id, message["id"], ok=True)
            self._publish_state(child_id)
        elif kind == wire.UNBLOCK:
            try:
                self.store.set_blocked(message["id"], child_id, False)
            except StoreError as exc:
                self._ack(child_id, message["id"], ok=False, error=str(exc))
                return
            self._ack(child_id, message["id"], ok=True)
            self._publish_state(child_id)
            self._credit_hint(child_id, message["id"], 0, resumed=True)
        else:  # pragma: no cover - decode already restricts the set
            self._ack(child_id, message["id"], ok=False, error="unknown command")

    def _web_adjusted(self, raw, result):
        """Push a post-commit hint to authorised devices, never a free lease."""
        child = result["child_id"]
        seconds = result.get("seconds", 0)
        resumed = result.get("web_event") in ("resume", "unlimited", "limited")
        self._publish_state(child)
        if result.get("schedule_changed"):
            schedule = accounts.scheduled_pause(self.store, child)
            for lease in self.store.open_leases(child):
                self._pause_notice(child, lease.device_id, lease.lease_id, schedule, raw["operation"])
            return
        if result.get("pending"):
            self._advance_adjustment(child)
            return
        if seconds <= 0 and not resumed:
            return
        self._credit_hint(child, raw["operation"], max(0, seconds), resumed,
                          mode_changed=result.get("web_event") in ("unlimited", "limited"))

    def _request_return(self, pending, lease):
        message = wire.message(
            wire.RETURN_LEASE, pending["operation_id"] + "/" + lease.lease_id,
            operation=pending["operation_id"], lease=lease.lease_id,
            session=lease.session, action=pending["action"],
        )
        self.broker.publish(wire.topic_down(lease.child_id, lease.device_id),
                            wire.encode(message), retain=False)

    def _control_done(self, child, operation, *, device=None):
        message = wire.message(
            wire.CONTROL_DONE, "done/" + operation, operation=operation,
            blocked=self.store.is_blocked(child),
            left_s=max(0, self.store.left(child, self.clock.boottime())),
        )
        devices = ([device] if device is not None else
                   [row["device_id"] for row in self.store._conn.execute(
                       "SELECT device_id FROM device_children WHERE child_id = ?", (child,))])
        for device_id in devices:
            self.broker.publish(wire.topic_down(child, device_id),
                                wire.encode(message), retain=False)

    def _advance_adjustment(self, child):
        pending = self.store.pending_adjustment(child)
        if pending is None:
            return
        leases = self.store.open_leases(child)
        if leases:
            for lease in leases:
                self._request_return(pending, lease)
            return
        result = accounts.finish_adjustment(self.store, child)
        if result is not None:
            self._publish_state(child)
            self._control_done(child, result["operation_id"])
            if result["action"] in ("unlimited", "limited"):
                self._credit_hint(child, result["operation_id"], 0, resumed=True, mode_changed=True)

    def _returned(self, child, device, message):
        operation, lease_id = message.get("operation"), message.get("lease")
        if not isinstance(operation, str) or not isinstance(lease_id, str):
            return
        try:
            used = wire.whole_seconds(message.get("used_s"), "used_s")
            lease = self.store.lease(lease_id)
        except (wire.WireError, NotFound):
            return
        if (lease.child_id, lease.device_id) != (child, device):
            return
        row = self.store._conn.execute(
            "SELECT * FROM live_adjustments WHERE operation_id = ? AND child_id = ?",
            (operation, child)).fetchone()
        if row is None:
            return
        if row["completed_at"] is not None:
            # Lost completion message: answer retries without touching leases.
            self._control_done(child, operation, device=device)
            return
        # A delayed ACK must not settle a grant created after the request.
        # The pending barrier prohibits new grants until it is finished.
        if lease.state == "open":
            if self.store.is_metered(lease_id):
                self._request_return(row, lease)
                return
            if lease.remaining(self.clock.boottime()) <= 0:
                self.keeper.give_up(lease_id)
            else:
                self.keeper.report_used(lease_id, used)
        self._advance_adjustment(child)

    def _credit_hint(self, child, operation, seconds, resumed=False, mode_changed=False):
        now = self.clock.boottime()
        payload = wire.encode(wire.message(
            wire.CREDIT_CHANGED, "credit/" + operation,
            credited_s=seconds, left_s=max(0, self.store.left(child, now)),
            blocked=self.store.is_blocked(child), resumed=resumed,
            unlimited=self.store.is_unlimited(child),
            **({"mode_changed": True} if mode_changed else {}),
        ))
        devices = self.store._conn.execute(
            "SELECT device_id FROM device_children WHERE child_id = ?", (child,)
        ).fetchall()
        for row in devices:
            self.broker.publish(wire.topic_down(child, row["device_id"]),
                                payload, retain=False)

    # -- what home sees ----------------------------------------------------

    def _ack(self, child_id: str, operation_id: str, *, ok: bool, error: str = "") -> None:
        payload: dict[str, Any] = {"ok": ok}
        if error:
            payload["error"] = error
        self.broker.publish(
            wire.topic_ack(child_id),
            wire.encode(wire.message(wire.ACK, operation_id, **payload)),
        )

    def _publish_state(self, child_id: str) -> None:
        """Publish the retained view of one child's account.

        Retained, because a parent's interface that restarts must learn the
        current state without waiting for something to happen.  Wall-clock time
        appears here for humans only; it decides nothing.
        """
        try:
            balance = self.store.balance(child_id)
            leases = self.store.open_leases(child_id)
            now = self.clock.boottime()
            pending = self.store.pending_adjustment(child_id)
            active = None
            if leases:
                lease = leases[0]
                active = {
                    "device": lease.device_id,
                    "remaining_s": max(0.0, lease.deadline_boottime - now),
                    "reserved_s": float(lease.reserved_seconds),
                }
            payload = wire.message(
                wire.STATE,
                f"state/{child_id}/{now:.0f}",
                child=child_id,
                credited_s=float(balance.credited),
                reserved_s=float(balance.reserved),
                available_s=float(balance.available),
                chunk_s=float(self.store.policy(child_id, self.keeper.ttl)),
                blocked=self.store.is_blocked(child_id),
                unlimited=self.store.is_unlimited(child_id),
                pending_action=pending["action"] if pending else None,
                lease=active,
                updated_at=self.clock.realtime(),
            )
        except NotFound:
            # A device announcing itself with a name the server does not know
            # is a configuration error, not a reason to raise in a message loop.
            log.info("no such child %r, no state published", child_id)
            return
        self.broker.publish(wire.topic_state(child_id), wire.encode(payload), retain=True)
