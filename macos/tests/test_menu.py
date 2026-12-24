# SPDX-License-Identifier: GPL-3.0-or-later
"""Use the real meter, anonymous pipes and simulated Cocoa event callbacks."""
import json
import os
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from screentime import mac, menu_app, menubar as ui, wire
from screentime.config import ClientConfig


class Display(unittest.TestCase):
    def setUp(self):
        self.now = 103.0
        self.sent, self.locks = [], []
        self.m = mac.Meter(ClientConfig("private-child", "private-device", "kid", True),
                           self, self, False, lambda *a: self.locks.append(a), lambda *a: None)
        self.m.observe(True, SimpleNamespace(id="secret-session"))
        self.m.step()

    def boottime(self):
        return self.now

    monotonic = boottime

    def send(self, topic, payload):
        self.sent.append(wire.decode(payload))

    def grant(self, seconds=900, extra=900, **kw):
        msg = wire.message(wire.LEASE, self.sent[0]["id"], lease="secret-lease",
                           action=wire.GRANTED, remaining_s=seconds, granted_s=seconds,
                           available_s=extra, **kw)
        self.m.receive(wire.topic_down("private-child", "private-device"), wire.encode(msg))

    def test_accounting_is_read_only(self):
        self.assertEqual(ui.snapshot(self.m, False)["state"], "waiting")
        self.grant()
        self.assertEqual(ui.snapshot(self.m, True)["left"], 1800)
        self.now += 104.7
        status = ui.snapshot(self.m, True)
        self.assertEqual(status, dict(state="credit", left=1696, credit=1696,
                                      online=True, test=False))
        title, symbol, lines = ui.display(status)
        self.assertEqual(title, "28 min")
        self.assertIn("Noch 28 min 16 s", lines)
        self.assertIn("Remaining 28 min 16 s", ui.display(status, False)[2])
        self.assertEqual(len(self.sent), 1)
        self.assertFalse(self.locks)
        self.assertAlmostEqual(self.m.client.remaining(), 795.3)

    def test_offline_never_promises_the_unreserved_balance(self):
        self.grant()
        self.now += 100
        offline = ui.snapshot(self.m, False)
        self.assertEqual((offline["left"], offline["credit"]), (800, None))
        self.assertEqual(ui.display(offline)[1], "wifi.slash")
        self.assertEqual(ui.snapshot(self.m, True)["left"], 1700)
        self.now += 801
        self.assertEqual(ui.snapshot(self.m, False)["state"], "expired")
        self.m.step()
        self.assertTrue(self.locks)

    def test_downtime_takes_priority(self):
        self.grant(91, 3600, reason=wire.DOWNTIME)
        s = ui.snapshot(self.m, True)
        self.assertEqual((s["state"], s["left"], s["credit"]), ("curfew", 91, 3691))
        self.m.dry_run = True
        title, symbol, rows = ui.display(ui.snapshot(self.m, True))
        self.assertEqual((title, symbol), ("1:31 min", "moon"))
        self.assertEqual(len(rows), 5)
        self.assertIn("Testbetrieb", rows[0])
        self.assertIn("Sperre aus", rows[-1])

    def test_unlimited_only_when_connected_and_permitted(self):
        self.grant(300, 0, unlimited=True)
        self.assertEqual(ui.display(ui.snapshot(self.m, True))[0], "∞")
        self.assertEqual(ui.display(ui.snapshot(self.m, False))[0], "5 min")
        self.m.client.no_more_time = True
        self.assertEqual(ui.snapshot(self.m, True)["state"], "final")
        self.m.client.expiry_reason = wire.PAUSED
        self.assertEqual(ui.snapshot(self.m, True)["state"], "pausing")

    def test_denial_and_unknown_never_echo_inputs(self):
        for reason, state in ((wire.TIME_UP, "empty"), (wire.NO_CREDIT, "empty"),
                              (wire.PAUSED, "paused"), (wire.DOWNTIME, "blocked"),
                              ("private reason", "denied")):
            self.m.denial_reason = reason
            status = ui.snapshot(self.m, True)
            self.assertEqual(status["state"], state)
            self.assertNotIn("private", json.dumps(status))
            self.assertEqual(ui.display(status)[1], "lock")
        self.m.returning = {"action": "reset"}
        self.assertEqual(ui.snapshot(self.m, True)["state"], "waiting")

    def test_short_title(self):
        for n, label in ((0,"0 s"), (59,"59 s"), (60,"1:00 min"), (299,"4:59 min"),
                         (300,"5 min"), (3599,"59 min"), (3720,"1h 02m")):
            self.assertEqual(ui.short(n), label)


class PipeTests(unittest.TestCase):
    def setUp(self):
        r, w = os.pipe()
        self.addCleanup(os.close, r)
        self.proc = MagicMock(pid=42, stdin=os.fdopen(w, "wb", buffering=0))
        self.proc.poll.return_value = None
        self.addCleanup(self.proc.stdin.close)
        self.reader = ui.Reader(r)
        self.menu = ui.MenuProcess(503)
        self.launch = self.enterContext(patch.object(ui.subprocess, "Popen", return_value=self.proc))
        real_stat = os.stat
        self.console = SimpleNamespace(st_uid=503)
        self.enterContext(patch.object(ui.os, "stat",
            new=lambda p, *a, **k: self.console if p == "/dev/console" else real_stat(p, *a, **k)))
        self.m = SimpleNamespace(session="123", dry_run=False, client=None,
                                 returning=None, denied=None, denial_reason=None)

    def test_launch_as_target_and_drop_on_switch(self):
        self.menu.tick(self.m, True)
        args, kw = self.launch.call_args
        self.assertEqual(args[0][:9], ["/bin/launchctl", "asuser", "503", "/usr/bin/sudo",
                                        "-n", "-H", "-u", "#503", "--"])
        self.assertTrue(kw["close_fds"])
        self.assertEqual(kw["stderr"], ui.subprocess.DEVNULL)
        self.assertFalse(os.get_blocking(self.proc.stdin.fileno()))
        self.assertEqual(self.reader.read()["state"], "waiting")
        self.m.session = None
        self.menu.tick(self.m, True)
        self.assertRaises(EOFError, self.reader.read)
        self.launch.assert_called_once()

    def test_inactive_session_and_uid_mismatch(self):
        self.console.st_uid = 502
        self.menu.tick(self.m, True)
        self.console.st_uid = 503
        self.m.session = None
        self.menu.tick(self.m, True)
        self.launch.assert_not_called()

    def test_frozen_child_does_not_block_or_affect_enforcement(self):
        self.menu.tick(self.m, True)
        with patch.object(ui.os, "write", side_effect=BlockingIOError):
            self.menu.tick(self.m, False)
        self.assertFalse(self.proc.stdin.closed)
        self.menu.tick(self.m, False)
        self.assertFalse(self.reader.read()["online"])
        with self.assertLogs("zeitfarm.menu", "ERROR"), patch.object(
                ui.os, "write", side_effect=BrokenPipeError):
            self.menu.tick(self.m, True)
        self.assertTrue(self.proc.stdin.closed)
        self.assertFalse(self.m.dry_run)

    def test_retry_limited(self):
        self.menu.tick(self.m, True)
        self.proc.poll.return_value = 1
        with self.assertLogs("zeitfarm.menu", "WARNING"):
            self.menu.tick(self.m, True)
        self.menu.tick(self.m, True)
        self.launch.assert_called_once()

    def test_partial_and_expired_messages(self):
        with patch.object(ui.time, "time", return_value=100):
            self.proc.stdin.write(b'{"at":99}\n{"at":10')
            self.assertEqual(self.reader.read(), {"at":99})
            self.proc.stdin.write(b'0}\n')
            self.assertEqual(self.reader.read(), {"at":100})
        with patch.object(ui.time, "time", return_value=105):
            self.assertIsNone(self.reader.read())
        self.assertEqual(ui.display(None)[0], "?")
        self.proc.stdin.write(b'X' * (ui.MAX_FRAME+1))
        self.assertRaises(ValueError, self.reader.read)


class CocoaSimulation(unittest.TestCase):
    def test_demo_cycle_and_close(self):
        class Obj:
            @classmethod
            def alloc(cls):
                return cls()

            def init(self):
                return self

        objc = SimpleNamespace(typedSelector=lambda signature: lambda fn: fn)
        kit, foundation = MagicMock(), MagicMock()
        foundation.NSObject = Obj
        foundation.NSLocale.preferredLanguages.return_value = ["de-DE"]
        app = kit.NSApplication.sharedApplication.return_value
        status = kit.NSStatusBar.systemStatusBar.return_value.statusItemWithLength_.return_value
        button = status.button.return_value
        timer = foundation.NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_
        def simulate_timer():
            controller = timer.call_args.args[1]
            for i in range(6):
                with patch.object(time, "monotonic", return_value=100 + i*6):
                    controller.tick_(None)
        app.run.side_effect = simulate_timer
        with patch.dict(sys.modules, {"objc": objc, "AppKit": kit, "Foundation": foundation}), \
                patch.object(time, "monotonic", return_value=100), \
                patch.object(os, "_exit", side_effect=AssertionError), patch.object(mac, "lock_screen") as lock:
            menu_app.run(True)
        self.assertEqual([x.args[0].strip() for x in button.setTitle_.call_args_list],
                         ["…", "27 min", "4:05 min", "1:20 min", "∞", "31 s"])
        app.terminate_.assert_called_once()
        lock.assert_not_called()
