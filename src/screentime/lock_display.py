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
        try:
            uid = pwd.getpwnam(user).pw_uid
            if uid >= 1000:
                self.path = self.directory / f"{uid}.json"
        except KeyError:
            pass

    def update(self, reason, eligible=False):
        if self.path is None:
            return
        state = display_status(reason, eligible)
        now = time.time()
        if state is None:
            self.close()
            return
        if self.last == state and 0 <= now - self.written < 5:
            return
        tmp = None
        try:
            fd, tmp = tempfile.mkstemp(dir=self.directory)
            with os.fdopen(fd, "w") as stream:
                json.dump({"version": 1, "state": state, "expires": now + 20}, stream)
                os.fchmod(stream.fileno(), 0o644)
            os.replace(tmp, self.path)
            self.last, self.written = state, now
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
