import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from screentime.device_pair import pending_token, digest
from screentime.setup_gui import parse_pair, parse_event

class DevicePairTests(unittest.TestCase):
    def test_pending_token_is_reused_and_private(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "pending.json"
            with patch("screentime.device_pair.time.time", return_value=1000):
                token = pending_token(path)
                self.assertEqual(len(token), 43)
                self.assertEqual(pending_token(path), token)
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with patch("screentime.device_pair.time.time", return_value=1601):
                self.assertNotEqual(pending_token(path), token)

    def test_qr_event_is_separate_from_diagnostic_log(self):
        url = "https://zeitfarm.de/app/pair/12345678-1234-4234-8234-123456789abc/"
        line = json.dumps({"pair_url": url, "control_code": "123456"})
        self.assertEqual(parse_pair(line), (url, "123456"))
        self.assertIsNone(parse_event(line))
        self.assertIsNone(parse_pair(json.dumps({"pair_url": url + "?secret=1", "control_code": "123456"})))
