"""``screentime.store`` – the time account.

DESIGN §4 and §5: screen time is a rolling ledger plus short-lived leases
that reserve seconds before they are spent.  This module is the whole of that
bookkeeping and nothing else.  It has no MQTT, no logind, no clock of its own:
time and identity arrive as arguments, which is what makes it testable.

Three rules shape everything here.

*Seconds are integers.*  No float ever reaches the database.  A budget that
drifts by rounding is a budget that gets argued about.

*The balance is derived, never stored.*  ``available = usage carry + sum(ledger) -
unbooked union of open reservations``.  A stored balance would be a second source of truth
for the same number, and the two would eventually disagree.

*Every operation is idempotent.*  Each mutation carries a caller-chosen
operation id.  Repeating it returns the first result instead of applying a
second time, and reusing an id for different arguments is an error rather than
a silent overwrite.  §5 requires this: retries over an unreliable link are
normal, duplicate billing is not.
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

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from zoneinfo import ZoneInfo
from typing import Any, Callable, Iterable

USAGE_RETENTION = timedelta(days=30)
SCHEMA_VERSION = 15

# Lease states.  A lease is ``open`` while its seconds are reserved, and
# ``settled`` once the consumed amount has been booked.  There is no
# intermediate state a crash could leave behind: either the settlement
# transaction committed or it did not.
LEASE_OPEN = "open"
LEASE_SETTLED = "settled"

MIGRATIONS: list[str] = [
    # 1
    """
    CREATE TABLE children (
        child_id      TEXT PRIMARY KEY,
        display_name  TEXT NOT NULL,
        blocked       INTEGER NOT NULL DEFAULT 0 CHECK (blocked IN (0, 1)),
        rule_version  INTEGER NOT NULL DEFAULT 1
    );

    CREATE TABLE devices (
        device_id     TEXT PRIMARY KEY,
        display_name  TEXT NOT NULL
    );

    CREATE TABLE device_children (
        device_id  TEXT NOT NULL REFERENCES devices ON DELETE CASCADE,
        child_id   TEXT NOT NULL REFERENCES children ON DELETE CASCADE,
        PRIMARY KEY (device_id, child_id)
    );

    CREATE TABLE ledger (
        entry_id     TEXT PRIMARY KEY,
        child_id     TEXT NOT NULL REFERENCES children,
        seconds      INTEGER NOT NULL CHECK (seconds <> 0),
        reason       TEXT NOT NULL,
        recorded_at  TEXT NOT NULL,
        lease_id     TEXT
    );
    CREATE INDEX ledger_by_child ON ledger (child_id);

    -- The ledger is history.  Corrections are new rows, never edits.
    CREATE TRIGGER ledger_no_update BEFORE UPDATE ON ledger
    BEGIN SELECT RAISE(ABORT, 'ledger is append-only'); END;
    CREATE TRIGGER ledger_no_delete BEFORE DELETE ON ledger
    BEGIN SELECT RAISE(ABORT, 'ledger is append-only'); END;

    CREATE TABLE leases (
        lease_id          TEXT PRIMARY KEY,
        child_id          TEXT NOT NULL REFERENCES children,
        device_id         TEXT NOT NULL REFERENCES devices,
        session           TEXT,
        reserved_seconds  INTEGER NOT NULL CHECK (reserved_seconds > 0),
        deadline_boottime REAL NOT NULL,
        state             TEXT NOT NULL CHECK (state IN ('open', 'settled')),
        opened_at         TEXT NOT NULL,
        settled_seconds   INTEGER
    );
    CREATE INDEX leases_open ON leases (child_id, state);

    CREATE TABLE commands (
        operation_id  TEXT PRIMARY KEY,
        fingerprint   TEXT NOT NULL,
        result        TEXT NOT NULL
    );
    """,
    # 2
    """
    -- The length a parent granted, as opposed to the seconds actually
    -- reserved: the last grant of a budget may be shorter than its block.
    -- Renewal continues with the same length, so a two-hour journey keeps
    -- renewing two hours and not whatever a global default happens to be.
    ALTER TABLE leases ADD COLUMN chunk_seconds INTEGER NOT NULL DEFAULT 900;
    """,
    # 3
    """
    -- How long one grant is, per child.  ADR 0005: the client never names a
    -- length; it asks for time and the parent's policy answers how much of it
    -- arrives in one block.  Kept here rather than in a config file because it
    -- is per child, and because a value a child's machine could edit would not
    -- be a policy.
    CREATE TABLE policy (
        child_id       TEXT PRIMARY KEY REFERENCES children ON DELETE CASCADE,
        chunk_seconds  INTEGER NOT NULL CHECK (chunk_seconds > 0)
    );
    """,
    # 4
    """
    -- When the block began, on CLOCK_BOOTTIME.  ``deadline_boottime`` alone
    -- cannot say how much of a running block is already gone, and without that
    -- a parent's "available" only moves in 15-minute steps -- it looks frozen.
    -- Backfilled for existing rows from the invariant that a reservation
    -- covers its whole window, which is what they were written under.
    ALTER TABLE leases ADD COLUMN opened_boottime REAL;
    UPDATE leases SET opened_boottime = deadline_boottime - reserved_seconds
        WHERE opened_boottime IS NULL;
    """,
    # 5: durable barrier while a parent withdraws existing grants.
    """
    CREATE TABLE live_adjustments (
        operation_id TEXT PRIMARY KEY,
        child_id TEXT NOT NULL REFERENCES children,
        action TEXT NOT NULL,
        requested_at TEXT NOT NULL,
        completed_at TEXT,
        applied_seconds INTEGER
    );
    CREATE UNIQUE INDEX live_adjustment_pending
        ON live_adjustments(child_id) WHERE completed_at IS NULL;
    """,
    # 6: only grants negotiated with a durable root meter may be reconciled.
    """
    CREATE TABLE metered_leases (
        lease_id TEXT PRIMARY KEY REFERENCES leases(lease_id),
        refund_allowed INTEGER NOT NULL DEFAULT 1 CHECK (refund_allowed IN (0,1)),
        final_used INTEGER CHECK (final_used >= 0)
    );
    """,
    # 7: an explicit account mode, and immutable accounting class per lease.
    """
    ALTER TABLE children ADD COLUMN unlimited INTEGER NOT NULL DEFAULT 0 CHECK (unlimited IN (0,1));
    ALTER TABLE leases ADD COLUMN free_usage INTEGER NOT NULL DEFAULT 0 CHECK (free_usage IN (0,1));
    """,
    # 8: retired identities must never receive new grants.
    """
    ALTER TABLE children ADD COLUMN retired INTEGER NOT NULL DEFAULT 0 CHECK (retired IN (0,1));
    """,
    # 9: optional daily minimum, with a durable local-day watermark.
    """
    CREATE TABLE daily_refill (
        child_id TEXT PRIMARY KEY REFERENCES children ON DELETE CASCADE,
        target_seconds INTEGER NOT NULL CHECK (target_seconds >= 0),
        timezone TEXT NOT NULL,
        last_day TEXT
    );
    """,
    # 10: optional daily downtime, independent of balance and usage mode.
    """
    CREATE TABLE downtime (
        child_id TEXT PRIMARY KEY REFERENCES children ON DELETE CASCADE,
        start_minute INTEGER NOT NULL CHECK (start_minute BETWEEN 0 AND 1439),
        end_minute INTEGER NOT NULL CHECK (end_minute BETWEEN 0 AND 1439),
        timezone TEXT NOT NULL,
        CHECK (start_minute <> end_minute)
    );
    """,
    # 11: disabled schedules retain their settings; existing rows are active.
    """
    ALTER TABLE downtime ADD COLUMN enabled INTEGER NOT NULL DEFAULT 1
        CHECK (enabled IN (0, 1));
    """,
    # 12: old zero-cost grants have no ledger timestamps.
    """
    ALTER TABLE leases ADD COLUMN settled_at TEXT;
    CREATE INDEX ledger_lease ON ledger(lease_id);
    UPDATE leases SET settled_at=COALESCE(
        (SELECT recorded_at FROM ledger WHERE ledger.lease_id=leases.lease_id
         ORDER BY julianday(recorded_at) DESC LIMIT 1), opened_at)
        WHERE state='settled';
    CREATE TABLE usage_carry(child_id TEXT PRIMARY KEY REFERENCES children, seconds INTEGER NOT NULL);
    CREATE TABLE spent_requests(digest BLOB PRIMARY KEY) WITHOUT ROWID;
    """,
    # One row per installation. No child, session or time of day.
    """
    CREATE TABLE IF NOT EXISTS device_status (
        device_id TEXT PRIMARY KEY REFERENCES devices ON DELETE CASCADE,
        contact_day TEXT NOT NULL, client_version TEXT
    );
    CREATE TRIGGER IF NOT EXISTS forget_unpaired_device AFTER DELETE ON device_children
    WHEN NOT EXISTS (SELECT 1 FROM device_children WHERE device_id=OLD.device_id)
    BEGIN DELETE FROM device_status WHERE device_id=OLD.device_id; END;
    """,
    # Existing grants keep their original accounting until they close.
    """
    CREATE TABLE IF NOT EXISTS trusted_meters (
        device_id TEXT NOT NULL, child_id TEXT NOT NULL,
        PRIMARY KEY(device_id, child_id),
        FOREIGN KEY(device_id, child_id) REFERENCES device_children ON DELETE CASCADE
    );
    -- Preserve the existing trust policy on upgrade. New manual grants opt in.
    INSERT OR IGNORE INTO trusted_meters SELECT device_id, child_id FROM device_children;
    CREATE TABLE IF NOT EXISTS usage_windows (
        lease_id TEXT PRIMARY KEY REFERENCES leases ON DELETE CASCADE,
        boot TEXT NOT NULL,
        shared INTEGER NOT NULL DEFAULT 0,
        provisional INTEGER NOT NULL DEFAULT 0,
        covered TEXT NOT NULL DEFAULT '[]'
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS scheduled_pauses (
        child_id TEXT PRIMARY KEY REFERENCES children ON DELETE CASCADE,
        operation_id TEXT UNIQUE NOT NULL, boot TEXT NOT NULL,
        deadline REAL NOT NULL, wall_deadline REAL NOT NULL
    );
    CREATE INDEX IF NOT EXISTS scheduled_pauses_due ON scheduled_pauses(deadline);
    """
]


def merged(windows):
    """Union of half-open intervals on one clock."""
    end = None
    for a, b in sorted(windows):
        if b <= a:
            continue
        if end is None or a > end:
            if end is not None:
                yield start, end
            start, end = a, b
        else:
            end = max(end, b)
    if end is not None:
        yield start, end


def span(windows):
    return sum(b - a for a, b in merged(windows))


class StoreError(Exception):
    """Base class for everything this module refuses to do."""


class NotFound(StoreError):
    """An object the caller named does not exist."""


class NotAuthorised(StoreError):
    """This child may not use this device, or is blocked."""


class InsufficientFunds(StoreError):
    """Not enough available seconds for the requested reservation."""


class LeaseConflict(StoreError):
    """The lease is in a state that does not allow this operation."""


class ReusedOperationId(StoreError):
    """An operation id was reused with different arguments."""


@dataclass(frozen=True)
class Balance:
    """What a child has, in seconds.

    ``credited`` is everything ever given, ``spent`` everything ever booked
    against it.  Both are totals, not net figures -- a single net number cannot
    answer "how much was given?", and reading one as if it were the other made
    ``screentime-admin show`` print a total that shrank with every block.

    ``available`` is what may still be reserved; ``reserved`` is bound by open
    leases and will either be spent or released when they settle.
    """

    child_id: str
    credited: int
    spent: int
    reserved: int

    @property
    def balance(self) -> int:
        """Given minus spent: what is left, ignoring running blocks."""
        return self.credited - self.spent

    @property
    def available(self) -> int:
        """What may still be reserved -- *not* what the child has left.

        A running block's seconds are reserved, so they are not available any
        more, even though they have not been used either.  For the figure a
        parent watches, see :meth:`Store.left`.
        """
        return self.balance - self.reserved


@dataclass(frozen=True)
class Lease:
    lease_id: str
    child_id: str
    device_id: str
    session: str | None
    reserved_seconds: int
    chunk_seconds: int
    deadline_boottime: float
    #: When the block began, on CLOCK_BOOTTIME; ``None`` only in a row written
    #: before schema 4 and never since touched.
    opened_boottime: float | None
    state: str
    opened_at: str
    settled_seconds: int | None
    free_usage: bool = False

    def elapsed(self, now: float) -> int:
        """Seconds of this block already gone, clamped to what it reserved."""
        if self.opened_boottime is None:
            return 0
        return int(max(0.0, min(now - self.opened_boottime, self.reserved_seconds)))

    def remaining(self, now: float) -> float:
        return max(0.0, self.deadline_boottime - now)


def _lease(row: sqlite3.Row) -> Lease:
    return Lease(
        lease_id=row["lease_id"],
        child_id=row["child_id"],
        device_id=row["device_id"],
        session=row["session"],
        reserved_seconds=row["reserved_seconds"],
        chunk_seconds=row["chunk_seconds"],
        deadline_boottime=row["deadline_boottime"],
        opened_boottime=row["opened_boottime"],
        state=row["state"],
        opened_at=row["opened_at"],
        settled_seconds=row["settled_seconds"],
        free_usage=bool(row["free_usage"]),
    )


class Store:
    """A connection to one ledger database.

    Every public mutating method is one transaction and is safe to retry with
    the same operation id.  Construct with a path, or with ``":memory:"``.
    """

    def __init__(self, path: str = ":memory:", busy_timeout: float = 10.0):
        from .clock import read_boot_id
        self.boot = read_boot_id()
        if self.boot == "unknown":
            # Never merge unrelated boots if procfs is unavailable.
            from uuid import uuid4
            self.boot = uuid4().hex
        self.path = path
        self._conn = sqlite3.connect(
            path, isolation_level=None, timeout=busy_timeout, check_same_thread=False
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA journal_mode = WAL" if path != ":memory:" else "PRAGMA journal_mode = MEMORY")
        self._conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout * 1000)}")

    # -- lifecycle ---------------------------------------------------------

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @property
    def schema_version(self) -> int:
        return int(self._conn.execute("PRAGMA user_version").fetchone()[0])

    def migrate(self) -> int:
        """Bring the database up to ``SCHEMA_VERSION``; return the version."""
        version = self.schema_version
        while version < SCHEMA_VERSION:
            self._begin()
            try:
                for statement in _statements(MIGRATIONS[version]):
                    self._conn.execute(statement)
                version += 1
                self._conn.execute(f"PRAGMA user_version = {version}")
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
        if version > SCHEMA_VERSION:
            raise StoreError(
                f"database is at schema {version}, this code only knows {SCHEMA_VERSION}"
            )
        return version

    # -- transaction plumbing ---------------------------------------------

    def _begin(self) -> None:
        # IMMEDIATE takes the write lock at BEGIN, so two writers cannot both
        # read a balance and then both reserve against it.
        self._conn.execute("BEGIN IMMEDIATE")

    def _mutate(
        self,
        operation_id: str,
        arguments: dict[str, Any],
        body: Callable[[], Any],
    ) -> Any:
        """Run ``body`` in one transaction, at most once per ``operation_id``."""
        fingerprint = json.dumps(arguments, sort_keys=True, default=str)
        self._begin()
        try:
            row = self._conn.execute(
                "SELECT fingerprint, result FROM commands WHERE operation_id = ?",
                (operation_id,),
            ).fetchone()
            if row is not None:
                if row["fingerprint"] != fingerprint:
                    raise ReusedOperationId(
                        f"operation id {operation_id!r} was already used for "
                        f"different arguments"
                    )
                self._conn.execute("ROLLBACK")
                return json.loads(row["result"])

            result = body()
            self._conn.execute(
                "INSERT INTO commands (operation_id, fingerprint, result) VALUES (?, ?, ?)",
                (operation_id, fingerprint, json.dumps(result, default=str)),
            )
            self._conn.execute("COMMIT")
            return result
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise

    # -- inventory ---------------------------------------------------------

    def add_child(
        self, operation_id: str, child_id: str, display_name: str
    ) -> dict[str, Any]:
        def body() -> dict[str, Any]:
            self._conn.execute(
                "INSERT INTO children (child_id, display_name) VALUES (?, ?)",
                (child_id, display_name),
            )
            return {"child_id": child_id}

        return self._mutate(operation_id, {"child": child_id, "name": display_name}, body)

    def add_device(
        self, operation_id: str, device_id: str, display_name: str
    ) -> dict[str, Any]:
        def body() -> dict[str, Any]:
            self._conn.execute(
                "INSERT INTO devices (device_id, display_name) VALUES (?, ?)",
                (device_id, display_name),
            )
            return {"device_id": device_id}

        return self._mutate(operation_id, {"device": device_id, "name": display_name}, body)

    def trusts_meter(self, child_id, device_id):
        return self._conn.execute(
            "SELECT 1 FROM trusted_meters WHERE child_id=? AND device_id=?",
            (child_id, device_id)).fetchone() is not None

    def authorise(self, operation_id: str, device_id: str, child_id: str, *, trusted_meter=False) -> dict[str, Any]:
        """Allow a child to use a device.  §3: the server checks this pairing."""

        def body() -> dict[str, Any]:
            if self.is_retired(child_id):
                raise NotAuthorised("Child retired")
            self._conn.execute(
                "INSERT INTO device_children (device_id, child_id) VALUES (?, ?)",
                (device_id, child_id),
            )
            if trusted_meter:
                self._conn.execute("INSERT INTO trusted_meters VALUES (?,?)", (device_id, child_id))
            return {"device_id": device_id, "child_id": child_id}

        return self._mutate(operation_id, {"device": device_id, "child": child_id,
                            **({"trusted_meter": True} if trusted_meter else {})}, body)

    def set_blocked(self, operation_id: str, child_id: str, blocked: bool) -> dict[str, Any]:
        """Parental switch: refuse new leases immediately (§5)."""

        def body() -> dict[str, Any]:
            self._require_child(child_id)
            if not blocked and self.is_retired(child_id):
                raise NotAuthorised("Child retired")
            self._conn.execute(
                "UPDATE children SET blocked = ? WHERE child_id = ?",
                (1 if blocked else 0, child_id),
            )
            return {"child_id": child_id, "blocked": blocked}

        return self._mutate(operation_id, {"child": child_id, "blocked": blocked}, body)

    # -- budget ------------------------------------------------------------

    def credit(
        self,
        operation_id: str,
        child_id: str,
        seconds: int,
        reason: str,
        recorded_at: str,
    ) -> dict[str, Any]:
        """Add time.  ``seconds`` may be negative for a correction, not a debit.

        Spending goes through leases, so a debit never looks like a credit.
        """
        if not isinstance(seconds, int) or isinstance(seconds, bool):
            raise StoreError("seconds must be an integer")
        if seconds == 0:
            raise StoreError("a ledger entry of zero seconds is meaningless")

        def body() -> dict[str, Any]:
            self._require_child(child_id)
            self._append_ledger(operation_id, child_id, seconds, reason, recorded_at, None)
            return {"entry_id": operation_id, "child_id": child_id, "seconds": seconds}

        return self._mutate(
            operation_id,
            {"child": child_id, "seconds": seconds, "reason": reason},
            body,
        )

    def record_contact(self, child, device, version, now):
        import re
        # The day follows the default family timezone. Never trust a client clock.
        day = datetime.fromisoformat(now).astimezone(ZoneInfo("Europe/Berlin")).date()
        if not isinstance(version, str) or not re.fullmatch(r"[0-9]{1,5}(?:[.][0-9]{1,5}){2}", version):
            version = None
        self._conn.execute("""
            INSERT INTO device_status(device_id,contact_day,client_version)
            SELECT device_id,?,? FROM device_children WHERE child_id=? AND device_id=?
            ON CONFLICT(device_id) DO UPDATE SET
                contact_day=excluded.contact_day, client_version=excluded.client_version
            WHERE contact_day<>excluded.contact_day OR client_version IS NOT excluded.client_version
        """, (day.isoformat(), version, child, device))

    def purge_usage(self, now: str) -> int:
        """Expire settled usage atomically. Keep manual parent transactions."""
        instant = datetime.fromisoformat(now)
        if instant.utcoffset() is None:
            raise StoreError("Retention requires a timezone")
        cutoff = (instant - USAGE_RETENTION).isoformat()
        db = self._conn
        self._begin()
        try:
            db.execute("DELETE FROM device_status WHERE contact_day < ?",
                       ((instant.astimezone(ZoneInfo("Europe/Berlin")).date() - timedelta(days=29)).isoformat(),))
            db.execute("CREATE TEMP TABLE expired(id TEXT PRIMARY KEY)")
            db.execute("""
                INSERT INTO expired SELECT lease_id FROM leases
                WHERE state='settled' AND julianday(settled_at) <= julianday(?)
            """, (cutoff,))
            count = db.execute("SELECT COUNT(*) FROM expired").fetchone()[0]
            db.execute("""CREATE TEMP TABLE obsolete AS
                SELECT entry_id, child_id, seconds FROM ledger
                WHERE lease_id IN expired OR
                  (lease_id IS NULL AND entry_id LIKE 'daily-refill/%'
                   AND reason='daily refill' AND julianday(recorded_at)<=julianday(?))
            """, (cutoff,))
            if count or db.execute("SELECT 1 FROM obsolete LIMIT 1").fetchone():
                if self.booking_problems():
                    raise StoreError("Refusing to compact inconsistent usage")
                db.execute("""
                    INSERT INTO usage_carry(child_id, seconds)
                    SELECT child_id, SUM(seconds) FROM obsolete GROUP BY child_id
                    ON CONFLICT(child_id) DO UPDATE SET seconds=seconds+excluded.seconds
                """)
                # Only a digest of grant request IDs survives to reject replays.
                grants = db.execute("""
                    SELECT operation_id FROM commands
                    WHERE json_extract(result,'$.lease_id') IN expired
                      AND json_type(fingerprint,'$.device') IS NOT NULL
                      AND json_type(fingerprint,'$.seconds') IS NOT NULL
                """).fetchall()
                db.executemany("INSERT OR IGNORE INTO spent_requests VALUES (?)",
                               [(sha256(r[0].encode()).digest(),) for r in grants])
                db.execute("DELETE FROM commands WHERE json_extract(result,'$.lease_id') IN expired")
                # Preserve only the overlap with a surviving grant. Otherwise
                # a later final could refund time already in the carry.
                for row in db.execute("""
                    SELECT l.*, w.boot, w.covered FROM leases l
                    JOIN usage_windows w USING(lease_id)
                    LEFT JOIN metered_leases m USING(lease_id)
                    WHERE l.lease_id NOT IN expired AND (l.state='open' OR
                        (w.provisional=1 AND m.final_used IS NULL AND m.refund_allowed=1))
                """).fetchall():
                    start = int(row["opened_boottime"])
                    end = start + row["reserved_seconds"]
                    old = list(map(tuple, json.loads(row["covered"])))
                    for a, n in db.execute("""
                        SELECT l.opened_boottime, l.settled_seconds FROM leases l
                        JOIN usage_windows w USING(lease_id) WHERE l.child_id=? AND w.boot=?
                        AND l.lease_id IN expired AND l.opened_boottime < ?
                        AND l.opened_boottime + l.settled_seconds > ?
                    """, (row["child_id"], row["boot"], end, start)):
                        old.append((max(start, int(a)), min(end, int(a)+n)))
                    if old:
                        db.execute("UPDATE usage_windows SET covered=? WHERE lease_id=?",
                                   (json.dumps(list(merged(old))), row["lease_id"]))
                db.execute("DELETE FROM metered_leases WHERE lease_id IN expired")
                # SQLite DDL is transactional. Other writers never see the gap.
                trigger = db.execute("SELECT sql FROM sqlite_master WHERE type='trigger' "
                                     "AND name='ledger_no_delete'").fetchone()[0]
                db.execute("DROP TRIGGER ledger_no_delete")
                db.execute("DELETE FROM ledger WHERE entry_id IN (SELECT entry_id FROM obsolete)")
                db.execute(trigger)
                db.execute("DELETE FROM leases WHERE lease_id IN expired")
            db.execute("DROP TABLE obsolete")
            db.execute("DROP TABLE expired")
            db.execute("COMMIT")
            return count
        except BaseException:
            db.execute("ROLLBACK")
            raise

    def _booked_windows(self, child, boot, start, end, exclude=None):
        # Only settled usage can reduce a debit. An open peer may still
        # return its entire grant. Never compare times across server boots.
        return [(int(a), int(a) + n) for a, n in self._conn.execute("""
            SELECT l.opened_boottime, l.settled_seconds FROM leases l
            JOIN usage_windows w USING(lease_id)
            WHERE l.child_id=? AND w.boot=? AND l.state='settled'
              AND l.lease_id IS NOT ? AND l.opened_boottime < ?
              AND l.opened_boottime + l.settled_seconds > ?
        """, (child, boot, exclude, end, start))]

    def _pending_seconds(self, child, now=None):
        """Unbooked part of all reservations (or elapsed prefixes)."""
        total = 0
        groups = {}
        for row in self._conn.execute("""
            SELECT l.*, w.boot, w.covered FROM leases l
            LEFT JOIN usage_windows w USING(lease_id)
            WHERE child_id=? AND state='open' AND free_usage=0
        """, (child,)):
            lease = _lease(row)
            n = lease.reserved_seconds if now is None else lease.elapsed(now)
            if row["boot"] is None:
                total += n
                continue
            start = int(lease.opened_boottime)
            windows, covered = groups.setdefault(row["boot"], ([], []))
            windows.append((start, start+n))
            covered.extend(map(tuple, json.loads(row["covered"])))
        for boot, (windows, covered) in groups.items():
            covered.extend(self._booked_windows(child, boot, min(a for a,b in windows),
                                                max(b for a,b in windows)))
            total += span(windows + covered) - span(covered)
        return total

    def _unique(self, lease, start_offset, end_offset):
        """Marginal debit on settlement or marginal credit on correction."""
        row = self._conn.execute("SELECT * FROM usage_windows WHERE lease_id=?",
                                 (lease.lease_id,)).fetchone()
        if row is None:
            return end_offset - start_offset
        start = int(lease.opened_boottime) + start_offset
        end = int(lease.opened_boottime) + end_offset
        covered = self._booked_windows(lease.child_id, row["boot"], start, end, lease.lease_id)
        covered.extend(map(tuple, json.loads(row["covered"])))
        return span(covered + [(start, end)]) - span(covered)

    def _settle(self, lease, used, entry, recorded_at, unclear=False):
        debit = self._unique(lease, 0, used)
        if debit:
            reason = f"lease {lease.lease_id}" + (" (unclear)" if unclear else "")
            self._append_ledger(entry, lease.child_id, -debit, reason, recorded_at, lease.lease_id)
        self._conn.execute("UPDATE usage_windows SET shared=?, provisional=? WHERE lease_id=?",
                           (used-debit, int(unclear), lease.lease_id))
        self._conn.execute(
            "UPDATE leases SET state=?, settled_seconds=?, settled_at=? WHERE lease_id=?",
            (LEASE_SETTLED, used, recorded_at, lease.lease_id))

    def grantable(self, child, start):
        """Existing coverage from start plus credit for extending its end."""
        end = self._conn.execute("""
            SELECT MAX(deadline_boottime) FROM leases JOIN usage_windows USING(lease_id)
            WHERE child_id=? AND state='open' AND free_usage=0 AND boot=?
        """, (child, self.boot)).fetchone()[0]
        covered = max(0, int(end) - int(start)) if end is not None else 0
        return self.balance(child).available + covered

    def balance(self, child_id: str) -> Balance:
        row = self._conn.execute(
            "SELECT COALESCE(SUM(CASE WHEN seconds > 0 AND lease_id IS NULL THEN seconds END), 0),"
            "       COALESCE(SUM(CASE WHEN seconds < 0 OR lease_id IS NOT NULL THEN -seconds END), 0)"
            "  FROM ledger WHERE child_id = ?",
            (child_id,),
        ).fetchone()
        credited = int(row[0])
        spent = int(row[1])
        carry = self._conn.execute("SELECT seconds FROM usage_carry WHERE child_id=?",
                                   (child_id,)).fetchone()
        if carry:
            credited += max(0, carry[0])
            spent += max(0, -carry[0])
        reserved = self._pending_seconds(child_id)
        return Balance(
            child_id=child_id, credited=credited, spent=spent, reserved=reserved
        )

    # -- policy ------------------------------------------------------------

    def set_policy(self, operation_id: str, child_id: str, chunk_seconds: int) -> dict[str, Any]:
        """Set the length of one grant for one child (ADR 0005).

        This is the parents' number.  It is deliberately not reachable from a
        heartbeat: a child's client asks for time, never for a length.
        """
        if not isinstance(chunk_seconds, int) or isinstance(chunk_seconds, bool):
            raise StoreError("chunk_seconds must be an integer")
        if chunk_seconds <= 0:
            raise StoreError("chunk_seconds must be positive")

        def body() -> dict[str, Any]:
            self._require_child(child_id)
            self._conn.execute(
                "INSERT INTO policy (child_id, chunk_seconds) VALUES (?, ?) "
                "ON CONFLICT (child_id) DO UPDATE SET chunk_seconds = excluded.chunk_seconds",
                (child_id, chunk_seconds),
            )
            return {"child_id": child_id, "chunk_seconds": chunk_seconds}

        return self._mutate(
            operation_id, {"child": child_id, "chunk_seconds": chunk_seconds}, body
        )

    def policy(self, child_id: str, default: int) -> int:
        """The grant length for this child, or ``default`` if none was set."""
        row = self._conn.execute(
            "SELECT chunk_seconds FROM policy WHERE child_id = ?", (child_id,)
        ).fetchone()
        return int(row["chunk_seconds"]) if row is not None else default

    def set_daily_refill(self, operation_id: str, child_id: str,
                         target_seconds: int, timezone: str = "Europe/Berlin") -> dict:
        """Zero disables refill; changes preserve the last processed day."""
        if type(target_seconds) is not int or target_seconds < 0:
            raise StoreError("Invalid daily refill target")
        ZoneInfo(timezone)
        def body():
            self._require_child(child_id)
            # Retain the watermark even when disabled, preventing a second
            # refill on the same day after re-enabling.
            self._conn.execute(
                "INSERT INTO daily_refill(child_id,target_seconds,timezone) VALUES (?,?,?) "
                "ON CONFLICT(child_id) DO UPDATE SET target_seconds=excluded.target_seconds,"
                "timezone=excluded.timezone",
                (child_id, target_seconds, timezone))
            return {"child_id": child_id, "target_seconds": target_seconds,
                    "timezone": timezone}
        return self._mutate(operation_id, {"daily_refill": child_id,
                            "target": target_seconds, "timezone": timezone}, body)

    def refill_due(self, recorded_at: str, now_boottime: float) -> None:
        """Top up once per local day; missed days do not accumulate."""
        instant = datetime.fromisoformat(recorded_at.replace("Z", "+00:00"))
        if instant.tzinfo is None:
            raise StoreError("Daily refill requires an offset-aware clock")
        query = ("SELECT r.* FROM daily_refill r JOIN children c USING(child_id) "
                 "WHERE r.target_seconds > 0 AND c.retired = 0")
        # No write lock on ordinary heartbeats. Re-read under lock when due.
        if not any(r["last_day"] is None or
                   instant.astimezone(ZoneInfo(r["timezone"])).date().isoformat() > r["last_day"]
                   for r in self._conn.execute(query)):
            return
        self._begin()
        try:
            rows = self._conn.execute(query).fetchall()
            for row in rows:
                child = row["child_id"]
                day = instant.astimezone(ZoneInfo(row["timezone"])).date().isoformat()
                if row["last_day"] is not None and day <= row["last_day"]:
                    continue
                if self.pending_adjustment(child):
                    continue
                # Count the remaining portion of open grants as existing
                # credit, rather than treating reserved time as already spent.
                seconds = max(0, row["target_seconds"] - self.left(child, now_boottime))
                if seconds:
                    self._append_ledger(f"daily-refill/{child}/{day}", child,
                                        seconds, "daily refill", recorded_at, None)
                self._conn.execute("UPDATE daily_refill SET last_day=? WHERE child_id=?",
                                   (day, child))
            self._conn.execute("COMMIT")
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise

    # -- leases ------------------------------------------------------------

    def downtime_settings(self, child_id: str):
        return self._conn.execute(
            "SELECT start_minute,end_minute,timezone,enabled FROM downtime WHERE child_id=?",
            (child_id,)).fetchone()

    def downtime(self, child_id: str):
        """Only active schedules affect permissions."""
        return self._conn.execute(
            "SELECT start_minute,end_minute,timezone FROM downtime WHERE child_id=? AND enabled=1",
            (child_id,)).fetchone()

    def set_downtime(self, operation_id: str, child_id: str,
                     start: int | None, end: int | None,
                     timezone: str = "Europe/Berlin", *,
                     enabled: bool | None = None) -> dict:
        from .downtime import validate
        validate(start, end, timezone)
        if enabled is not None and type(enabled) is not bool:
            raise ValueError("Invalid downtime enabled flag")
        active = start is not None if enabled is None else enabled
        if active and start is None:
            raise ValueError("Enabled downtime requires boundaries")
        def body():
            self._require_child(child_id)
            if self.is_retired(child_id):
                raise NotAuthorised("Retired child")
            # An offline device already possesses the old permission. Do
            # not claim a new, stricter schedule is active until it is gone.
            # Disabling an existing schedule never extends a granted lease.
            if active and self.open_leases(child_id):
                old = self.downtime(child_id)
                if old is None or tuple(old) != (start, end, timezone):
                    raise LeaseConflict("End outstanding permissions before changing downtime")
            if start is None:
                self._conn.execute("UPDATE downtime SET enabled=0 WHERE child_id=?", (child_id,))
            else:
                self._conn.execute(
                    "INSERT INTO downtime(child_id,start_minute,end_minute,timezone,enabled) "
                    "VALUES (?,?,?,?,?) ON CONFLICT(child_id) "
                    "DO UPDATE SET start_minute=excluded.start_minute,"
                    "end_minute=excluded.end_minute,timezone=excluded.timezone,enabled=excluded.enabled",
                    (child_id, start, end, timezone, int(active)))
            return {"child_id": child_id, "start": start, "end": end}
        args = {"downtime": child_id, "start": start, "end": end, "timezone": timezone}
        if enabled is not None:
            args["enabled"] = enabled
        return self._mutate(operation_id, args, body)

    def downtime_remaining(self, child_id: str, recorded_at: str) -> float | None:
        from .downtime import seconds_until_downtime
        row = self.downtime(child_id)
        if row is None:
            return None
        return seconds_until_downtime(recorded_at, *row)

    def grant_lease(
        self,
        operation_id: str,
        lease_id: str,
        child_id: str,
        device_id: str,
        session: str | None,
        seconds: int,
        deadline_boottime: float,
        opened_at: str,
        chunk_seconds: int | None = None,
        opened_boottime: float | None = None,
        metered: bool = False,
    ) -> dict[str, Any]:
        """Reserve ``seconds`` for one session, or refuse.

        Refusal is the point of the operation: the checks below are the ones a
        child is not allowed to influence.
        """
        if not isinstance(seconds, int) or isinstance(seconds, bool) or seconds <= 0:
            raise StoreError("a lease must reserve a positive integer of seconds")
        if chunk_seconds is None:
            chunk_seconds = seconds
        if opened_boottime is None:
            # A reservation covers its whole window, so the window's start is
            # the deadline less what it reserves.
            opened_boottime = deadline_boottime - seconds
        if chunk_seconds < seconds:
            raise StoreError("a lease cannot reserve more than its chunk")

        def body() -> dict[str, Any]:
            self._require_child(child_id)
            if self.request_spent(operation_id):
                raise LeaseConflict("Expired grant request")
            row = self._conn.execute(
                "SELECT 1 FROM device_children WHERE device_id = ? AND child_id = ?",
                (device_id, child_id),
            ).fetchone()
            if row is None:
                raise NotAuthorised(f"{child_id} may not use {device_id}")
            if self._is_blocked(child_id) or self.pending_adjustment(child_id):
                raise NotAuthorised(f"{child_id} is blocked or changing")
            open_here = self._conn.execute(
                "SELECT lease_id FROM leases WHERE child_id = ? AND device_id = ? "
                "AND state = ?",
                (child_id, device_id, LEASE_OPEN),
            ).fetchone()
            if open_here is not None:
                # One active binding per (child, device).  A second lease on the same
                # device would reserve the same seconds twice, and a client
                # that crashed could simply ask for a fresh one and spend its
                # old reservation as well.
                raise LeaseConflict(
                    f"{child_id} already holds lease {open_here['lease_id']} "
                    f"on {device_id}"
                )
            free = self.is_unlimited(child_id)
            self._conn.execute(
                "INSERT INTO leases (lease_id, child_id, device_id, session, "
                "reserved_seconds, chunk_seconds, deadline_boottime, state, "
                "opened_at, opened_boottime, free_usage) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    lease_id,
                    child_id,
                    device_id,
                    session,
                    seconds,
                    chunk_seconds,
                    deadline_boottime,
                    LEASE_OPEN,
                    opened_at,
                    opened_boottime,
                    int(free),
                ),
            )
            if not free:
                self._conn.execute("INSERT INTO usage_windows(lease_id, boot) VALUES (?,?)",
                                   (lease_id, self.boot))
                if self.balance(child_id).available < 0:
                    raise InsufficientFunds("Grant exceeds shared balance")
            if metered:
                if not self.trusts_meter(child_id, device_id):
                    raise NotAuthorised("No trusted meter for this binding")
                self._conn.execute("INSERT INTO metered_leases(lease_id) VALUES (?)", (lease_id,))
            return {"lease_id": lease_id, "reserved_seconds": seconds}

        return self._mutate(
            operation_id,
            {
                "lease": lease_id,
                "child": child_id,
                "device": device_id,
                "session": session,
                "seconds": seconds,
                **({"metered": True} if metered else {}),
            },
            body,
        )

    def renew_lease(
        self,
        operation_id: str,
        lease_id: str,
        seconds: int,
        deadline_boottime: float,
    ) -> dict[str, Any]:
        """Reserve ``seconds`` more for an open lease and move its deadline.

        A renewal is a *reservation*, not just an extension of time: without
        the extra reservation a client could consume twice the seconds it
        holds.  The invariant that makes settlement simple is therefore
        ``reserved_seconds`` covers the whole window ``[opened, deadline]``.
        """
        if not isinstance(seconds, int) or isinstance(seconds, bool) or seconds <= 0:
            raise StoreError("a renewal must reserve a positive integer of seconds")

        def body() -> dict[str, Any]:
            lease = self._require_open_lease(lease_id)
            if self._is_blocked(lease.child_id) or self.pending_adjustment(lease.child_id):
                raise NotAuthorised(f"{lease.child_id} is blocked or changing")
            if lease.free_usage != self.is_unlimited(lease.child_id):
                raise NotAuthorised("Account mode changed")
            reserved = lease.reserved_seconds + seconds
            self._conn.execute(
                "UPDATE leases SET reserved_seconds = ?, deadline_boottime = ? "
                "WHERE lease_id = ?",
                (reserved, deadline_boottime, lease_id),
            )
            if not lease.free_usage and self.balance(lease.child_id).available < 0:
                raise InsufficientFunds("Renewal exceeds shared balance")
            return {
                "lease_id": lease_id,
                "reserved_seconds": reserved,
                "deadline_boottime": deadline_boottime,
            }

        return self._mutate(
            operation_id,
            {"renew": lease_id, "seconds": seconds, "deadline": deadline_boottime},
            body,
        )

    def settle_lease(
        self,
        operation_id: str,
        lease_id: str,
        used_seconds: int,
        recorded_at: str,
        remaining_seconds: float | None = None,
    ) -> dict[str, Any]:
        """Book what was actually used and release the rest.

        ``used_seconds`` is clamped to ``[0, reserved]``: the client cannot be
        trusted to report a number that makes the ledger grow, and a negative
        report is nonsense.

        When ``remaining_seconds`` is given -- the caller's view of the lease's
        deadline -- the booked amount is also at least ``reserved - remaining``.
        A client that restarts mid-lease, or that reports only its last block
        after several renewals, cannot talk its session cheaper than the lease
        itself says it was: the deadline is the server's own clock, and every
        second between opening and settling that is not still granted was
        spent.
        """
        if not isinstance(used_seconds, int) or isinstance(used_seconds, bool):
            raise StoreError("used_seconds must be an integer")

        def body() -> dict[str, Any]:
            lease = self._require_open_lease(lease_id)
            used = max(0, min(used_seconds, lease.reserved_seconds))
            if remaining_seconds is not None:
                spent_here = lease.reserved_seconds - max(0.0, float(remaining_seconds))
                used = min(lease.reserved_seconds, max(used, int(spent_here)))
            if lease.free_usage:
                used = 0
            self._settle(lease, used, operation_id, recorded_at)
            return {"lease_id": lease_id, "used_seconds": used}

        return self._mutate(
            operation_id, {"lease": lease_id, "used": used_seconds}, body
        )

    def charge_unclear(
        self, operation_id: str, lease_id: str, recorded_at: str
    ) -> dict[str, Any]:
        """Settle a lease whose consumption is unknown by charging all of it.

        §5: no silent refund on a timeout.  If a client vanishes, its whole
        reservation is spent, because that is the only figure that cannot be
        gamed by disconnecting.
        """

        def body() -> dict[str, Any]:
            lease = self._require_open_lease(lease_id)
            used = 0 if lease.free_usage else lease.reserved_seconds
            self._settle(lease, used, operation_id, recorded_at, unclear=True)
            return {"lease_id": lease_id, "used_seconds": used}

        return self._mutate(operation_id, {"lease": lease_id, "unclear": True}, body)

    def request_spent(self, operation_id: str) -> bool:
        return self._conn.execute("SELECT 1 FROM spent_requests WHERE digest=?",
                                  (sha256(operation_id.encode()).digest(),)).fetchone() is not None

    def abandon_hello(self, child_id, device_id, operation_id):
        """Retire a never-applied HELLO, finding only a grant it created.

        The root-owned meter persists the request before publishing it and
        deletes it atomically when it accepts the grant. It may abandon only
        that request, never a recovered or already-finalized older lease.
        The digest prevents late or repeated HELLOs from resurrecting it.
        """
        if not operation_id.startswith(device_id + "/hello/"):
            raise NotAuthorised("Not a HELLO from this device")
        self._begin()
        try:
            result = None
            row = self._conn.execute("SELECT fingerprint, result FROM commands WHERE operation_id=?",
                                     (operation_id,)).fetchone()
            if row is not None:
                args = json.loads(row["fingerprint"])
                if (args.get("child"), args.get("device"), args.get("metered")) != (child_id, device_id, True):
                    raise NotAuthorised("HELLO belongs elsewhere or is not metered")
                lease = self.lease(json.loads(row["result"])["lease_id"])
                if (lease.child_id, lease.device_id) != (child_id, device_id):
                    raise NotAuthorised("Lease belongs elsewhere")
                meter = self._conn.execute("SELECT final_used FROM metered_leases WHERE lease_id=?",
                                           (lease.lease_id,)).fetchone()
                if meter is not None and meter["final_used"] is None:
                    result = lease.lease_id
            self._conn.execute("INSERT OR IGNORE INTO spent_requests VALUES (?)",
                               (sha256(operation_id.encode()).digest(),))
            self._conn.execute("COMMIT")
            return result
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise

    def is_metered(self, lease_id):
        return self._conn.execute(
            "SELECT 1 FROM metered_leases WHERE lease_id = ?", (lease_id,)
        ).fetchone() is not None

    def has_provisional_usage(self, child_id):
        return self._conn.execute(
            "SELECT 1 FROM metered_leases m JOIN leases l USING(lease_id) "
            "LEFT JOIN usage_windows w USING(lease_id) "
            "LEFT JOIN ledger b ON b.entry_id = l.lease_id || '/unclear' "
            "WHERE (w.provisional=1 OR b.entry_id IS NOT NULL) "
            "AND l.child_id=? AND m.refund_allowed=1 AND m.final_used IS NULL LIMIT 1",
            (child_id,)).fetchone() is not None

    def cancel_old_refunds(self, child_id):
        """Called inside the same transaction that resets a child's balance."""
        self._conn.execute(
            "UPDATE metered_leases SET refund_allowed = 0 WHERE lease_id IN "
            "(SELECT lease_id FROM leases WHERE child_id = ?)", (child_id,))

    def final_usage(self, child_id, device_id, lease_id, used_seconds, recorded_at):
        """Exactly one authenticated final report, including after expiry.

        A metered client irrevocably abandons the grant before reporting.
        Expiry may provisionally charge it in full; only that charge can be
        corrected. Legacy grants never acquire this capability retroactively.
        """
        if type(used_seconds) is not int or used_seconds < 0:
            raise StoreError("Invalid final consumption")
        def body():
            lease = self.lease(lease_id)
            if (lease.child_id, lease.device_id) != (child_id, device_id):
                raise NotAuthorised("Lease belongs elsewhere")
            row = self._conn.execute(
                "SELECT * FROM metered_leases WHERE lease_id = ?", (lease_id,)
            ).fetchone()
            if row is None:
                raise StoreError("Lease has no durable meter")
            used = 0 if lease.free_usage else min(used_seconds, lease.reserved_seconds)
            if row["final_used"] is not None:
                # A different report must not create another credit.
                return {"lease_id": lease_id, "used_seconds": row["final_used"],
                        "refund_seconds": 0}
            refund = 0
            if lease.state == LEASE_OPEN:
                self._settle(lease, used, lease_id + "/metered-spent", recorded_at)
            elif row["refund_allowed"]:
                provisional = self._conn.execute(
                    "SELECT provisional FROM usage_windows WHERE lease_id=?",
                    (lease_id,)).fetchone()
                if provisional is None:  # pre-upgrade lease
                    provisional = self._conn.execute(
                        "SELECT 1 FROM ledger WHERE entry_id=? AND lease_id=?",
                        (lease_id + "/unclear", lease_id)).fetchone()
                if provisional and provisional[0] and used < lease.settled_seconds:
                    removed = lease.settled_seconds - used
                    refund = self._unique(lease, used, lease.settled_seconds)
                    if refund:
                        self._append_ledger(lease_id + "/metered-refund", child_id, refund,
                                            "usage correction", recorded_at, lease_id)
                    self._conn.execute("UPDATE leases SET settled_seconds=? WHERE lease_id=?",
                                       (used, lease_id))
                    self._conn.execute("UPDATE usage_windows SET shared=shared-? WHERE lease_id=?",
                                       (removed-refund, lease_id))
            self._conn.execute("UPDATE leases SET settled_at=? WHERE lease_id=?",
                               (recorded_at, lease_id))
            self._conn.execute("UPDATE metered_leases SET final_used = ? WHERE lease_id = ?",
                               (used, lease_id))
            return {"lease_id": lease_id, "used_seconds": used, "refund_seconds": refund}

        # Canonical per-lease id, independent of the client's request id.
        return self._mutate(lease_id + "/final-usage",
                            {"child": child_id, "device": device_id,
                             "lease": lease_id, "used": used_seconds}, body)

    def lease(self, lease_id: str) -> Lease:
        row = self._conn.execute(
            "SELECT * FROM leases WHERE lease_id = ?", (lease_id,)
        ).fetchone()
        if row is None:
            raise NotFound(f"no lease {lease_id!r}")
        return _lease(row)

    def open_leases(self, child_id: str | None = None) -> list[Lease]:
        if child_id is None:
            rows = self._conn.execute(
                "SELECT * FROM leases WHERE state = ? ORDER BY opened_at", (LEASE_OPEN,)
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM leases WHERE state = ? AND child_id = ? ORDER BY opened_at",
                (LEASE_OPEN, child_id),
            ).fetchall()
        return [_lease(r) for r in rows]

    def left(self, child_id: str, now_boottime: float) -> int:
        """Seconds the child actually has: unreserved credit plus running blocks.

        This is the number that ticks down.  ``balance().available`` cannot:
        while a block runs, its seconds are reserved, so it only moves when a
        renewal reserves the next block.
        """
        balance = self.balance(child_id)
        return balance.balance - self._pending_seconds(child_id, now_boottime)

    def in_use(self, child_id: str, now_boottime: float) -> int:
        """Seconds already gone of the block(s) now running."""
        return self._pending_seconds(child_id, now_boottime)

    def lease_problems(self, now_boottime: float) -> list[str]:
        """Reservations that do not cover their own window, or lie in the future.

        A renewal moves ``deadline_boottime`` and ``reserved_seconds`` by the
        same amount, so for every row written by this code
        ``reserved == deadline - opened``.  A row where that does not hold lost
        track of what it reserved: the time it consumed was never booked, and
        the child has more left than the ledger says.  Nothing in this class
        can produce such a row, which is why finding one means either a much
        older writer or a hand-edited database -- worth knowing either way.
        """
        problems: list[str] = []
        boottime = now_boottime
        for lease in self.open_leases():
            where = f"lease {lease.lease_id}"
            if lease.opened_boottime is None:
                problems.append(f"{where}: no start recorded, window unknown")
                continue
            window = lease.deadline_boottime - lease.opened_boottime
            if abs(window - lease.reserved_seconds) > 2:
                problems.append(
                    f"{where}: reserves {lease.reserved_seconds}s but its window is "
                    f"{window:.0f}s -- {window - lease.reserved_seconds:+.0f}s unbooked"
                )
            if lease.opened_boottime > boottime + 2:
                problems.append(
                    f"{where}: starts {lease.opened_boottime - boottime:.0f}s in the "
                    f"future by this boot's clock (was the machine rebooted?)"
                )
        return problems

    def expired(self, now_boottime: float) -> list[Lease]:
        """Open leases whose hard deadline has passed.  Caller decides what to do."""
        rows = self._conn.execute(
            "SELECT l.* FROM leases l LEFT JOIN usage_windows w USING(lease_id) "
            "WHERE l.state=? AND (l.deadline_boottime <= ? OR w.boot <> ?) "
            "ORDER BY deadline_boottime",
            (LEASE_OPEN, now_boottime, self.boot),
        ).fetchall()
        return [_lease(r) for r in rows]

    # -- integrity ---------------------------------------------------------

    def check_invariants(self) -> list[str]:
        """Return a list of violations; empty means the database is consistent.

        Intended for tests and for a periodic self-check, not for every
        request.
        """
        problems: list[str] = []
        rows = self._conn.execute(
            "SELECT child_id FROM children ORDER BY child_id"
        ).fetchall()
        for row in rows:
            balance = self.balance(row["child_id"])
            if balance.available < 0:
                problems.append(
                    f"{row['child_id']}: available {balance.available}s is negative"
                )
        rows = self._conn.execute(
            "SELECT lease_id, reserved_seconds, settled_seconds FROM leases "
            "WHERE state = ? AND (settled_seconds IS NULL "
            "OR settled_seconds < 0 OR settled_seconds > reserved_seconds)",
            (LEASE_SETTLED,),
        ).fetchall()
        for row in rows:
            problems.append(
                f"lease {row['lease_id']}: settled_seconds {row['settled_seconds']} "
                f"outside 0..{row['reserved_seconds']}"
            )
        rows = self._conn.execute(
            "SELECT lease_id FROM ledger WHERE lease_id IS NOT NULL AND seconds < 0 "
            "GROUP BY lease_id HAVING COUNT(*) > 1"
        ).fetchall()
        for row in rows:
            problems.append(f"lease {row['lease_id']}: booked more than once")
        problems.extend(self.booking_problems())
        return problems

    def booking_problems(self) -> list[str]:
        """Ledger bookings that the leases table does not account for.

        A settled lease records device seconds. Subtract its signed overlap
        adjustment to get the matching net ledger debit.  The two can drift apart in one
        direction only -- the ledger is append-only and cannot be edited, while a
        lease row can be lost by a migration or a hand-run repair.  When they
        disagree, the balance is wrong and nothing else looks broken: ``check``
        is how that gets noticed.
        """
        problems: list[str] = []
        rows = self._conn.execute(
            "SELECT l.lease_id AS lease_id, -SUM(l.seconds) AS booked,"
            "       (SELECT s.settled_seconds-COALESCE(w.shared,0) FROM leases s LEFT JOIN usage_windows w USING(lease_id)"
            "         WHERE s.lease_id = l.lease_id) AS settled"
            "  FROM ledger l"
            " WHERE l.lease_id IS NOT NULL"
            " GROUP BY l.lease_id"
        ).fetchall()
        seen: set[str] = set()
        for row in rows:
            lease_id = row["lease_id"]
            seen.add(lease_id)
            booked = int(row["booked"])
            settled = row["settled"]
            if settled is None:
                problems.append(
                    f"lease {lease_id}: {booked}s booked against it, but there is "
                    f"no such lease -- that time is gone from the balance and "
                    f"nothing explains it"
                )
            elif int(settled) != booked:
                problems.append(
                    f"lease {lease_id}: used {int(settled)}s but "
                    f"{booked}s was booked ({booked - int(settled):+d}s)"
                )
        for row in self._conn.execute(
            "SELECT lease_id, settled_seconds FROM leases LEFT JOIN usage_windows USING(lease_id) WHERE state = ? "
            "AND settled_seconds <> COALESCE(shared,0)",
            (LEASE_SETTLED,),
        ).fetchall():
            if row["lease_id"] not in seen:
                problems.append(
                    f"lease {row['lease_id']}: says it used "
                    f"{int(row['settled_seconds'])}s, but nothing was booked -- "
                    f"the balance is too high by that much"
                )
        return problems

    # -- internals ---------------------------------------------------------

    def _append_ledger(
        self,
        entry_id: str,
        child_id: str,
        seconds: int,
        reason: str,
        recorded_at: str,
        lease_id: str | None,
    ) -> None:
        self._conn.execute(
            "INSERT INTO ledger (entry_id, child_id, seconds, reason, recorded_at, "
            "lease_id) VALUES (?, ?, ?, ?, ?, ?)",
            (entry_id, child_id, seconds, reason, recorded_at, lease_id),
        )

    def _require_child(self, child_id: str) -> None:
        row = self._conn.execute(
            "SELECT 1 FROM children WHERE child_id = ?", (child_id,)
        ).fetchone()
        if row is None:
            raise NotFound(f"no child {child_id!r}")

    def pending_adjustment(self, child_id: str):
        return self._conn.execute(
            "SELECT * FROM live_adjustments WHERE child_id = ? AND completed_at IS NULL",
            (child_id,),
        ).fetchone()

    def is_retired(self, child_id: str) -> bool:
        row = self._conn.execute("SELECT retired FROM children WHERE child_id = ?", (child_id,)).fetchone()
        return bool(row and row["retired"])

    def is_unlimited(self, child_id: str) -> bool:
        row = self._conn.execute("SELECT unlimited, retired FROM children WHERE child_id = ?", (child_id,)).fetchone()
        if row is None:
            raise NotFound(f"Unknown child {child_id}")
        return bool(row["unlimited"] and not row["retired"])

    def is_blocked(self, child_id: str) -> bool:
        """Whether new leases are refused for this child right now."""
        return self._is_blocked(child_id)

    def _is_blocked(self, child_id: str) -> bool:
        row = self._conn.execute(
            "SELECT blocked, retired FROM children WHERE child_id = ?", (child_id,)
        ).fetchone()
        if row is None:
            raise NotFound(f"no child {child_id!r}")
        return bool(row["blocked"] or row["retired"])

    def _require_open_lease(self, lease_id: str) -> Lease:
        lease = self.lease(lease_id)
        if lease.state != LEASE_OPEN:
            raise LeaseConflict(f"lease {lease_id} is already {lease.state}")
        return lease


def _statements(script: str) -> Iterable[str]:
    """Split a migration into statements, keeping triggers in one piece."""
    buffer: list[str] = []
    for line in script.splitlines(keepends=True):
        buffer.append(line)
        text = "".join(buffer).strip()
        if text and sqlite3.complete_statement(text):
            yield text
            buffer = []
    if "".join(buffer).strip():
        yield "".join(buffer).strip()
