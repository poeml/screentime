# SPDX-License-Identifier: GPL-3.0-or-later
"""One child's simultaneous use, measured on the authority's boot clock."""
from itertools import permutations
from unittest import TestCase

from screentime.store import Store, InsufficientFunds
from screentime.protocol import LeaseKeeper
from test_protocol import FakeClock

STAMP = "2026-12-01T10:00:00Z"


class SharedTime(TestCase):
    def setUp(self):
        self.fresh_account()

    def fresh_account(self):
        self.db = Store()
        self.addCleanup(self.db.close)
        self.db.migrate()
        self.db.add_child("add", "ada", "Ada")
        for device in "abc":
            self.db.add_device("dev"+device, device, device)
            self.db.authorise("auth"+device, device, "ada", trusted_meter=True)
        self.db.credit("start", "ada", 3600, "test", STAMP)

    def grant(self, device, start, duration=900):
        self.db.grant_lease("grant"+device, device, "ada", device, "session",
                            duration, start+duration, STAMP, metered=True)

    def test_two_full_blocks_really_cost_one_block(self):
        for device in "ab":
            self.grant(device, 100)
        self.assertEqual(self.db.balance("ada").reserved, 900)
        self.assertEqual(self.db.left("ada", 700), 3000)
        self.db.settle_lease("close-a", "a", 600, STAMP)
        self.assertEqual(self.db.balance("ada").reserved, 300)
        self.assertEqual(self.db.left("ada", 700), 3000)
        self.db.settle_lease("close-b", "b", 600, STAMP)
        self.assertEqual(self.db.balance("ada").spent, 600)
        self.assertEqual(self.db.check_invariants(), [])

    def test_second_device_can_use_last_seconds_and_renew_together(self):
        clock = FakeClock()
        keeper = LeaseKeeper(self.db, clock, ttl=300)
        self.db.credit("reduce", "ada", -3200, "test", STAMP)
        for device in "ab":
            self.assertEqual(keeper.keep_alive(device, "ada", device).remaining_seconds, 300)
        clock.advance(210)
        for device in "ba":
            grant = keeper.keep_alive("next"+device, "ada", device)
            self.assertEqual(grant.remaining_seconds, 190)
        clock.advance(130)
        self.assertEqual(keeper.keep_alive("third", "ada", "c").remaining_seconds, 60)
        self.assertEqual(self.db.balance("ada").available, 0)
        with self.assertRaises(InsufficientFunds):
            self.db.renew_lease("too-long", grant.lease_id, 1, grant.deadline_boottime + 1)
        self.assertEqual(self.db.left("ada", clock.boottime()), 60)

    def test_overlapping_timeouts_and_late_finals_in_any_order(self):
        for order in permutations("abc"):
            with self.subTest(order=order):
                self.fresh_account()
                starts = dict(a=100, b=400, c=500)
                usage = dict(a=500, b=0, c=350)
                for d in starts:
                    self.grant(d, starts[d])
                for d in "abc":
                    self.db.charge_unclear(d+"/unclear", d, STAMP)
                self.assertEqual(self.db.balance("ada").spent, 1300)
                for d in order:
                    self.db.final_usage("ada", d, d, usage[d], STAMP)
                    self.db.final_usage("ada", d, d, usage[d], STAMP)
                    self.assertEqual(self.db.check_invariants(), [])
                self.assertEqual(self.db.balance("ada").spent, 750)
                self.assertFalse(self.db.has_provisional_usage("ada"))

    def test_expired_peer_cannot_be_refunded(self):
        self.grant("a", 100)
        self.grant("b", 500)
        self.db.settle_lease("close-a", "a", 600, STAMP)
        self.db.charge_unclear("b/unclear", "b", "2026-12-02T10:00:00Z")
        self.assertEqual(self.db.purge_usage("2026-12-31T10:00:00Z"), 1)
        self.db.final_usage("ada", "b", "b", 0, "2026-12-31T10:01:00Z")
        self.assertEqual(self.db.balance("ada").balance, 3000)
        self.assertEqual(self.db.check_invariants(), [])

    def test_boot_change_keeps_equal_clock_readings_distinct(self):
        self.grant("a", 100)
        self.db.settle_lease("close-a", "a", 600, STAMP)
        self.db.boot = "another-boot"
        self.grant("b", 100)
        self.db.settle_lease("close-b", "b", 600, STAMP)
        self.assertEqual(self.db.balance("ada").spent, 1200)

    def test_server_reboot_expires_previous_clock(self):
        self.grant("a", 100)
        self.db.boot = "another-boot"
        LeaseKeeper(self.db, FakeClock(boot=1)).recover()
        self.assertEqual(self.db.open_leases(), [])
        self.assertEqual(self.db.balance("ada").spent, 900)

    def test_refill_with_two_active_devices(self):
        for d in "ab":
            self.grant(d, 100)
        self.db.set_daily_refill("target", "ada", 3600)
        self.db.refill_due(STAMP, 400)
        self.assertEqual(self.db.balance("ada").credited, 3900)
        traces = []
        self.db._conn.set_trace_callback(traces.append)
        self.db.refill_due(STAMP, 400)
        self.assertFalse(any("BEGIN" in sql for sql in traces))
