import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from screentime.setup_inventory import inventory, parse_inventory

class InventoryTests(unittest.TestCase):
    def test_inventory_exposes_only_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            directory = root / "pairs" / ("zf-pair-" + "a"*32)
            directory.mkdir(parents=True)
            (directory / "client.toml").write_text(
                '[client]\nchild="secret-child"\ndevice="secret-device"\nuser="kid"\nenforce=false\n'
                '[broker]\nhost="mqtt.example.org"\nkey_file="/secret/key"\n')
            (directory / "request.json").write_text(json.dumps({"url": "https://zeitfarm.de/app", "user": "kid"}))
            with patch("screentime.setup_inventory.service_state", return_value="inactive"):
                rows = inventory(root)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["user"], "kid")
            self.assertEqual(rows[0]["host"], "zeitfarm.de")
            self.assertTrue(rows[0]["configured"])
            self.assertFalse(rows[0]["enforce"])
            payload = json.dumps({"inventory": rows})
            self.assertNotIn("secret", payload)
            self.assertEqual(parse_inventory(payload), rows)

    def test_empty_and_invalid_inventory(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(inventory(Path(tmp)), [])
        self.assertEqual(parse_inventory('{"inventory": []}'), [])
        self.assertIsNone(parse_inventory('{"inventory": [{"key":"secret"}]}'))
