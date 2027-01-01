# SPDX-License-Identifier: GPL-3.0-or-later
"""One-way, per-session display. No GUI imports or reads from the child in the daemon."""
import json
import logging
import math
import os
from pathlib import Path
import subprocess
import sys
import time

from . import wire

log = logging.getLogger("zeitfarm.menu")
APP = Path(__file__).with_name("menu_app.py")
MAX_FRAME = 512
MAX_AGE = 4


def snapshot(meter, online):
    """Return durations and fixed states. The menu adds only allowlisted notice text."""
    c = meter.client
    status = "waiting"
    left = credit = None
    if meter.returning is not None or not meter.session:
        pass
    elif c is not None and c.running:
        reserved = max(0, math.ceil(c.remaining()))
        credit = None if c.unlimited else max(0, math.ceil(c.total_remaining()))
        left = reserved
        if reserved <= 0:
            status = "expired"
        elif getattr(c, "pause_at", None) is not None and c.pause_remaining() is not None:
            status, left = "pausing", math.ceil(c.pause_remaining())
        elif c.expiry_reason == wire.DOWNTIME:
            status = "curfew"
        elif c.expiry_reason == wire.PAUSED:
            status = "pausing"
        elif not online:
            status = "offline"
            credit = None
        elif c.no_more_time:
            status = "final"
        elif c.unlimited:
            status, left = "unlimited", None
        else:
            status, left = "credit", credit
    elif meter.denial_reason or meter.denied is not None:
        status = {wire.PAUSED: "paused", wire.DOWNTIME: "blocked",
                  wire.NO_CREDIT: "empty", wire.TIME_UP: "empty"}.get(
                      meter.denial_reason, "denied")
    return dict(state=status, left=left, credit=credit if online else None,
                online=bool(online), test=bool(meter.dry_run))


class MenuProcess:
    """One expendable, unprivileged Aqua process, attached to its own pipe."""
    def __init__(self, uid):
        self.uid = uid
        self.proc = None
        self.sid = None
        self.retry = 0
        self.last = None
        self.sent_at = 0
        self.notice = None
        self.serial = 0

    def banner(self, kind, texts):
        self.serial += 1
        self.notice = (time.monotonic(), [self.serial, kind, *texts])

    def close(self):
        if self.proc is not None and not self.proc.stdin.closed:
            try:
                self.proc.stdin.close()
            except OSError:
                log.warning("Menu pipe already gone")
        self.sid = self.last = self.notice = None

    def tick(self, meter, online):
        # A display failure must never delay or interrupt the lease/lock loop.
        now = time.monotonic()
        try:
            if self.proc is not None:
                code = self.proc.poll()
                if code is not None:
                    unexpected = self.sid is not None
                    self.close()
                    self.proc = None
                    if unexpected:
                        log.warning("Menu exited (%s). Retrying in 15 s.", code)
                        self.retry = now + 15
                elif self.sid != meter.session or self.proc.stdin.closed:
                    self.close()
                    return
            if meter.session is None:
                self.notice = None
                return
            if now < self.retry:
                return
            if self.proc is None:
                if os.stat("/dev/console").st_uid != self.uid:
                    return
                uid = str(self.uid)
                # launchctl supplies the GUI context. sudo drops credentials.
                # No shell, no readable state files or root-owned log descriptors.
                self.proc = subprocess.Popen(
                    ["/bin/launchctl", "asuser", uid, "/usr/bin/sudo", "-n", "-H",
                     "-u", "#" + uid, "--", sys.executable, "-ISB", str(APP), uid],
                    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, bufsize=0, close_fds=True, cwd="/")
                self.sid = meter.session
                os.set_blocking(self.proc.stdin.fileno(), False)
                log.info("Menu started for uid=%s, launcher pid=%s", uid, self.proc.pid)
            data = snapshot(meter, online)
            if self.last and self.last["online"] and not online:
                self.banner("offline", ("Verbindung unterbrochen. Zeitfarm verbindet sich erneut.",
                                        "Connection lost. Zeitfarm is reconnecting."))
            if self.notice and now - self.notice[0] < 3:
                data["notice"] = self.notice[1]
            if data == self.last and now - self.sent_at < 1:
                return
            line = (json.dumps(dict(data, at=time.time()), separators=(",", ":"), ensure_ascii=False)+"\n").encode()
            if len(line) > MAX_FRAME:
                raise ValueError("Oversized menu frame")
            # Atomic and nonblocking, even if the child has been stopped.
            if os.write(self.proc.stdin.fileno(), line) != len(line):
                raise OSError("Short menu write")
            self.last, self.sent_at = data, now
        except BlockingIOError:
            return
        except Exception:
            log.exception("Menu unavailable. Monitoring continues.")
            self.close()
            self.retry = now + 15


class Reader:
    """Read the newest complete frame. Expired snapshots never imply permission."""
    def __init__(self, fd):
        self.fd = fd
        os.set_blocking(fd, False)
        self.pending = b""
        self.last = None

    def read(self):
        while True:
            try:
                chunk = os.read(self.fd, 8192)
            except BlockingIOError:
                break
            if not chunk:
                raise EOFError
            lines = (self.pending + chunk).split(b"\n")
            self.pending = lines.pop()
            if len(self.pending) > MAX_FRAME:
                raise ValueError("Bad menu stream")
            if lines:
                self.last = json.loads(lines[-1])
        if self.last and abs(time.time()-self.last["at"]) <= MAX_AGE:
            return self.last
        return None


def short(seconds):
    if seconds >= 3600:
        return f"{seconds//3600}h {seconds//60%60:02}m"
    if seconds >= 300:
        return f"{seconds//60} min"
    if seconds >= 60:
        return f"{seconds//60}:{seconds%60:02} min"
    return f"{seconds} s"


def duration(seconds):
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    if hours:
        return f"{hours} h {minutes:02} min {seconds:02} s"
    if minutes:
        return f"{minutes} min {seconds:02} s"
    return f"{seconds} s"


def display(data, de=True):
    """Status title, SF Symbol name, information rows. No clock or billing here."""
    def tr(german, english):
        return german if de else english

    if data is None:
        return "?", "questionmark.circle", ("Zeitfarm", tr("Zeitstatus fehlt", "No time update"))
    state, n = data["state"], data["left"]
    online, test = data["online"], data["test"]
    symbol = "timer" if online else "wifi.slash"
    heading = "Zeitfarm" + (tr(" · Testbetrieb", " · Test mode") if test else "")
    items = [heading]
    if state in ("credit", "curfew", "offline", "final", "pausing"):
        title = short(n)
        if state == "curfew":
            symbol = "moon" if online else symbol
            items.append(tr("Auszeit in ", "Downtime in ") + duration(n))
            if data["credit"] is not None:
                items.append(tr("Guthaben ", "Credit ") + duration(data["credit"]))
        elif state == "pausing":
            title = "Ⅱ " + title
            items.append(tr("Pause in ", "Pause in ") + duration(n))
        elif state == "offline":
            items.append(tr("Offline nutzbar für ", "Offline for ") + duration(n))
            items.append(tr("Für mehr Zeit erneut verbinden", "Reconnect for more time"))
        elif state == "final":
            items.append(tr("Freigegeben für ", "Approved for ") + duration(n))
        else:
            items.append(tr("Noch ", "Remaining ") + duration(n))
    elif state == "unlimited":
        title = "∞"
        items.append(tr("Unbegrenzt", "Unlimited"))
    elif state in ("paused", "blocked", "empty", "expired", "denied"):
        title, symbol = ("0 min" if state == "empty" else tr("Pause", "Paused")), "lock"
        items.append({"paused":tr("Nutzung pausiert","Use paused"),
                      "blocked":tr("Auszeit","Downtime"),
                      "empty":tr("Guthaben aufgebraucht","Out of time"),
                      "expired":tr("Zeitfreigabe abgelaufen","Grant expired"),
                      "denied":tr("Keine Freigabe","No approval")}[state])
    else:
        title = "…"
        items.append(tr("Warte auf Freigabe", "Waiting for approval"))
    items.append(tr("Verbunden", "Connected") if online else tr("Ohne Verbindung", "Offline"))
    if test:
        items.append(tr("Zeit wird abgebucht, Sperre aus", "Metering on, locking off"))
    return title, symbol, tuple(items)
