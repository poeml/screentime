import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from screentime.lock_display import LockDisplay, display_status
from screentime import wire

class LockDisplayTest(unittest.TestCase):
    def test_states(self):
        self.assertEqual(display_status(wire.NO_CREDIT, False), "empty")
        self.assertEqual(display_status(wire.PAUSED, False), "paused")
        self.assertEqual(display_status(wire.DOWNTIME, False), "downtime")
        self.assertEqual(display_status(wire.DOWNTIME, True), "eligible")
        self.assertEqual(display_status(wire.TIME_UP, False), "unavailable")
        self.assertEqual(display_status(wire.NO_CREDIT, True), "eligible")
        self.assertIsNone(display_status(None, False))

    def test_write_and_clear(self):
        with tempfile.TemporaryDirectory() as root:
            with patch("screentime.lock_display.pwd.getpwnam", return_value=SimpleNamespace(pw_uid=1001)):
                display = LockDisplay("child", Path(root))
            display.update(wire.NO_CREDIT)
            path = Path(root) / "1001.json"
            self.assertEqual(json.loads(path.read_text())["state"], "empty")
            self.assertEqual(path.stat().st_mode & 0o777, 0o644)
            display.update(wire.PAUSED)
            self.assertEqual(json.loads(path.read_text())["state"], "paused")
            display.close()
            self.assertFalse(path.exists())

    def test_active_balance_and_downtime(self):
        import os
        with tempfile.TemporaryDirectory() as root:
            with patch("screentime.lock_display.pwd.getpwnam", return_value=SimpleNamespace(pw_uid=1001)):
                display = LockDisplay("child", Path(root))
            display.uid = os.getuid()
            client = SimpleNamespace(locked=False, remaining=lambda: 60, total_remaining=lambda: 900,
                                     unlimited=False, expiry_reason=wire.DOWNTIME)
            with patch("screentime.lock_display.time.time", return_value=1000):
                display.update(None, client=client)
            data = json.loads(display.path.read_text())
            self.assertEqual((data["state"], data["until"], data["pause_at"]), ("active", 1900, 1060))
            self.assertEqual(display.path.stat().st_mode & 0o777, 0o400)
            display.update(None)
            self.assertFalse(display.path.exists())
