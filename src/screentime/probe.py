"""``screentime-probe`` – observe logind, change nothing.

This is the Gate 0.1 instrument (DESIGN §8, §10): it records what sessions
exist, who owns them, and how their ``Active``, ``State``, ``IdleHint`` and
``LockedHint`` properties move over time, together with all three clocks.  Its
job is to make the facts that the real enforcement will later depend on
visible and measurable — not to enforce anything.

It installs no service, changes no PAM configuration, publishes nothing, and
touches no network.

Output is JSON Lines, one file per UTC day:

    /var/log/screentime-probe/probe-YYYYMMDD.jsonl

The record schema is documented in docs/probe-format.md.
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

import argparse
import errno
import json
import os
import signal
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import __version__, clock, logind

SCHEMA = 1
DEFAULT_OUTPUT = "/var/log/screentime-probe"
DEFAULT_INTERVAL = 2.0
DEFAULT_HEARTBEAT = 300.0
DEFAULT_KEEP_DAYS = 30

# Properties whose change is worth a record of its own.  Volatile bookkeeping
# (idle timestamps, session leader PIDs) is stored but does not trigger a
# record: it churns without telling us anything about someone's screen time.
CHANGE_KEYS = (
    "user",
    "uid",
    "seat",
    "tty",
    "display",
    "remote",
    "service",
    "type",
    "klass",
    "active",
    "state",
    "idle_hint",
    "locked_hint",
)

SUSPEND_THRESHOLD = 0.5


def utc_stamp(moment: datetime | None = None) -> str:
    moment = moment or datetime.now(timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def utc_day(moment: datetime | None = None) -> str:
    return (moment or datetime.now(timezone.utc)).strftime("%Y%m%d")


class Writer:
    """Append-only JSONL writer with daily rotation and benign permissions."""

    def __init__(self, directory: str | Path | None, stream=None) -> None:
        self.directory = Path(directory) if directory else None
        self.stream = stream
        self._handle = None
        self._day = None

    def _open(self) -> None:
        if self.directory is None or self.stream is not None:
            return
        self.directory.mkdir(parents=True, exist_ok=True)
        day = utc_day()
        if day == self._day and self._handle is not None:
            return
        if self._handle is not None:
            self._handle.close()
        path = self.directory / f"probe-{day}.jsonl"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o640)
        self._handle = os.fdopen(fd, "a", encoding="utf-8")
        self._day = day

    def write(self, record: dict) -> None:
        self._open()
        line = json.dumps(record, ensure_ascii=False, sort_keys=True)
        if self.stream is not None:
            self.stream.write(line + "\n")
            self.stream.flush()
        elif self._handle is not None:
            self._handle.write(line + "\n")
            self._handle.flush()
            os.fsync(self._handle.fileno())

    def close(self) -> None:
        if self._handle is not None:
            self._handle.close()
            self._handle = None


def prune(directory: str | Path, keep_days: int) -> int:
    """Delete probe files older than ``keep_days``.  Returns files removed."""
    if keep_days <= 0:
        return 0
    cutoff = time.time() - keep_days * 86400
    removed = 0
    for path in sorted(Path(directory).glob("probe-*.jsonl")):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
                removed += 1
        except OSError:
            continue
    return removed


def diff_sessions(
    previous: dict[str, logind.Session], current: dict[str, logind.Session]
) -> dict[str, dict]:
    """Describe what changed between two snapshots.

    Returns ``{session_id: {"appeared"|"vanished"|"changed": ...}}``; an empty
    dict means "nothing that matters changed".
    """
    changes: dict[str, dict] = {}
    for key, session in current.items():
        if key not in previous:
            changes[key] = {"event": "appeared"}
            continue
        before = previous[key].as_dict()
        after = session.as_dict()
        delta = {
            name: {"from": before[name], "to": after[name]}
            for name in CHANGE_KEYS
            if before.get(name) != after.get(name)
        }
        if delta:
            changes[key] = {"event": "changed", "fields": delta}
    for key in previous:
        if key not in current:
            changes[key] = {"event": "vanished"}
    return changes


def build_record(
    kind: str,
    seq: int,
    clocks: clock.ClockSample,
    snapshot: dict[str, logind.Session] | None = None,
    **extra,
) -> dict:
    record = {
        "schema": SCHEMA,
        "kind": kind,
        "seq": seq,
        "ts": utc_stamp(),
        "clocks": clocks.as_dict(),
    }
    if snapshot is not None:
        record["sessions"] = {
            key: session.as_dict() for key, session in sorted(snapshot.items())
        }
    record.update(extra)
    return record


class Probe:
    def __init__(self, options: argparse.Namespace, writer: Writer) -> None:
        self.options = options
        self.writer = writer
        self.seq = 0
        self.previous: dict[str, logind.Session] = {}
        # Seeded at construction: starting from 0.0 made the first periodic
        # snapshot a heartbeat, two seconds after the run began.
        self.last_heartbeat = time.monotonic()
        self.last_clocks: clock.ClockSample | None = None
        self.running = True
        self.errors_emitted = 0

    def next_seq(self) -> int:
        self.seq += 1
        return self.seq

    def error(self, message: str, exc: BaseException | None = None) -> None:
        # Log every error in the first minutes, then throttle: a missing
        # logind would otherwise fill the disk.
        self.errors_emitted += 1
        if self.errors_emitted > 20 and self.errors_emitted % 100 != 0:
            return
        self.writer.write(
            build_record(
                "error",
                self.next_seq(),
                clock.sample(self.options.boot_id_path),
                message=message,
                exception=None if exc is None else f"{type(exc).__name__}: {exc}",
                errors_so_far=self.errors_emitted,
            )
        )

    def observe(self, reason: str, clocks: clock.ClockSample) -> None:
        try:
            snapshot = logind.sessions()
        except logind.LogindError as exc:
            self.error("logind unavailable", exc)
            return
        if not self.options.all_sessions:
            snapshot = {
                key: session
                for key, session in snapshot.items()
                if session.is_graphical
            }
        changes = diff_sessions(self.previous, snapshot)
        self.previous = snapshot
        if not changes and reason == "periodic":
            return
        self.writer.write(
            build_record(
                "snapshot",
                self.next_seq(),
                clocks,
                snapshot=snapshot,
                reason=reason,
                changes=changes,
                loginctl=logind.LOGINCTL,
            )
        )

    def loop(self) -> int:
        options = self.options
        if not logind.available():
            self.error("loginctl not found on PATH")
            if options.once:
                return 2
        self.writer.write(
            build_record(
                "start",
                self.next_seq(),
                clock.sample(options.boot_id_path),
                version=__version__,
                interval=options.interval,
                heartbeat=options.heartbeat,
                output=str(options.output) if options.output else "stdout",
                pid=os.getpid(),
                user=os.environ.get("USER", ""),
                euid=os.geteuid(),
            )
        )
        if options.prune:
            prune(options.output, options.keep_days)
        started = time.monotonic()
        while self.running:
            clocks = clock.sample(options.boot_id_path)
            reason = "periodic"
            if self.seq <= 1:
                reason = "start"
            elif self.last_clocks is not None:
                gap = clock.compare(self.last_clocks, clocks)
                if gap.boot_changed or gap.suspend_seconds >= SUSPEND_THRESHOLD:
                    # Monotonic pause = suspend; boottime keeps running, so a
                    # lease deadline computed on boottime cannot be revived.
                    self.writer.write(
                        build_record(
                            "clock_gap",
                            self.next_seq(),
                            clocks,
                            monotonic_delta=round(gap.monotonic_delta, 3),
                            boottime_delta=round(gap.boottime_delta, 3),
                            suspend_seconds=round(gap.suspend_seconds, 3),
                            boot_changed=gap.boot_changed,
                        )
                    )
                    reason = "resume"
            if reason == "periodic" and time.monotonic() - self.last_heartbeat >= options.heartbeat:
                reason = "heartbeat"
            self.observe(reason, clocks)
            self.last_clocks = clocks
            if reason == "heartbeat":
                self.last_heartbeat = time.monotonic()
            if options.once:
                break
            deadline = time.monotonic() + options.interval
            while self.running and time.monotonic() < deadline:
                time.sleep(min(0.2, max(0.0, deadline - time.monotonic())))
        self.writer.write(
            build_record(
                "stop",
                self.next_seq(),
                clock.sample(options.boot_id_path),
                uptime=round(time.monotonic() - started, 3),
                records=self.seq,
                signal=options.stop_signal,
            )
        )
        return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="screentime-probe",
        description=(
            "Observe logind session state and record it as JSON Lines. "
            "Changes nothing; installs no service."
        ),
    )
    parser.add_argument(
        "-o", "--output", default=DEFAULT_OUTPUT,
        help=f"directory for probe-YYYYMMDD.jsonl (default: {DEFAULT_OUTPUT})",
    )
    parser.add_argument(
        "-i", "--interval", type=float, default=DEFAULT_INTERVAL,
        help=f"seconds between samples (default: {DEFAULT_INTERVAL})",
    )
    parser.add_argument(
        "--heartbeat", type=float, default=DEFAULT_HEARTBEAT,
        help="seconds between unchanged periodic snapshots (default: 300)",
    )
    parser.add_argument(
        "--once", action="store_true",
        help="write one snapshot and exit",
    )
    parser.add_argument(
        "--stdout", action="store_true",
        help="write to standard output instead of a file",
    )
    parser.add_argument(
        "--all-sessions", action="store_true",
        help="include non-graphical sessions (tty, ssh) in observations",
    )
    parser.add_argument(
        "--keep-days", type=int, default=DEFAULT_KEEP_DAYS,
        help=f"delete probe files older than this many days (default: {DEFAULT_KEEP_DAYS})",
    )
    parser.add_argument(
        "--no-prune", dest="prune", action="store_false",
        help="do not delete old probe files",
    )
    parser.add_argument(
        "--boot-id-path", default=clock.BOOT_ID_PATH,
        help=argparse.SUPPRESS,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    options = parse_args(argv)
    if options.interval <= 0:
        print("screentime-probe: --interval must be positive", file=sys.stderr)
        return 2
    writer = Writer(None if options.stdout else options.output, stream=sys.stdout if options.stdout else None)
    probe = Probe(options, writer)
    probe.options.stop_signal = "shutdown"

    def handle(signum: int, _frame) -> None:
        probe.running = False
        probe.options.stop_signal = signal.Signals(signum).name

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, handle)
    try:
        return probe.loop()
    except PermissionError as exc:
        print(f"screentime-probe: cannot write output: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        if exc.errno == errno.ENOSPC:
            print("screentime-probe: no space left on device", file=sys.stderr)
            return 1
        raise
    finally:
        writer.close()


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
