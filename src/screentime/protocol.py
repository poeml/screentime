"""``screentime.protocol`` – the lease handshake between client and server.

DESIGN §5, the part that has to survive reality: a client that disappears, a
server that restarts, a machine that suspends mid-session.  The bookkeeping
underneath is in :mod:`screentime.store`; this module is the state machine on
top of it and the only place that decides what a lease *means*.

Time is injected.  Everything here takes a :class:`Clock`, so the same code
runs against a real ``CLOCK_BOOTTIME`` and against a clock a test can move by
an hour in one call.  §5 asks for exactly that, and it is the only way to test
suspend without suspending anything.

Three rules follow from §4 and §5 and are not negotiable here:

*Renewing reserves.*  A renewal adds seconds to the lease's reservation, not
just to its deadline.  Extending time alone would let a client consume twice
what it holds, and the difference between "allowed" and "spent" would become
a matter of when you looked.

*Timeout is not a refund.*  A lease whose deadline passed without a renewal is
charged in full.  Pulling the plug must never be cheaper than staying
connected, otherwise the cheapest way to play is to disable the network.

*Restarting costs what it owes.*  A client that crashes leaves its reservation
bound until the deadline passes.  The new session cannot reserve that time
again, because the old one may well have spent it.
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
import math
from typing import Any, Protocol

from .store import (
    InsufficientFunds,
    Lease,
    LeaseConflict,
    NotAuthorised,
    Store,
    StoreError,
)

#: The smallest block a parent can grant, in seconds — see ADR 0004.
#:
#: Five minutes is the unit of the whole policy: a grant length must be a
#: multiple of it.  Anything finer is a number nobody sets, and anything
#: coarser makes "ten more minutes" impossible to express.
GRANULARITY_SECONDS = 300

#: The default length of one lease, in seconds — see ADR 0003 and ADR 0004.
#:
#: This is the fallback when a parent has not chosen a length; the length of
#: an individual grant is theirs to set, in blocks of five minutes.  The
#: number is not a heartbeat interval: it is the size of an authorisation, and
#: it is how long a session survives without a network.
#:
#: This is not a heartbeat interval, it is the size of an authorisation.  A
#: lease that is still valid is used even with no network at all (the child on
#: a train, a captive portal at a friend's house), so the chunk has to be long
#: enough to cover a journey and short enough that losing the network is never
#: a way to buy time.  Fifteen minutes is long enough for a train ride and
#: short enough to notice.
#:
#: §5 proposed 60 s and called it a guess.  With 60 s every wifi hiccup ended a
#: session, which is only defensible on a wired LAN: the probe's measurements
#: on a train said 15 minutes, not one.  The probe still measures how long a
#: lock actually takes to arrive; that number belongs to the warning
#: threshold, not to the size of a chunk.
TTL_SECONDS = 900

#: Renew once less than this much of the lease is left.  A third of the lease
#: leaves room for two failed attempts before the deadline: one lost packet
#: must not end a session, and three in a row is not a lost packet.
RENEW_FRACTION = 1.0 / 3.0


class Clock(Protocol):
    """The two readings a lease needs, and nothing else."""

    def boottime(self) -> float:
        """Seconds since boot, *including* time spent suspended.

        This is the only correct clock for lease deadlines.  ``MONOTONIC``
        stops while the machine sleeps, so a session suspended for an hour
        would come back with its deadline untouched — an hour of screen time
        for free.  ``REALTIME`` can be moved by the user, or by NTP, and a
        deadline that moves backwards is a deadline that never arrives.
        """

    def realtime(self) -> str:
        """The wall clock as an ISO 8601 string, for the ledger's ``recorded_at``."""


class LeaseLapsed(StoreError):
    """The lease's deadline passed before the client renewed it."""


@dataclass(frozen=True)
class KeepAlive:
    """The answer to one heartbeat, and what the client should do with it."""

    #: ``granted`` a new lease, ``renewed`` an existing one, ``continued``
    #: nothing to do yet, or ``lock`` – funds are gone, end the session.
    action: str
    lease_id: str | None
    reserved_seconds: int
    deadline_boottime: float
    remaining_seconds: float
    #: One block, as this lease knows it.  The client's renew threshold is a
    #: fraction of this number, so it must come from the lease, not from the
    #: policy as it stands now -- a changed policy mid-session would leave
    #: client and server renewing on different schedules.
    chunk_seconds: float = 0.0
    reason: str | None = None

    @property
    def should_lock(self) -> bool:
        return self.action == "lock"


class LeaseKeeper:
    """The server half of §5: hand out leases, extend them, and close them.

    One object serves many children; it keeps no per-child state of its own.
    Everything that matters is in the database, so a restart of this process
    (or of the whole machine) loses nothing but the in-memory convenience of
    knowing which lease belongs to whom — and that is a query.
    """

    def __init__(
        self,
        store: Store,
        clock: Clock,
        ttl: int = TTL_SECONDS,
        renew_fraction: float = RENEW_FRACTION,
    ) -> None:
        if ttl < GRANULARITY_SECONDS or ttl % GRANULARITY_SECONDS:
            raise ValueError(
                f"ttl must be a multiple of {GRANULARITY_SECONDS}s "
                f"({GRANULARITY_SECONDS // 60}-minute blocks), not {ttl}"
            )
        if not 0 < renew_fraction < 1:
            raise ValueError("renew_fraction must be between 0 and 1")
        self.store = store
        self.clock = clock
        self.ttl = ttl
        self.renew_fraction = renew_fraction

    # -- the heartbeat -----------------------------------------------------

    def keep_alive(
        self,
        operation_id: str,
        child_id: str,
        device_id: str,
        session: str | None = None,
        metered: bool = False,
    ) -> KeepAlive:
        """Grant, extend or refuse, for one heartbeat from one session.

        The client asks for time and names no length.  How much arrives in one
        block is the parent's policy, read from the store (ADR 0005); a child's
        machine that could ask for two hours would be setting its own budget.
        A renewal continues at the length of the lease it extends, so a
        two-hour journey keeps renewing two hours and a five-minute block does
        not silently become fifteen.

        ``operation_id`` identifies the *request*, not the lease: it is the
        client's retry token for the granting half.  Renewals build their own
        deterministic ids, so a heartbeat repeated after a lost reply cannot
        reserve twice.
        """
        # Check the pairing even when a lease exists or an operation is replayed.
        # Revocation must not free a still usable offline reservation.
        self.store._require_child(child_id)
        if not self.store._conn.execute(
                "SELECT 1 FROM device_children WHERE child_id = ? AND device_id = ?",
                (child_id, device_id)).fetchone():
            raise NotAuthorised(f"{child_id} may not use {device_id}")
        if self.store.pending_adjustment(child_id) or self.store.is_blocked(child_id):
            raise NotAuthorised(f"{child_id} is blocked or has a pending adjustment")
        now = self.clock.boottime()
        wall = self.clock.realtime()
        self.store.refill_due(wall, now)
        horizon = self.store.downtime_remaining(child_id, wall)
        if horizon is not None and horizon < 1:
            return KeepAlive("lock", None, 0, now, 0.0, reason="downtime")
        limit = now + horizon if horizon is not None else None
        lease = self._open_lease(child_id, device_id, session)

        if lease is None:
            return self._grant(
                operation_id,
                child_id,
                device_id,
                session,
                now,
                self._length_for(child_id),
                metered=metered,
                limit=limit,
            )

        remaining = lease.deadline_boottime - now
        if remaining <= 0:
            raise LeaseLapsed(
                f"lease {lease.lease_id} lapsed {-remaining:.0f}s ago; "
                f"settle it and start a new session"
            )
        # The lease's own block, not the current default: a two-hour grant
        # renews as two hours even if the policy changed meanwhile, and the
        # client's own threshold is a fraction of the same number.  Comparing
        # against different lengths leaves a band where the client asks and
        # the server answers "continued" forever.
        block = lease.chunk_seconds or self.ttl
        if limit is not None and lease.deadline_boottime > limit + 1:
            # The authority clock moved forward after issuing the grant.
            return KeepAlive("lock", None, 0, now, 0.0, reason="downtime")
        if remaining > block * self.renew_fraction:
            return KeepAlive(
                action="continued",
                lease_id=lease.lease_id,
                reserved_seconds=lease.reserved_seconds,
                deadline_boottime=lease.deadline_boottime,
                remaining_seconds=remaining,
                chunk_seconds=block,
                reason="downtime" if limit is not None and limit - lease.deadline_boottime < 1 else None,
            )
        return self._renew(lease, now, limit)

    def _grant(
        self,
        operation_id: str,
        child_id: str,
        device_id: str,
        session: str | None,
        now: float,
        length: int | None = None,
        metered: bool = False,
        limit: float | None = None,
    ) -> KeepAlive:
        length = self.ttl if length is None else length
        if self.store.is_unlimited(child_id):
            length = min(length, 300)  # bound offline free permission independently of paid policy
        chunk = self._chunk(child_id, length)
        capped = limit is not None and limit - now <= chunk
        if limit is not None:
            chunk = min(chunk, max(0, math.floor(limit - now)))
        if chunk == 0:
            return KeepAlive("lock", None, 0, now, 0.0)

        lease_id = self._free_lease_id(child_id, device_id)
        try:
            self.store.grant_lease(
                operation_id=operation_id,
                lease_id=lease_id,
                child_id=child_id,
                device_id=device_id,
                session=session,
                seconds=chunk,
                deadline_boottime=now + chunk,
                opened_at=self.clock.realtime(),
                chunk_seconds=length,
                opened_boottime=now,
                metered=metered,
            )
        except (InsufficientFunds, LeaseConflict):
            # Neither is an error.  No funds is the normal end of a day's
            # budget; a conflict means another session of this child is still
            # running, and a second live session is exactly one too many.  The
            # client is told to lock, and nothing is reserved.
            return KeepAlive("lock", None, 0, now, 0.0)
        return KeepAlive(
            action="granted",
            lease_id=lease_id,
            reserved_seconds=chunk,
            deadline_boottime=now + chunk,
            remaining_seconds=float(chunk),
            chunk_seconds=float(chunk),
            reason="downtime" if capped else None,
        )

    def _length_for(self, child_id: str) -> int:
        """The parent's grant length for this child, checked against the block."""
        length = self.store.policy(child_id, self.ttl)
        if length < GRANULARITY_SECONDS or length % GRANULARITY_SECONDS:
            raise ValueError(
                f"a grant must be a whole number of {GRANULARITY_SECONDS // 60}-"
                f"minute blocks, but the policy for {child_id} says {length}s"
            )
        return length

    def _chunk(self, child_id: str, length: int | None = None) -> int:
        """How much to grant now: a whole lease, or what is left of the budget.

        Whole seconds only.  The last chunk of a budget is shorter than the
        rest, and it has to be: refusing the tail of a balance because it does
        not fill a whole chunk would strand time the child was given.  Zero
        means the budget is spent, and zero is answered with a lock.
        """
        length = self.ttl if length is None else length
        if self.store.is_unlimited(child_id):
            return min(length, 300)
        return max(0, min(length, self.store.balance(child_id).available))

    def _free_lease_id(self, child_id: str, device_id: str) -> str:
        """A readable, unique lease id: child@device/timestamp, and a counter if needed."""
        base = f"{child_id}@{device_id}/{self.clock.realtime()}"
        candidate, suffix = base, 2
        while True:
            row = self.store._conn.execute(  # noqa: SLF001 - same package, one fact
                "SELECT 1 FROM leases WHERE lease_id = ?", (candidate,)
            ).fetchone()
            if row is None:
                return candidate
            candidate = f"{base}~{suffix}"
            suffix += 1

    def _renew(self, lease: Lease, now: float, limit: float | None = None) -> KeepAlive:
        # The lease's own length, not the current default: a grant that was two
        # hours long renews as two hours even if the policy changed meanwhile.
        block = lease.chunk_seconds or self.ttl
        chunk = self._chunk(lease.child_id, lease.chunk_seconds)
        capped = limit is not None and limit - lease.deadline_boottime <= chunk
        if limit is not None:
            chunk = min(chunk, max(0, math.floor(limit - lease.deadline_boottime)))
        if chunk == 0:
            # Nothing left to authorise.  The current chunk runs out on its own;
            # saying lock now is what tells the client to warn and stand by.
            return KeepAlive(
                action="lock",
                lease_id=lease.lease_id,
                reserved_seconds=lease.reserved_seconds,
                deadline_boottime=lease.deadline_boottime,
                remaining_seconds=lease.deadline_boottime - now,
                chunk_seconds=block,
                reason="downtime" if capped else None,
            )
        deadline = lease.deadline_boottime + chunk
        operation_id = f"{lease.lease_id}/renew/{deadline:.0f}"
        try:
            result = self.store.renew_lease(
                operation_id=operation_id,
                lease_id=lease.lease_id,
                seconds=chunk,
                deadline_boottime=deadline,
            )
        except InsufficientFunds:
            return KeepAlive(
                action="lock",
                lease_id=lease.lease_id,
                reserved_seconds=lease.reserved_seconds,
                deadline_boottime=lease.deadline_boottime,
                remaining_seconds=lease.deadline_boottime - now,
                chunk_seconds=block,
            )
        return KeepAlive(
            action="renewed",
            lease_id=lease.lease_id,
            reserved_seconds=result["reserved_seconds"],
            deadline_boottime=deadline,
            remaining_seconds=deadline - now,
            chunk_seconds=float(block),
            reason="downtime" if capped else None,
        )

    # -- ending a session --------------------------------------------------

    def report_used(self, lease_id: str, used_seconds: int) -> dict[str, Any]:
        """Close a session cleanly: book what was used, release the rest.

        ``used_seconds`` is what the client says it consumed.  It is clamped to
        the reservation by the store, so a client cannot talk itself into more
        time than it holds.
        """
        used = max(0, int(used_seconds))
        # The lease's own remaining time is the server-side floor on what was
        # spent: everything granted that is not still granted was used.  This
        # is what makes a clean goodbye after several renewals settle honestly
        # even if the client's counter was lost on the way.
        try:
            lease = self.store.lease(lease_id)
            remaining = max(0.0, lease.deadline_boottime - self.clock.boottime())
        except NotFound:
            remaining = None
        return self.store.settle_lease(
            operation_id=f"{lease_id}/settle/{used}",
            lease_id=lease_id,
            used_seconds=used,
            recorded_at=self.clock.realtime(),
            remaining_seconds=remaining,
        )

    def give_up(self, lease_id: str) -> dict[str, Any]:
        """Close a lease whose consumption is unknown, charging all of it.

        Used when a client vanished, when a lease lapsed, and when a session is
        revoked.  §5: the conservative figure is the only one that cannot be
        gamed by disconnecting.
        """
        return self.store.charge_unclear(
            operation_id=f"{lease_id}/unclear",
            lease_id=lease_id,
            recorded_at=self.clock.realtime(),
        )

    def revoke(self, child_id: str, reason: str = "revoked") -> list[dict[str, Any]]:
        """End every open session of a child and charge it in full.

        A block that only refuses *new* leases would leave a child running
        until its current lease expired — up to a minute of screen time after
        the parent pressed the button, and a minute is long enough to notice.
        """
        results = []
        for lease in self.store.open_leases(child_id):
            results.append(self.give_up(lease.lease_id))
        return results

    # -- the sweeper -------------------------------------------------------

    def sweep(self) -> list[dict[str, Any]]:
        """Charge leases whose deadline passed without a renewal.

        Called periodically, and once at startup.  Idempotent by construction:
        a lease is settled exactly once, so a second sweep finds nothing.
        """
        results = []
        for lease in self.store.expired(self.clock.boottime()):
            results.append(self.give_up(lease.lease_id))
        self.store.refill_due(self.clock.realtime(), self.clock.boottime())
        return results

    def recover(self) -> list[dict[str, Any]]:
        """What to do after this process starts: charge what lapsed, keep the rest.

        A server restart is not a session end.  Leases still inside their
        deadline stay open and the clients keep renewing them; only what is
        already past its deadline is settled here.
        """
        return self.sweep()

    # -- queries -----------------------------------------------------------

    def session_state(self, child_id: str, device_id: str) -> dict[str, Any]:
        """A snapshot for a client that wants to know where it stands."""
        lease = self._open_lease(child_id, device_id, None)
        now = self.clock.boottime()
        balance = self.store.balance(child_id)
        return {
            "lease_id": lease.lease_id if lease else None,
            "remaining_seconds": max(0.0, lease.deadline_boottime - now) if lease else 0.0,
            "available_seconds": balance.available,
        }

    def _open_lease(
        self, child_id: str, device_id: str, session: str | None
    ) -> Lease | None:
        for lease in self.store.open_leases(child_id):
            if lease.device_id != device_id:
                continue
            # ``session`` is advisory: a client that reconnects with the same
            # session id picks up its lease, and one that forgets it is not
            # punished by being refused its own reservation.
            if session is not None and lease.session not in (None, session):
                continue
            return lease
        return None
