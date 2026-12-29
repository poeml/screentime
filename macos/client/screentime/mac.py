# SPDX-License-Identifier: GPL-3.0-or-later
"""Darwin console adapter. All meter transitions stay on the asyncio loop."""
import asyncio
import ctypes
import json
import logging
import os
import plistlib
import pwd
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

from . import wire, setup_status, registry
from .client_runtime import Meter
from .config import load_client
from .menubar import MenuProcess
from .notices import Notices
from .mqtt import BrokerSettings, MqttLink
from .pair_signer import atomic_write
from .usage_journal import UsageJournal

VERSION = "0.1.12"
log = logging.getLogger("zeitfarm")


def read_boot_id():
    return str(uuid.UUID(subprocess.check_output(
        ["/usr/sbin/sysctl", "-n", "kern.bootsessionuuid"], timeout=3).decode().strip()))


class Clock:
    def __init__(self):
        lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        scale = (ctypes.c_uint32 * 2)()
        if lib.mach_timebase_info(ctypes.byref(scale)) or not all(scale):
            raise RuntimeError("mach_timebase_info")
        self.factor = scale[0] / scale[1] / 1e9
        self.continuous = lib.mach_continuous_time
        self.awake = lib.mach_absolute_time
        self.continuous.restype = self.awake.restype = ctypes.c_uint64

    def boottime(self):
        return self.continuous() * self.factor

    def monotonic(self):
        return self.awake() * self.factor

    def realtime(self):
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def console_rows(raw):
    """ioreg may serialize Root as a plist dictionary or an array of nodes."""
    root = plistlib.loads(raw)
    if isinstance(root, dict):
        nodes = [root]
    elif isinstance(root, list):
        nodes = root
    else:
        raise ValueError(f"ioreg: Unerwarteter Wurzeltyp {type(root).__name__}")
    groups = [n["IOConsoleUsers"] for n in nodes
              if isinstance(n, dict) and "IOConsoleUsers" in n]
    if len(groups) != 1:
        raise ValueError(f"ioreg: {len(groups)} IOConsoleUsers-Einträge gefunden, erwartet wird einer.")
    rows = groups[0]
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("ioreg: IOConsoleUsers hat ein unbekanntes Format.")
    return rows


def identify(rows, uid):
    matches = [r for r in rows if r.get("kCGSSessionOnConsoleKey")
               and r.get("kCGSSessionUserIDKey") == uid]
    if len(matches) != 1:
        # Report counts only. Raw ioreg data can include names and hardware identifiers.
        foreground = sum(bool(r.get("kCGSSessionOnConsoleKey")) for r in rows)
        own = sum(r.get("kCGSSessionUserIDKey") == uid for r in rows)
        raise ValueError(f"Keine eindeutige Sitzung. Einträge {len(rows)}, "
                         f"im Vordergrund {foreground}, für diese UID {own}, "
                         f"Treffer {len(matches)}.")
    row = matches[0]
    if row.get("CGSSessionScreenIsLocked"):
        return None
    sid = row.get("kCGSSessionIDKey")
    if type(sid) not in (int, str) or not str(sid).isdigit():
        raise ValueError("Missing session ID")
    return str(sid)


def console(uid, *, strict=False):
    if os.stat("/dev/console").st_uid != uid:
        return None
    try:
        try:
            rows = registry.users()
        except (AttributeError, OSError, ValueError, plistlib.InvalidFileException):
            raw = subprocess.check_output(["/usr/sbin/ioreg", "-n", "Root", "-d1", "-a"],
                                          timeout=1)
            rows = console_rows(raw)
        sid = identify(rows, uid)
    except Exception:
        if os.stat("/dev/console").st_uid != uid:
            return None
        raise
    return sid if os.stat("/dev/console").st_uid == uid else None


class SessionProbe:
    """Bound each wait and keep at most one registry query in flight."""
    task = None
    failed_at = None

    async def read(self, uid):
        if self.task is None:
            self.task = asyncio.create_task(asyncio.to_thread(console, uid))
        try:
            sid = await asyncio.wait_for(asyncio.shield(self.task), .25)
        except Exception as exc:
            if self.failed_at is None:
                self.failed_at = time.monotonic()
                log.warning("Console state unavailable (%s)", type(exc).__name__)
            if os.stat("/dev/console").st_uid != uid:
                return True, None
            return False, None
        finally:
            if self.task.done():
                self.task = None
        self.failed_at = None
        return True, sid


LOCK = """
import ctypes, os, sys
uid = int(sys.argv[1])
if os.getuid() != uid or os.stat('/dev/console').st_uid != uid:
    sys.exit(2)
lock = ctypes.CDLL('/System/Library/PrivateFrameworks/login.framework/Versions/A/login').SACLockScreenImmediate
lock.restype = ctypes.c_int
status = lock()
if status != 0: sys.exit("SACLockScreenImmediate: OSStatus %d" % status)
"""


def desktop(uid, *command):
    subprocess.run(["/bin/launchctl", "asuser", str(uid), "/usr/bin/sudo",
                    "-n", "-H", "-u", "#" + str(uid), "--", *command],
                   check=True, timeout=4, stdin=subprocess.DEVNULL)


def lock_screen(uid, sid, *, strict=False, valid=None):
    if console(uid, strict=strict) != sid:
        raise RuntimeError("Console changed before lock")
    if valid is not None and not valid():
        log.info("Discarding obsolete lock request")
        return
    lock_console(uid, strict=strict)


def lock_console(uid, *, strict=False):
    command = [sys.executable, "-I", "-S", "-c", LOCK, str(uid)]
    if os.getuid() == uid and os.geteuid() == uid:
        subprocess.run(command, check=True, timeout=4, stdin=subprocess.DEVNULL)
    else:
        desktop(uid, *command)
    for _ in range(20 if strict else 8):
        time.sleep(.2)
        if console(uid, strict=strict) is None:
            log.info("Console locked or switched")
            return
    raise RuntimeError("Lock NOT confirmed")


class MacMeter(Meter):
    """Retire a half-open connection, including its private QoS queue."""

    stalled_since = None
    next_reset = 0

    def close(self):
        unfinished = self.client is not None and not self.client.running
        super().close()
        if unfinished and self.journal.admissions():
            # Only HELLO_ABANDON may retry after the session disappears.
            self.on_resume()

    def step(self):
        super().step()
        now = self.clock.boottime()
        waiting = (self.access_id is not None or
                   (self.client is not None and not self.client.running) or
                   (self.client is None and (self.journal.pending() or self.journal.admissions())))
        if not waiting or not self.link._ready:
            self.stalled_since = None
        elif self.stalled_since is None:
            self.stalled_since = now
        elif now - self.stalled_since >= 1.5 and now >= self.next_reset:
            self.next_reset = now + 15
            self.stalled_since = None
            log.warning("No reply from Zeitfarm, replacing MQTT connection")
            self.on_resume()


async def serve(path):
    cfg = load_client(path)
    uid = pwd.getpwnam(cfg.user).pw_uid
    if uid < 501:
        raise ValueError("system account")
    clock = Clock()
    journal = UsageJournal.for_client(cfg, clock, state_dir=Path("/var/db/zeitfarm/usage"),
                                      boot_id=read_boot_id())
    link = MqttLink(BrokerSettings(**cfg.broker))
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    jobs = {}

    def schedule(key, fn, *args):
        for name, job in list(jobs.items()):
            if job.done():
                del jobs[name]
        if key in jobs and not jobs[key].done():
            return

        async def run():
            try:
                await asyncio.to_thread(fn, *args)
            except Exception:
                log.exception("%s failed", key)
        jobs[key] = asyncio.create_task(run())

    def deny(sid, reason):
        log.warning("Denied %s, enforce=%s", reason, cfg.enforce)
        if cfg.enforce:
            def guarded_lock():
                lock_screen(uid, sid, valid=lambda: (
                    not stop.is_set() and meter.session == sid and
                    meter.denied == sid and meter.denial_reason == reason))
            schedule("lock", guarded_lock)

    menu = MenuProcess(uid)
    notices = Notices(uid, menu.banner)

    def report_denial(title, body):
        notices.denied(meter.denial_reason)

    def reconnect():
        if stop.is_set():
            return
        old = meter.link
        fresh = MqttLink(old.settings)
        meter.stalled_since = None
        meter.link = fresh
        if meter.client is not None:
            meter.client.link = fresh
        meter.access_id = None
        meter.access_next_at = meter.access_until = 0.0
        schedule(("retire", id(old)), old.stop)
        start(fresh)

    meter = MacMeter(cfg, clock, link, not cfg.enforce, deny, notices.notify,
                  urgent_notification=notices.urgent, journal=journal,
                  denial_notification=report_denial, preflight=True, on_resume=reconnect)

    def receive(source, topic, payload):
        if source is meter.link and not stop.is_set():
            try:
                meter.receive(topic, payload)
            except (ValueError, KeyError):
                log.exception("Invalid response")

    def subscribed(source):
        if source is meter.link and not stop.is_set():
            meter.subscription_ready()

    def start(source):
        source.subscribe(wire.topic_down(cfg.child, cfg.device),
                         lambda t, p: loop.call_soon_threadsafe(receive, source, t, p))
        source.start_persistent(on_ready=lambda: loop.call_soon_threadsafe(subscribed, source))

    start(link)
    receipt = path.with_name("running.json")
    try:
        state = {"pid": os.getpid(), "boot": journal.boot_id, "enforce": cfg.enforce,
                 "version": VERSION}
        ready = False
        probe = SessionProbe()
        retry_lock = 0
        while not stop.is_set():
            known, sid = await probe.read(uid)
            if not known and time.monotonic() - probe.failed_at >= 3:
                # Do not keep charging an unverifiable desktop. The lock helper
                # independently checks foreground UID immediately before locking.
                if cfg.enforce and time.monotonic() >= retry_lock:
                    retry_lock = time.monotonic() + 5
                    schedule("lock", lock_console, uid)
                known, sid = True, None
            if sid and sid != meter.session:
                meter.last_denial_notice = None
            meter.observe(known, SimpleNamespace(id=sid) if sid else None)
            meter.step()
            menu.tick(meter, meter.link._ready)  # MQTT subscription acknowledged
            if not ready and not stop.is_set():
                atomic_write(receipt, json.dumps(state).encode())
                setup_status.publish(cfg.user, uid, cfg.enforce, state)
                log.info("Monitoring %s, enforce=%s, pid=%s, version=%s",
                         cfg.user, cfg.enforce, os.getpid(), VERSION)
                ready = True
            try:
                await asyncio.wait_for(stop.wait(), .5)
            except asyncio.TimeoutError:
                pass
    finally:
        stop.set()
        menu.close()
        notices.close()
        try:
            receipt.unlink(missing_ok=True)
        except OSError:
            log.exception("Could not remove running.json")
        meter.close()
        if meter.return_client is not None:
            journal.finalize(meter.return_client)
        meter._flush_usage(force=True)
        meter._flush_admissions(force=True)
        await asyncio.to_thread(meter.link.stop)
        journal.close()
        await asyncio.gather(*jobs.values())
