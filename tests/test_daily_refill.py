# SPDX-License-Identifier: GPL-3.0-or-later
import unittest

from screentime.store import Store


class DailyRefillTests(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.addCleanup(self.store.close)
        self.store.migrate()
        self.store.add_child("child", "ada", "Ada")
        self.store.add_device("device", "pc", "PC")
        self.store.authorise("auth", "pc", "ada")

    def refill(self, at="2026-12-15T23:00:00Z", boot=100):
        self.store.refill_due(at, boot)

    def test_disabled_by_default(self):
        self.refill()
        self.assertEqual(self.store.balance("ada").balance, 0)

    def test_top_up_and_no_duplicate(self):
        self.store.credit("gift", "ada", 1200, "gift", "2026-12-15T20:00:00Z")
        self.store.set_daily_refill("policy", "ada", 3600)
        self.refill()
        self.assertEqual(self.store.balance("ada").balance, 3600)
        self.store.credit("debit", "ada", -600, "debit", "2026-12-16T00:00:00Z")
        self.refill("2026-12-16T09:00:00Z")
        self.assertEqual(self.store.balance("ada").balance, 3000)
        self.refill("2026-12-18T23:00:00Z")
        self.assertEqual(self.store.balance("ada").balance, 3600)

    def test_higher_balance_preserved(self):
        self.store.credit("gift", "ada", 5400, "gift", "2026-12-15T20:00:00Z")
        self.store.set_daily_refill("policy", "ada", 3600)
        self.refill()
        self.assertEqual(self.store.balance("ada").balance, 5400)

    def test_running_lease(self):
        self.store.credit("gift", "ada", 3600, "gift", "2026-12-15T20:00:00Z")
        self.store.grant_lease("grant", "lease", "ada", "pc", "s", 900,
                               900, "2026-12-15T22:58:20Z", opened_boottime=0)
        self.store.set_daily_refill("policy", "ada", 3600)
        self.refill()
        self.assertEqual(self.store.left("ada", 100), 3600)
        self.assertEqual(self.store.check_invariants(), [])

    def test_disable_and_reenable(self):
        self.store.set_daily_refill("policy", "ada", 3600)
        self.refill()
        self.store.set_daily_refill("off", "ada", 0)
        self.store.credit("debit", "ada", -600, "debit", "2026-12-16T00:00:00Z")
        self.store.set_daily_refill("on", "ada", 3600)
        self.refill()
        self.assertEqual(self.store.balance("ada").balance, 3000)

    def test_local_midnight_in_summer(self):
        self.store.set_daily_refill("policy", "ada", 3600)
        self.refill("2026-07-01T21:59:59Z")
        self.store.credit("debit", "ada", -600, "debit", "2026-07-01T21:59:59Z")
        self.refill("2026-07-01T22:00:00Z")
        self.assertEqual(self.store.balance("ada").balance, 3600)


if __name__ == "__main__":
    unittest.main()
