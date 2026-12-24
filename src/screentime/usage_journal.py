# SPDX-License-Identifier: GPL-3.0-or-later
"""Root-owned durable outbox. No final report is sent before committing it.

An active row is a checkpoint, not permission to reuse a lease after restart.
Clean termination persists the final monotonic consumption; after a crash
on the same boot we conservatively include the awake time since checkpoint.
Across an unclean reboot that interval cannot be reconstructed, so charge
the whole last confirmed reservation instead of inventing a refund.
"""
import fcntl
import hashlib
import logging
import math
import os
from pathlib import Path
import sqlite3

from .clock import read_boot_id
from .client import format_duration

log = logging.getLogger("screentime.usage")
STATE_DIR = Path("/var/lib/screentime-client")
CHECKPOINT_SECONDS = 5


class UsageJournal:
    def __init__(self, path, clock, boot_id=None):
        self.clock = clock
        self.boot_id = read_boot_id() if boot_id is None else boot_id
        path = Path(path)
        # One writer per device/child identity even when a unit is restarted
        # or an administrator launches a second instance manually.
        self.lock_fd = os.open(str(path) + ".lock",
                               os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(self.lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.db = sqlite3.connect(path)
            os.chmod(path, 0o600)
            self.db.execute("PRAGMA synchronous=FULL")
            self.db.execute("""CREATE TABLE IF NOT EXISTS reports (
                lease TEXT PRIMARY KEY, used INTEGER NOT NULL,
                reserved INTEGER NOT NULL, mono REAL NOT NULL,
                boot TEXT NOT NULL, final INTEGER NOT NULL CHECK(final IN (0,1))
            )""")
            self.db.execute("CREATE TABLE IF NOT EXISTS admissions (operation TEXT PRIMARY KEY)")
            self.db.commit()
            self.recover()
        except BaseException:
            if hasattr(self, "db"):
                self.db.close()
            os.close(self.lock_fd)
            raise
        self.last_checkpoint = None

    @classmethod
    def for_client(cls, config, clock, *, state_dir=None, boot_id=None):
        if state_dir is None:
            state_dir = STATE_DIR
        state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        st = state_dir.lstat()
        if state_dir.is_symlink() or st.st_uid != os.geteuid() or st.st_mode & 0o077:
            raise PermissionError(f"Unsafe usage state directory: {state_dir}")
        key = hashlib.sha256((config.child + "\0" + config.device).encode()).hexdigest()
        return cls(state_dir / (key + ".db"), clock, boot_id=boot_id)

    def close(self):
        self.db.close()
        os.close(self.lock_fd)

    def recover(self):
        now = self.clock.monotonic()
        with self.db:
            for lease, used, reserved, mono, boot in self.db.execute(
                    "SELECT lease, used, reserved, mono, boot FROM reports WHERE final=0").fetchall():
                if boot == self.boot_id and boot != "unknown" and now >= mono:
                    used = min(reserved, used + math.ceil(now - mono))
                else:
                    used = reserved
                self.db.execute("UPDATE reports SET used=?, final=1 WHERE lease=?", (used, lease))
                log.warning("recovering interrupted reservation: %s used (conservative)",
                            format_duration(used))
                log.debug("recovered lease %s", lease)

    def prepare_hello(self, operation):
        """Record an authorization request before it can reach the server."""
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO admissions VALUES (?)", (operation,))

    def admissions(self):
        return [r[0] for r in self.db.execute("SELECT operation FROM admissions ORDER BY rowid")]

    def acknowledge_admission(self, operation):
        with self.db:
            self.db.execute("DELETE FROM admissions WHERE operation=?", (operation,))

    def checkpoint(self, client, *, force=False, hello_id=None):
        if not client.metered or client.lease_id is None:
            # A confirmed refusal (or legacy non-metered reply) resolves the
            # request but must not invent a metered usage record.
            if hello_id is not None:
                self.acknowledge_admission(hello_id)
            return
        now = self.clock.monotonic()
        if not force and self.last_checkpoint is not None and now - self.last_checkpoint < CHECKPOINT_SECONDS:
            return
        with self.db:
            # If a replacement reply arrived unexpectedly, never lose the old
            # checkpoint. Its last confirmed reservation is charged in full.
            self.db.execute("UPDATE reports SET used=reserved, final=1 "
                            "WHERE final=0 AND lease<>?", (client.lease_id,))
            self.db.execute("""INSERT INTO reports VALUES (?, ?, ?, ?, ?, 0)
                ON CONFLICT(lease) DO UPDATE SET used=excluded.used,
                reserved=excluded.reserved, mono=excluded.mono, boot=excluded.boot
                WHERE reports.final=0""",
                (client.lease_id, client.used_seconds(), int(client.reserved), now, self.boot_id))
            if hello_id is not None:
                # Atomically replace the unanswered request with the durable
                # meter. A crash can never turn an applied grant into a refund.
                self.db.execute("DELETE FROM admissions WHERE operation=?", (hello_id,))
        self.last_checkpoint = now

    def finalize(self, client):
        if not client.metered or client.lease_id is None:
            return
        with self.db:
            self.db.execute("""INSERT INTO reports VALUES (?, ?, ?, ?, ?, 1)
                ON CONFLICT(lease) DO UPDATE SET used=excluded.used,
                reserved=excluded.reserved, mono=excluded.mono, boot=excluded.boot, final=1
                WHERE reports.final=0""",
                (client.lease_id, client.used_seconds(), int(client.reserved),
                 self.clock.monotonic(), self.boot_id))
        log.info("final usage: %s", format_duration(client.used_seconds()))
        log.debug("final usage for lease %s", client.lease_id)

    def pending(self):
        return self.db.execute(
            "SELECT lease, used FROM reports WHERE final=1 ORDER BY rowid").fetchall()

    def acknowledge(self, lease):
        with self.db:
            self.db.execute("DELETE FROM reports WHERE lease=? AND final=1", (lease,))
