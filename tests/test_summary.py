# Copyright (C) 2026 Dr. Peter Pöml
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for tools/probe-summary.py against synthetic probe output."""

import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location(
    "probe_summary", ROOT / "tools" / "probe-summary.py"
)
summary = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(summary)


def record(kind, mono=0.0, boot="boot-a", rt=None, **extra):
    data = {
        "schema": 1,
        "kind": kind,
        "seq": 1,
        "ts": "2026-12-06T10:00:00.000000+00:00",
        "clocks": {
            "realtime": mono if rt is None else rt,
            "monotonic": mono,
            "boottime": mono,
            "boot_id": boot,
        },
    }
    data.update(extra)
    return data


def session(sid, locked=False, active=True, user="kid"):
    return {
        "id": int(sid),
        "uid": 1000,
        "user": user,
        "seat": "seat0",
        "tty": None,
        "display": ":0",
        "remote": False,
        "remote_host": None,
        "service": "gdm-password",
        "type": "wayland",
        "klass": "user",
        "active": active,
        "state": "active" if active else "online",
        "idle_hint": False,
        "idle_since_monotonic": None,
        "locked_hint": locked,
        "leader": 1234,
        "is_greeter": False,
        "is_graphical": True,
    }


class Files:
    def __init__(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)

    def write(self, name, records):
        path = self.root / name
        with path.open("w", encoding="utf-8") as handle:
            for item in records:
                handle.write(json.dumps(item) + "\n")
        return path

    def cleanup(self):
        self.dir.cleanup()


class LockEpisodes(unittest.TestCase):
    def run_records(self, records):
        files = Files()
        try:
            path = files.write("probe-20261206.jsonl", records)
            return summary.summarise(summary.iter_records([path]))
        finally:
            files.cleanup()

    def test_one_cycle_is_measured(self):
        report = self.run_records(
            [
                record("start", 100.0),
                record("snapshot", 110.0, sessions={"2": session("2")}),
                record("snapshot", 120.0, sessions={"2": session("2", locked=True)}),
                record("snapshot", 200.0, sessions={"2": session("2", locked=False)}),
                record("stop", 210.0, uptime=110.0, records=5, signal="SIGTERM"),
            ]
        )
        self.assertEqual(report["lock_lengths"], [80.0])
        self.assertEqual(report["days"][0]["lock_cycles"], 1)
        self.assertEqual(report["days"][0]["sessions"], 1)

    def test_already_locked_at_first_sighting(self):
        report = self.run_records(
            [
                record("snapshot", 100.0, sessions={"2": session("2", locked=True)}),
                record("snapshot", 130.0, sessions={"2": session("2", locked=False)}),
            ]
        )
        self.assertEqual(report["lock_lengths"], [30.0])

    def test_boot_change_does_not_produce_a_negative_interval(self):
        report = self.run_records(
            [
                record("snapshot", 90000.0, sessions={"2": session("2", locked=True)}),
                record("clock_gap", 5.0, boot="boot-b", boot_changed=True, suspend_seconds=0.0),
                record("snapshot", 10.0, boot="boot-b", sessions={"2": session("2", locked=False)}),
            ]
        )
        self.assertEqual(report["lock_lengths"], [])
        self.assertEqual(report["open_at_end"], 0)

    def test_stop_closes_an_open_lock(self):
        report = self.run_records(
            [
                record("snapshot", 100.0, sessions={"2": session("2", locked=True)}),
                record("stop", 160.0, uptime=60.0, records=2, signal="SIGTERM"),
            ]
        )
        self.assertEqual(report["lock_lengths"], [])
        self.assertEqual(report["open_at_end"], 0)

    def test_unlock_after_reboot_without_gap_record_is_dropped(self):
        report = self.run_records(
            [
                record("snapshot", 5000.0, sessions={"2": session("2", locked=True)}),
                record("snapshot", 7.0, boot="boot-b", sessions={"2": session("2", locked=False)}),
            ]
        )
        self.assertEqual(report["lock_lengths"], [])

    def test_vanished_while_locked_is_not_a_cycle(self):
        report = self.run_records(
            [
                record("snapshot", 100.0, sessions={"2": session("2", locked=True)}),
                record("snapshot", 140.0, sessions={}),
            ]
        )
        self.assertEqual(report["lock_lengths"], [])
        self.assertEqual(report["days"][0]["lock_cycles"], 1)


class Unclear(unittest.TestCase):
    def collect(self, records, lease=60.0):
        files = Files()
        try:
            path = files.write("probe-20261206.jsonl", records)
            return summary.summarise(summary.iter_records([path]), lease_seconds=lease)["unclear"]
        finally:
            files.cleanup()

    def test_vanished_active_unlocked(self):
        result = self.collect(
            [
                record("snapshot", 100.0, sessions={"2": session("2")}),
                record("snapshot", 110.0, sessions={}),
            ]
        )
        self.assertEqual(result.get("vanished_active_unlocked"), 1)

    def test_vanished_while_locked_is_not_unclear(self):
        result = self.collect(
            [
                record("snapshot", 100.0, sessions={"2": session("2", locked=True)}),
                record("snapshot", 110.0, sessions={}),
            ]
        )
        self.assertNotIn("vanished_active_unlocked", result)

    def test_a_vanish_is_counted_once(self):
        result = self.collect(
            [
                record("snapshot", 100.0, sessions={"2": session("2")}),
                record("snapshot", 110.0, sessions={}),
                record("snapshot", 120.0, sessions={}),
                record("snapshot", 130.0, sessions={}),
            ]
        )
        self.assertEqual(result.get("vanished_active_unlocked"), 1)

    def test_two_sessions_vanishing_together(self):
        result = self.collect(
            [
                record("snapshot", 100.0, sessions={"2": session("2"), "3": session("3")}),
                record("snapshot", 110.0, sessions={}),
            ]
        )
        self.assertEqual(result.get("vanished_active_unlocked"), 2)

    def test_suspend_beyond_lease(self):
        result = self.collect(
            [
                record("snapshot", 100.0, sessions={"2": session("2")}),
                record("clock_gap", 103.0, suspend_seconds=600.0, boot_changed=False),
                record("clock_gap", 110.0, suspend_seconds=5.0, boot_changed=False),
            ]
        )
        self.assertEqual(result.get("suspend_beyond_lease"), 1)

    def test_boot_change_counted(self):
        result = self.collect(
            [record("clock_gap", 5.0, boot="boot-b", boot_changed=True, suspend_seconds=0.0)]
        )
        self.assertEqual(result.get("boot_change"), 1)


class Robustness(unittest.TestCase):
    def test_truncated_last_line_is_skipped_with_a_warning(self):
        files = Files()
        try:
            path = files.root / "probe-20261206.jsonl"
            path.write_text(
                json.dumps(record("snapshot", 100.0, sessions={"2": session("2")})) + "\n"
                + '{"schema": 1, "kind": "snap',
                encoding="utf-8",
            )
            stderr = io.StringIO()
            import contextlib

            with contextlib.redirect_stderr(stderr):
                report = summary.summarise(summary.iter_records([path]))
            self.assertEqual(report["days"][0]["records"], 1)
            self.assertIn("probe-20261206.jsonl:2", stderr.getvalue())
        finally:
            files.cleanup()

    def test_missing_file_is_reported_not_fatal(self):
        import contextlib

        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            report = summary.summarise(
                summary.iter_records([Path("/nonexistent/probe-20260101.jsonl")])
            )
        self.assertEqual(report["days"], [])
        self.assertIn("No such file", stderr.getvalue())

    def test_day_comes_from_filename(self):
        files = Files()
        try:
            path = files.write("probe-20261231.jsonl", [record("snapshot", 1.0)])
            report = summary.summarise(summary.iter_records([path]))
            self.assertEqual(report["days"][0]["day"], "2026-12-31")
        finally:
            files.cleanup()

    def test_unknown_kinds_are_counted_but_ignored(self):
        files = Files()
        try:
            path = files.write(
                "probe-20261206.jsonl",
                [record("heartbeat"), record("snapshot", 5.0)],
            )
            report = summary.summarise(summary.iter_records([path]))
            self.assertEqual(report["days"][0]["records"], 2)
        finally:
            files.cleanup()


class Rendering(unittest.TestCase):
    def test_report_renders_and_mentions_thin_coverage(self):
        files = Files()
        try:
            path = files.write(
                "probe-20261206.jsonl",
                [
                    record("snapshot", 100.0, sessions={"2": session("2", locked=True)}),
                    record("snapshot", 200.0, sessions={"2": session("2", locked=False)}),
                ],
            )
            report = summary.summarise(summary.iter_records([path]))
            buffer = io.StringIO()
            summary.render(report, buffer)
            text = buffer.getvalue()
            self.assertIn("H1  lock duration", text)
            self.assertIn("median 1.7min", text)
            self.assertIn("coverage too thin", text)
        finally:
            files.cleanup()

    def test_probe_hours_are_not_double_counted(self):
        files = Files()
        try:
            path = files.write(
                "probe-20261206.jsonl",
                [
                    record("start", 0.0),
                    record("snapshot", 1800.0, sessions={}),
                    record("stop", 3600.0, uptime=3600.0),
                ],
            )
            report = summary.summarise(summary.iter_records([path]))
            self.assertAlmostEqual(report["days"][0]["probe_hours"], 1.0, places=6)
        finally:
            files.cleanup()

    def test_lock_first_seen_on_resume_has_unknown_start(self):
        files = Files()
        try:
            path = files.write(
                "probe-20261206.jsonl",
                [
                    record("snapshot", 0.0, sessions={"1": session(1)}),
                    record("clock_gap", 3.0, suspend_seconds=600.0),
                    record("snapshot", 6.0, reason="resume", sessions={"1": session(1, locked=True)}),
                    record("snapshot", 19.0, sessions={"1": session(1)}),
                ],
            )
            report = summary.summarise(summary.iter_records([path]))
            self.assertEqual(report["lock_start_unknown"], 1)
            self.assertEqual(report["lock_lengths"], [])
        finally:
            files.cleanup()

    def test_probe_hours_include_suspended_time(self):
        """MONOTONIC stops while suspended, so coverage cannot be read from it.

        Wall clock keeps running through a suspend, and the suspend hours are
        reported separately. Coverage is the span the probe was around for.
        """
        files = Files()
        try:
            path = files.write(
                "probe-20261206.jsonl",
                [
                    record("start", 0.0),
                    record(
                        "clock_gap",
                        3.0,
                        rt=274.0,
                        boottime_delta=274.0,
                        monotonic_delta=3.0,
                        suspend_seconds=271.0,
                    ),
                    record("stop", 8.0, rt=400.0, uptime=8.0),
                ],
            )
            report = summary.summarise(summary.iter_records([path]))
            self.assertAlmostEqual(report["days"][0]["probe_hours"], 400 / 3600, places=6)
        finally:
            files.cleanup()

    def test_overlapping_files_are_not_counted_twice(self):
        files = Files()
        try:
            records = [
                record("snapshot", 100.0, sessions={"2": session("2")}),
                record("snapshot", 400.0, sessions={"2": session("2", locked=True)}),
                record("snapshot", 500.0, sessions={"2": session("2")}),
            ]
            first = files.write("probe-20261206.jsonl", records)
            second = files.write("probe-20261206-copy.jsonl", records)
            report = summary.summarise(summary.iter_records([first, second]))
            self.assertEqual(report["days"][0]["records"], 3)
            self.assertEqual(report["days"][0]["lock_cycles"], 1)
        finally:
            files.cleanup()

    def test_empty_input(self):
        buffer = io.StringIO()
        summary.render({"days": [], "lock_lengths": [], "open_at_end": 0,
                        "unclear": {}, "lease_seconds": 60}, buffer)
        self.assertEqual(buffer.getvalue(), "no records\n")

    def test_percentiles(self):
        self.assertIsNone(summary.percentile([], 0.5))
        self.assertEqual(summary.percentile([42], 0.9), 42)
        self.assertAlmostEqual(summary.percentile([0, 10], 0.5), 5.0)
        self.assertAlmostEqual(summary.percentile([0, 1, 2, 3, 4], 0.9), 3.6)


if __name__ == "__main__":
    unittest.main()
