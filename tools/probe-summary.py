#!/usr/bin/env python3
"""Summarise ``screentime-probe`` output for the design measurements H1-H5.

Reads one or more ``probe-YYYYMMDD.jsonl`` files and reports, per UTC day:

  H1  how long a screen stays locked (distribution, not just a mean)
  H2  lock/unlock cycles per day -- the input to the lease budget
  H3  suspends per day and suspended hours
  H4  cases where consumption is unclear under an assumed lease length
  H5  records and bytes per day

Nothing here is part of the installed program: this is a bench tool. It reads
only, never writes, and does not care which machine the files came from.

    tools/probe-summary.py /var/log/screentime-probe/*.jsonl
    tools/probe-summary.py --json --assume-lease 60 probe-*.jsonl

The numbers are only as good as the data. A day in which the probe was not
running is not a day without screen time, so days with few records are flagged.
"""

# Copyright (C) 2026 Dr. Peter Pöml
#
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

SCHEMA = 1
COMPARABLE_FIELDS = ("active", "state", "locked_hint")


class Record:
    """One parsed line, with the file and line number it came from."""

    __slots__ = ("kind", "day", "mono", "boot", "rt", "data", "where")

    def __init__(self, data, where):
        self.data = data
        self.where = where
        self.kind = data.get("kind")
        clocks = data.get("clocks") or {}
        self.mono = clocks.get("monotonic")
        self.boot = clocks.get("boot_id")
        self.rt = clocks.get("realtime")
        self.day = where.day

    def __repr__(self):  # pragma: no cover - debugging aid
        return f"<Record {self.kind} {self.where}>"


class Where:
    """Provenance: which file, which line, and the UTC day it belongs to."""

    __slots__ = ("path", "line", "day")

    def __init__(self, path, line, day):
        self.path = path
        self.line = line
        self.day = day

    def __str__(self):
        return f"{self.path}:{self.line}"


def day_of(path: Path, data: dict) -> str:
    """The UTC day a record belongs to.

    Taken from the file name, which the probe derives from the UTC day, and
    preferred over ``ts``: a file named for the 4th may legitimately contain
    the tail of the 3rd if it was written just after midnight.
    """
    name = path.name
    if name.startswith("probe-") and name.endswith(".jsonl"):
        stamp = name[len("probe-") : -len(".jsonl")]
        if len(stamp) == 8 and stamp.isdigit():
            return f"{stamp[0:4]}-{stamp[4:6]}-{stamp[6:8]}"
    ts = data.get("ts") or ""
    return ts[:10] or "unknown"


def load(paths):
    """Yield records in file order; report malformed lines, do not raise.

    A probe that was killed mid-write leaves a truncated last line. Losing that
    line is acceptable; refusing to summarise the day is not.
    """
    problems = []
    for path in paths:
        path = Path(path)
        try:
            handle = path.open("r", encoding="utf-8", errors="replace")
        except OSError as exc:
            problems.append(f"{path}: {exc.strerror}")
            continue
        with handle:
            for number, line in enumerate(handle, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                except json.JSONDecodeError as exc:
                    problems.append(f"{path}:{number}: {exc.msg}")
                    continue
                if not isinstance(data, dict) or "kind" not in data:
                    problems.append(f"{path}:{number}: not a probe record")
                    continue
                schema = data.get("schema")
                if schema is not None and schema != SCHEMA:
                    problems.append(f"{path}:{number}: schema {schema}, expected {SCHEMA}")
                yield Record(data, Where(path, number, day_of(path, data)))
    yield from problems  # type: ignore[misc]


def iter_records(paths):
    """Yield records, dropping exact duplicates.

    Overlapping files are normal: the probe appends to one file per day, so a
    run that is resumed, or a file that is sent twice, contains the same
    records again. Counting them twice would inflate every total, so identical
    record text is emitted once.
    """
    problems = []
    seen = set()
    for item in load(paths):
        if isinstance(item, str):
            problems.append(item)
        else:
            key = json.dumps(item.data, sort_keys=True, separators=(",", ":"))
            if key in seen:
                continue
            seen.add(key)
            yield item
    sys.stderr.write("".join(f"warning: {p}\n" for p in problems))


def sessions_of(record):
    sessions = record.data.get("sessions")
    return sessions if isinstance(sessions, dict) else {}


def locked_during_suspend(record):
    """Whether a lock was first seen on the snapshot taken right after a resume.

    The screen is locked on the way into suspend, so on resume ``locked_hint``
    is already true. The moment it turned true is not in the log: the lock may
    have been there for hours before the machine slept, or have been set by the
    suspend itself. Such an episode has a known end and an unknown start.
    """
    return record.data.get("reason") == "resume"


def lock_episodes(records):
    """Derive lock intervals from ``locked_hint`` transitions.

    An episode opens when a session's ``locked_hint`` turns true, and closes
    when it turns false, when the session vanishes, or when the probe stops.
    Episodes are only closed with time values from the same boot: after a
    reboot, monotonic restarts, and an interval across that boundary would be
    a negative number pretending to be measurement.

    Returns (episodes, open_at_end). Each episode is a dict with the session,
    day, seconds and how it ended.
    """
    episodes = []
    state = {}  # session id -> {locked, since, boot, day, session}
    last = {}  # session id -> session object, for vanished-while-locked

    def close(sid, seconds, how, day):
        entry = state.pop(sid)
        episodes.append(
            {
                "session": sid,
                "user": (entry["session"] or {}).get("user"),
                "day": entry["day"],
                "seconds": max(0.0, seconds),
                "ended": how,
                "start_known": entry.get("known", True),
            }
        )

    for record in records:
        if record.kind == "clock_gap":
            # A boot change invalidates every open interval.
            if record.data.get("boot_changed"):
                for sid in list(state):
                    close(sid, 0.0, "boot", state[sid]["day"])
            continue
        if record.kind == "stop":
            for sid in list(state):
                entry = state[sid]
                if entry["since"] is not None and record.mono is not None:
                    close(sid, record.mono - entry["since"], "stop", record.day)
                else:
                    close(sid, 0.0, "stop", record.day)
            continue
        if record.kind != "snapshot":
            continue

        sessions = sessions_of(record)
        for sid, session in sessions.items():
            previous = state.get(sid)
            locked = bool(session.get("locked_hint"))
            if previous is None:
                if locked:
                    state[sid] = {
                        "locked": True,
                        "since": record.mono,
                        "boot": record.boot,
                        "day": record.day,
                        "session": session,
                        "known": not locked_during_suspend(record),
                    }
                continue
            previous["session"] = session
            if locked == previous["locked"]:
                continue
            if locked:
                previous["locked"] = True
                previous["since"] = record.mono
                previous["boot"] = record.boot
                previous["day"] = record.day
                previous["known"] = not locked_during_suspend(record)
            else:
                same_boot = previous["boot"] == record.boot
                if same_boot and previous["since"] is not None and record.mono is not None:
                    close(sid, record.mono - previous["since"], "unlock", record.day)
                else:
                    # Without a common clock origin the interval is unknown,
                    # which is not the same as zero seconds.
                    close(sid, 0.0, "unknown_boot", record.day)

        for sid in list(state):
            if sid not in sessions:
                entry = state[sid]
                close(sid, 0.0, "vanished", record.day)
                last[sid] = entry["session"]
        for sid, session in sessions.items():
            last[sid] = session

    return episodes, state


def unclear_cases(records, lease_seconds):
    """Count the ways a lease could expire unobserved (H4).

    A renewal every ``lease_seconds`` is assumed. Consumption becomes unclear
    when:

    * a session vanishes while active and unlocked -- power cut, crash, or the
      user logged out with work in flight;
    * the machine suspends for longer than a lease -- the deadline passes while
      nothing can renew it. Reported separately, because on resume the correct
      behaviour is a hard lock, and that is a design decision rather than a
      fault;
    * the probe itself was not running across a boot.

    These are upper bounds, not measurements of harm: a vanished unlocked
    session may well have been an ordinary, orderly logout.
    """
    counts = defaultdict(int)
    last_seen = {}
    for record in records:
        if record.kind == "clock_gap":
            gap = record.data.get("suspend_seconds") or 0.0
            if gap > lease_seconds:
                counts["suspend_beyond_lease"] += 1
            if record.data.get("boot_changed"):
                counts["boot_change"] += 1
            continue
        if record.kind != "snapshot":
            continue
        sessions = sessions_of(record)
        for sid, session in sessions.items():
            last_seen[sid] = session
        for sid in list(last_seen):
            if sid in sessions:
                continue
            session = last_seen.pop(sid)
            if session.get("active") and not session.get("locked_hint"):
                counts["vanished_active_unlocked"] += 1
    return dict(counts)


def summarise(records, lease_seconds=60.0):
    records = list(records)
    episodes, open_at_end = lock_episodes(records)
    per_day = defaultdict(
        lambda: {
            "records": 0,
            "bytes": 0,
            "sessions": set(),
            "lock_cycles": 0,
            "suspends": 0,
            "suspend_seconds": 0.0,
            "errors": 0,
            "probe_hours": 0.0,
        }
    )
    first = {}
    last = {}
    days_seen = set()

    for record in records:
        day = record.day
        days_seen.add(day)
        bucket = per_day[day]
        bucket["records"] += 1
        if record.rt is not None:
            first.setdefault(day, record.rt)
            last[day] = record.rt
        if record.kind == "snapshot":
            for sid, session in sessions_of(record).items():
                bucket["sessions"].add((sid, session.get("user")))
        elif record.kind == "error":
            bucket["errors"] += 1
        elif record.kind == "clock_gap":
            gap = record.data.get("suspend_seconds") or 0.0
            if gap > 0.5:
                bucket["suspends"] += 1
                bucket["suspend_seconds"] += gap

    for day, start in first.items():
        end = last.get(day, start)
        per_day[day]["probe_hours"] += max(0.0, end - start) / 3600.0

    for episode in episodes:
        per_day[episode["day"]]["lock_cycles"] += 1

    sizes = defaultdict(int)
    for record in records:
        try:
            sizes[record.day] += len(json.dumps(record.data, separators=(",", ":")))
        except (TypeError, ValueError):  # uncontemplated, but do not crash a report
            pass

    lengths = [
        e["seconds"] for e in episodes if e["ended"] == "unlock" and e["start_known"]
    ]
    days = []
    for day in sorted(per_day):
        bucket = per_day[day]
        bucket["sessions"] = len(bucket["sessions"])
        bucket["bytes"] = sizes[day]
        bucket["lock_seconds"] = sum(
            e["seconds"] for e in episodes if e["day"] == day and e["ended"] == "unlock"
        )
        days.append({"day": day, **bucket})

    return {
        "days": days,
        "lock_lengths": lengths,
        "lock_start_unknown": sum(1 for e in episodes if not e["start_known"]),
        "open_at_end": len(open_at_end),
        "unclear": unclear_cases(records, lease_seconds),
        "lease_seconds": lease_seconds,
    }


def percentile(values, fraction):
    """Linear-interpolated percentile; returns None for an empty list."""
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def fmt_seconds(seconds):
    if seconds is None:
        return "-"
    seconds = float(seconds)
    if seconds < 90:
        return f"{seconds:.0f}s"
    if seconds < 5400:
        return f"{seconds / 60:.1f}min"
    return f"{seconds / 3600:.2f}h"


def render(report, stream=sys.stdout):
    write = stream.write
    days = report["days"]
    if not days:
        write("no records\n")
        return

    write("Screentime probe summary\n")
    write("=======================\n\n")
    write(
        f"{'day':<12}{'recs':>7}{'sess':>6}{'cycles':>8}{'locked':>9}"
        f"{'susp':>6}{'susp hrs':>10}{'probe h':>9}{'err':>5}\n"
    )
    for day in days:
        write(
            f"{day['day']:<12}{day['records']:>7}{day['sessions']:>6}"
            f"{day['lock_cycles']:>8}{fmt_seconds(day['lock_seconds']):>9}"
            f"{day['suspends']:>6}{day['suspend_seconds'] / 3600:>10.2f}"
            f"{day['probe_hours']:>9.1f}{day['errors']:>5}\n"
        )
    total_records = sum(d["records"] for d in days)
    total_bytes = sum(d["bytes"] for d in days)
    write(
        f"\n{len(days)} day(s), {total_records} records, "
        f"{total_bytes / 1024:.1f} KiB ({total_bytes / max(1, total_records):.0f} B/record)\n"
    )

    lengths = report["lock_lengths"]
    write("\nH1  lock duration\n")
    if not lengths:
        write("    no completed lock/unlock cycle in the data\n")
    else:
        write(
            f"    {len(lengths)} cycles: median {fmt_seconds(statistics.median(lengths))}, "
            f"mean {fmt_seconds(statistics.fmean(lengths))}\n"
        )
        write(
            f"    p10 {fmt_seconds(percentile(lengths, 0.10))}, "
            f"p90 {fmt_seconds(percentile(lengths, 0.90))}, "
            f"max {fmt_seconds(max(lengths))}\n"
        )
        short = sum(1 for value in lengths if value < 60)
        write(f"    {short} of {len(lengths)} shorter than 60 s\n")
    if report["lock_start_unknown"]:
        write(
            f"    {report['lock_start_unknown']} lock(s) first seen on resume: "
            "the screen was already locked after a suspend, so the start is unknown\n"
        )
    if report["open_at_end"]:
        write(f"    {report['open_at_end']} lock(s) still open at the end of the data\n")

    write("\nH2  cycles per day\n")
    for day in days:
        hours = day["probe_hours"]
        rate = day["lock_cycles"] / hours if hours > 0.5 else None
        suffix = f"  ({rate:.1f}/h over {hours:.1f} h)" if rate is not None else "  (coverage too thin)"
        write(f"    {day['day']}: {day['lock_cycles']}{suffix}\n")

    write("\nH3  suspend\n")
    suspends = sum(d["suspends"] for d in days)
    hours = sum(d["suspend_seconds"] for d in days) / 3600
    write(f"    {suspends} suspend(s), {hours:.2f} h suspended\n")

    write(f"\nH4  unclear consumption, lease {fmt_seconds(report['lease_seconds'])}\n")
    unclear = report["unclear"]
    if not unclear:
        write("    none observed\n")
    for key, value in sorted(unclear.items()):
        write(f"    {key.replace('_', ' ')}: {value}\n")

    write("\nH5  volume\n")
    for day in days:
        write(f"    {day['day']}: {day['records']} records, {day['bytes'] / 1024:.1f} KiB\n")

    thin = [d for d in days if d["probe_hours"] < 20 and d["records"] > 0]
    if thin:
        write("\nCoverage: the probe ran less than 20 h on ")
        write(", ".join(f"{d['day']} ({d['probe_hours']:.1f} h)" for d in thin))
        write(".\nDays without coverage are not days without screen time.\n")


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="probe-summary.py",
        description="Summarise screentime-probe JSONL files for measurements H1-H5.",
    )
    parser.add_argument("files", nargs="+", type=Path, metavar="FILE")
    parser.add_argument(
        "--assume-lease",
        type=float,
        default=60.0,
        metavar="SECONDS",
        help="lease length to assume when counting unclear cases (default: 60)",
    )
    parser.add_argument("--json", action="store_true", help="emit JSON instead of a report")
    args = parser.parse_args(argv)

    missing = [str(path) for path in args.files if not path.exists()]
    if missing:
        parser.error("no such file: " + ", ".join(missing))

    report = summarise(iter_records(args.files), lease_seconds=args.assume_lease)
    if args.json:
        json.dump(report, sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
    else:
        render(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
