# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from screentime import mac, wire
from screentime.config import ClientConfig


class Foreground(unittest.TestCase):
    now = 100
    _ready = True

    def boottime(self):
        return self.now

    monotonic = boottime

    def realtime(self):
        return "2026-12-28T20:25:00Z"

    def send(self, topic, payload):
        self.sent.append(wire.decode(payload))

    def setUp(self):
        self.sent, self.locks, self.resets = [], [], []
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.j = mac.UsageJournal(Path(tmp.name)/"db", self, "boot")
        self.addCleanup(self.j.close)
        self.m = mac.MacMeter(ClientConfig("child", "mac", "kid", True), self, self,
                              False, lambda *a: self.locks.append(a), lambda *a: None,
                              journal=self.j, preflight=True, on_resume=self.reset)

    def reset(self):
        self.resets.append(self.now)
        self.m.access_id = None
        self.m.subscription_ready()

    def foreground(self, active=True):
        self.m.observe(True, SimpleNamespace(id="258") if active else None)
        self.m.step()

    def reply(self, kind, op=None, **data):
        msg = wire.message(kind, op or self.sent[-1]["id"], **data)
        self.m.receive(wire.topic_down("child", "mac"), wire.encode(msg))
        self.m.step()

    def test_idle_dead_link_and_late_reply(self):
        self.foreground(False)
        self.now += 1800
        self.foreground()
        op = self.sent[-1]["id"]
        self.now += 1.5
        self.m.step()
        self.assertEqual(len(self.resets), 1)
        self.m.step()
        self.reply(wire.ACCESS_STATUS, op, possible=True)
        self.assertFalse(self.j.admissions())
        self.reply(wire.ACCESS_STATUS, possible=True)
        self.assertEqual(self.sent[-1]["type"], wire.HELLO)
        self.reply(wire.LEASE, action=wire.GRANTED, lease="abc", remaining_s=60,
                   granted_s=60, metered=True)
        self.now += 8
        self.foreground(False)
        self.now += 1800
        self.assertEqual(self.j.pending(), [("abc", 8)])
        self.assertFalse(self.locks)

    def test_downtime_lifted_in_background(self):
        self.foreground()
        self.reply(wire.ACCESS_STATUS, possible=False, reason=wire.DOWNTIME)
        self.assertEqual(self.locks[-1], ("258", wire.DOWNTIME))
        self.foreground(False)
        self.now += 1800
        self.m.step()
        self.reply(wire.ACCESS_STATUS, possible=True)
        self.assertFalse(self.j.admissions())
        self.foreground()
        self.assertEqual(self.sent[-1]["type"], wire.HELLO)

    def test_lost_hello_retired(self):
        self.foreground()
        self.reply(wire.ACCESS_STATUS, possible=True)
        op = self.sent[-1]["id"]
        self.foreground(False)
        self.assertEqual(self.sent[-1]["type"], wire.HELLO_ABANDON)
        self.reply(wire.LEASE, op, action=wire.GRANTED, lease="late", remaining_s=60,
                   granted_s=60, metered=True)
        self.assertIsNone(self.m.client)
        self.assertFalse(self.j.pending())
        self.assertTrue(self.resets)

    def test_blackhole_fails_closed(self):
        self.foreground()
        for _ in range(10):
            self.now += .5
            self.m.step()
        self.assertTrue(self.locks)
        self.assertFalse(self.j.admissions())
        self.assertFalse(self.j.pending())
        self.assertEqual(len(self.resets), 1)

    def test_return_after_parent_disabled_downtime(self):
        self.foreground()
        self.reply(wire.ACCESS_STATUS, possible=False, reason=wire.DOWNTIME)
        self.foreground(False)
        self.now += 1800
        self.foreground()
        self.assertEqual(len(self.locks), 1)
        self.reply(wire.ACCESS_STATUS, possible=True)
        self.assertEqual(self.sent[-1]["type"], wire.HELLO)
        self.assertEqual(len(self.locks), 1)

    def test_switch_does_not_extend_recheck(self):
        self.foreground()
        self.reply(wire.ACCESS_STATUS, possible=False, reason=wire.DOWNTIME)
        self.foreground(False)
        self.foreground()
        self.foreground(False)
        self.foreground()
        self.assertEqual(len(self.locks), 2)
        self.assertFalse(self.j.admissions())

    def test_transient_unknown_does_not_close_grant(self):
        self.foreground()
        self.reply(wire.ACCESS_STATUS, possible=True)
        self.reply(wire.LEASE, action=wire.GRANTED, lease="abc", remaining_s=60,
                   granted_s=60, metered=True)
        original = self.m.client
        self.now += 1
        self.m.observe(False, None)
        self.m.step()
        self.foreground()
        self.assertIs(self.m.client, original)
        self.assertFalse(self.resets or self.locks or self.j.pending())
