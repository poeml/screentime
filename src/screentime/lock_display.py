# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only, non-authoritative lock-screen display state."""
import json
import logging
import os
import pwd
import tempfile
import time
from pathlib import Path
from . import wire

log = logging.getLogger(__name__)

def display_status(reason, eligible):
    if reason is None:
        return None
    if eligible:
        return "eligible"
    if reason in (wire.NO_CREDIT, "no time left"):
        return "empty"
    if reason == wire.TIME_UP:
        return "time_up"
    if reason == wire.NO_GRANT:
        return "no_grant"
    if reason == wire.DOWNTIME:
        return "downtime"
    if reason in (wire.PAUSED, "parent changed screen time"):
        return "paused"
    if reason in (wire.PENDING, "waiting for usage settlement", "replacement grant not confirmed"):
        return "pending"
    if reason == wire.NOT_AUTHORISED:
        return "unauthorised"
    return "unavailable"

class LockDisplay:
    def __init__(self, user, directory=Path("/run/zeitfarm-display")):
        self.directory = Path(directory)
        self.path = None
        self.last = None
        self.written = 0
        self._locking = None
        self._lock_time = None
        try:
            uid = pwd.getpwnam(user).pw_uid
            if uid >= 1000:
                self.uid = uid
                self.path = self.directory / f"{uid}.json"
        except KeyError:
            pass

    def lock_requested(self, sid):
        """One visual cue per attempt, even if logind needs several requests."""
        if self._locking != sid:
            self._locking = sid
            self._lock_time = time.time()
            self.last = None

    def update(self, reason, eligible=False, *, client=None, session=None):
        if self.path is None:
            return
        state = display_status(reason, eligible)
        now = time.time()
        details = {}
        if session is None:
            self._locking = None
        if reason is None or eligible:
            self._locking = self._lock_time = None
        elif self._lock_time is not None and 0 <= now - self._lock_time < 10:
            details["lock_time"] = self._lock_time
        if state is None and client is not None and not client.locked and client.remaining() > 0:
            state = "active"
            details = {"until": now + client.total_remaining(), "unlimited": client.unlimited}
            pause = client.pause_remaining() if getattr(client, "pause_at", None) is not None else None
            if pause is not None:
                details.update(pause_at=now + pause, manual_pause=True)
            elif client.expiry_reason == wire.DOWNTIME:
                details["pause_at"] = now + client.remaining()
        if state is None:
            self.close()
            return
        key = (state, getattr(client, "pause_at", None))
        if self.last == key and 0 <= now - self.written < 5:
            return
        tmp = None
        try:
            fd, tmp = tempfile.mkstemp(dir=self.directory)
            with os.fdopen(fd, "w") as stream:
                json.dump({"version": 1, "state": state, "expires": now + 20, **details}, stream)
                if details:
                    stream.flush()
                    os.fchown(stream.fileno(), self.uid, -1)
                    os.fchmod(stream.fileno(), 0o400)
                else:
                    os.fchmod(stream.fileno(), 0o644)
            os.replace(tmp, self.path)
            self.last, self.written = key, now
        except OSError:
            log.debug("Lock display state unavailable", exc_info=True)
        finally:
            if tmp is not None:
                try:
                    os.unlink(tmp)
                except FileNotFoundError:
                    pass

    def close(self):
        if self.path is not None:
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                log.debug("Unable to clear lock display state", exc_info=True)
        self.last = None
        self._locking = self._lock_time = None
