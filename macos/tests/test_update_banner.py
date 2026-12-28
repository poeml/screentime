# SPDX-License-Identifier: GPL-3.0-or-later
import plistlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

import zf
from screentime.banner import Banner
from screentime.notices import Notices
from screentime.menubar import MenuProcess


class Updates(unittest.TestCase):
    def test_only_loaded_jobs_keep_configured_mode(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for uid in (502, 503):
                (root / (zf.label(uid)+".plist")).write_bytes(plistlib.dumps(zf.job(uid,"kid")))
            with patch.object(zf, "PAIRS", root), patch.object(zf, "control") as ctl, \
                 patch.object(zf.pwd, "getpwuid", return_value=Mock(pw_name="kid")), \
                 patch.object(zf, "inspect_service", side_effect=lambda s: "pid = 20" if s.endswith("503") else None):
                zf.refresh_loaded(root)
                ctl.assert_called_once_with("start", "kid", 503)
                ctl.side_effect = RuntimeError("timeout")
                with self.assertRaisesRegex(RuntimeError, "timeout"):
                    zf.refresh_loaded(root)

    def test_desktop_delivery(self):
        menu = MenuProcess(503)
        n = Notices(503, menu.banner)
        n.urgent("", "Only 1 minute of screen time left.")
        self.assertIsNone(n.pending)
        frame = {"notice": menu.notice[1]}
        panel = Banner()
        panel.show = Mock()
        panel.tick(frame, True)
        panel.tick(frame, True)
        panel.show.assert_called_once()
        self.assertEqual(panel.show.call_args.args[0], "urgent")
        self.assertIn("Minute", panel.show.call_args.args[1])
        menu.close()
        self.assertIsNone(menu.notice)

    def test_panel_expires(self):
        panel = Banner()
        window = panel.panel = Mock()
        panel.tick({"state":"credit"}, False)
        window.orderOut_.assert_called_once_with(None)

    def test_no_server_text_in_banner(self):
        send = Mock()
        Notices(503, send).notify("", "arbitrary server data")
        send.assert_not_called()
