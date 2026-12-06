"""Tests for the feasibility probe.  Standard library only: python3 -m unittest."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from screentime import clock, logind, probe  # noqa: E402

SHOW_CHILD = """\
Id=3
User=1000
Name=lena
Seat=seat0
TTY=tty2
Display=
Remote=no
RemoteHost=
Service=gdm-password
Type=wayland
Class=user
Active=yes
State=active
IdleHint=no
IdleSinceHintMonotonic=184467
LockedHint=no
Leader=1234
"""

SHOW_GREETER = """\
Id=2
User=1000
Name=gdm
Seat=seat0
TTY=tty1
Display=
Remote=no
Service=gdm
Type=wayland
Class=greeter
Active=no
State=online
IdleHint=yes
LockedHint=yes
Leader=900
"""


def fake_session(**overrides) -> logind.Session:
    base = dict(
        id="3", uid=1000, user="lena", seat="seat0", type="wayland",
        klass="user", active=True, state="active", locked_hint=False,
        idle_hint=False, leader=1234,
    )
    base.update(overrides)
    return logind.Session(**base)


class ParseTests(unittest.TestCase):
    def test_parse_show_session(self):
        props = logind.parse_show_session(SHOW_CHILD)
        self.assertEqual(props["Name"], "lena")
        self.assertEqual(props["IdleSinceHintMonotonic"], "184467")

    def test_child_session(self):
        session = logind.session_from_properties(logind.parse_show_session(SHOW_CHILD))
        self.assertEqual(session.id, "3")
        self.assertEqual(session.uid, 1000)
        self.assertTrue(session.active)
        self.assertFalse(session.locked_hint)
        self.assertFalse(session.is_greeter)
        self.assertTrue(session.is_graphical)

    def test_uid_comes_from_user_property(self):
        # A real session has no "UID" property; logind reports the numeric
        # owner as "User", with "Name" holding the account name. Recorded
        # here because the first probe run on real hardware reported every
        # session with uid=None, and a fixture that invented UID hid it.
        real = "Id=4\nUser=1000\nName=anna\nClass=user\nActive=yes\n"
        session = logind.session_from_properties(logind.parse_show_session(real))
        self.assertEqual(session.uid, 1000)
        self.assertEqual(session.user, "anna")

    def test_greeter_session(self):
        session = logind.session_from_properties(logind.parse_show_session(SHOW_GREETER))
        self.assertTrue(session.is_greeter)
        self.assertFalse(session.active)

    def test_unknown_values_become_none(self):
        session = logind.session_from_properties({"Id": "7", "UID": "n/a", "Active": ""})
        self.assertIsNone(session.uid)
        self.assertIsNone(session.active)
        self.assertIsNone(session.locked_hint)

    def test_missing_id_is_tolerated(self):
        session = logind.session_from_properties({})
        self.assertEqual(session.id, "")


class DiffTests(unittest.TestCase):
    def test_no_change(self):
        before = {"3": fake_session()}
        after = {"3": fake_session()}
        self.assertEqual(probe.diff_sessions(before, after), {})

    def test_locked_hint_change_is_reported(self):
        before = {"3": fake_session()}
        after = {"3": fake_session(locked_hint=True, state="online")}
        changes = probe.diff_sessions(before, after)
        self.assertEqual(changes["3"]["event"], "changed")
        self.assertEqual(changes["3"]["fields"]["locked_hint"], {"from": False, "to": True})
        self.assertIn("state", changes["3"]["fields"])

    def test_appear_and_vanish(self):
        changes = probe.diff_sessions({"1": fake_session(id="1")}, {"2": fake_session(id="2")})
        self.assertEqual(changes["2"]["event"], "appeared")
        self.assertEqual(changes["1"]["event"], "vanished")

    def test_volatile_fields_do_not_trigger_change(self):
        before = {"3": fake_session()}
        after = {"3": fake_session(leader=9999, idle_since_monotonic=42)}
        self.assertEqual(probe.diff_sessions(before, after), {})


class ClockTests(unittest.TestCase):
    def test_suspend_gap_is_detected(self):
        before = clock.ClockSample(realtime=100.0, monotonic=10.0, boottime=10.0, boot_id="a")
        after = clock.ClockSample(realtime=400.0, monotonic=11.0, boottime=310.0, boot_id="a")
        gap = clock.compare(before, after)
        self.assertEqual(gap.monotonic_delta, 1.0)
        self.assertEqual(gap.boottime_delta, 300.0)
        self.assertEqual(gap.suspend_seconds, 299.0)
        self.assertFalse(gap.boot_changed)

    def test_boot_change_is_detected(self):
        before = clock.ClockSample(100.0, 10.0, 10.0, "a")
        after = clock.ClockSample(500.0, 2.0, 2.0, "b")
        self.assertTrue(clock.compare(before, after).boot_changed)

    def test_realtime_jump_does_not_create_credit(self):
        before = clock.ClockSample(100.0, 10.0, 10.0, "a")
        after = clock.ClockSample(100000.0, 20.0, 20.0, "a")
        gap = clock.compare(before, after)
        self.assertEqual(gap.suspend_seconds, 0.0)


class WriterTests(unittest.TestCase):
    def test_daily_file_permissions_and_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            writer = probe.Writer(tmp)
            writer.write({"kind": "test", "n": 1})
            writer.close()
            files = sorted(Path(tmp).glob("probe-*.jsonl"))
            self.assertEqual(len(files), 1)
            self.assertEqual(files[0].stat().st_mode & 0o777, 0o640)
            record = json.loads(files[0].read_text().strip())
            self.assertEqual(record["n"], 1)

    def test_prune_removes_old_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = Path(tmp) / "probe-20200101.jsonl"
            new = Path(tmp) / "probe-20990101.jsonl"
            old.write_text("{}\n")
            new.write_text("{}\n")
            os.utime(old, (1, 1))
            self.assertEqual(probe.prune(tmp, keep_days=30), 1)
            self.assertFalse(old.exists())
            self.assertTrue(new.exists())


class ProbeLoopTests(unittest.TestCase):
    def setUp(self):
        self.snapshots = [{"3": fake_session()}, {"3": fake_session(locked_hint=True)}]
        self.calls = 0

        def fake_sessions():
            index = min(self.calls, len(self.snapshots) - 1)
            self.calls += 1
            return self.snapshots[index]

        self._original = logind.sessions
        logind.sessions = fake_sessions

    def tearDown(self):
        logind.sessions = self._original

    def test_once_writes_start_snapshot_and_stop(self):
        original = logind.available
        logind.available = lambda: True
        try:
            with tempfile.TemporaryDirectory() as tmp:
                code = probe.main(["--once", "--output", tmp, "--interval", "0.01"])
                self.assertEqual(code, 0)
                files = sorted(Path(tmp).glob("probe-*.jsonl"))
                self.assertEqual(len(files), 1)
                records = [json.loads(line) for line in files[0].read_text().splitlines()]
        finally:
            logind.available = original
        kinds = [record["kind"] for record in records]
        self.assertEqual(kinds, ["start", "snapshot", "stop"])
        self.assertEqual(records[1]["reason"], "start")
        self.assertIn("3", records[1]["sessions"])
        self.assertEqual(records[2]["signal"], "shutdown")

    def test_changes_are_recorded(self):
        writer = probe.Writer(None, stream=(out := io.StringIO()))
        options = probe.parse_args(["--once", "--stdout"])
        options.stop_signal = "test"
        onceloop = probe.Probe(options, writer)
        onceloop.observe("start", clock.sample())
        onceloop.observe("periodic", clock.sample())
        records = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]["reason"], "start")
        self.assertEqual(records[1]["reason"], "periodic")
        self.assertEqual(
            records[1]["changes"]["3"]["fields"]["locked_hint"],
            {"from": False, "to": True},
        )

    def test_first_snapshot_is_not_a_heartbeat(self):
        self.snapshots = [{"3": fake_session()}, {"3": fake_session()}]
        self.calls = 0
        writer = probe.Writer(None, stream=(out := io.StringIO()))
        options = probe.parse_args(["--once", "--stdout"])
        options.stop_signal = "test"
        runner = probe.Probe(options, writer)
        runner.observe("start", clock.sample())
        runner.observe("periodic", clock.sample())
        records = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(records[-1]["reason"], "start")

    def test_unchanged_periodic_snapshot_is_suppressed(self):
        self.snapshots = [{"3": fake_session()}, {"3": fake_session()}]
        self.calls = 0
        writer = probe.Writer(None, stream=(out := io.StringIO()))
        options = probe.parse_args(["--once", "--stdout"])
        options.stop_signal = "test"
        runner = probe.Probe(options, writer)
        runner.observe("start", clock.sample())
        runner.observe("periodic", clock.sample())
        self.assertEqual(len(out.getvalue().splitlines()), 1)


if __name__ == "__main__":
    unittest.main()
