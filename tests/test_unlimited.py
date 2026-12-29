import unittest
from screentime import accounts
from screentime.store import Store, NotAuthorised
from test_protocol import FakeClock

class UnlimitedTests(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.addCleanup(self.store.close)
        self.store.migrate()
        self.store.add_child("child", "ada", "Ada")
        self.store.add_device("device", "pc", "PC")
        self.store.authorise("auth", "pc", "ada", trusted_meter=True)
        self.clock = FakeClock()

    def change(self, action, op):
        return accounts.adjust_live(self.store, "ada", op, action, None, self.clock.boottime())

    def test_free_lease_does_not_spend_or_reserve_and_expires(self):
        self.change("unlimited", "free")
        # No money is created even with no balance.
        now = self.clock.boottime()
        self.store.grant_lease("grant", "free1", "ada", "pc", "session", 300, now+300, self.clock.realtime(), metered=True)
        self.assertTrue(self.store.lease("free1").free_usage)
        self.assertEqual(self.store.balance("ada").available, 0)
        self.assertEqual(self.store.left("ada", now), 0)
        self.store.charge_unclear("free1/unclear", "free1", self.clock.realtime())
        self.store.final_usage("ada", "pc", "free1", 250, self.clock.realtime())
        self.assertEqual(self.store.balance("ada").spent, 0)
        self.assertEqual(self.store.check_invariants(), [])

    def test_return_to_limit_waits_for_free_lease_and_preserves_credit(self):
        self.store.credit("credit", "ada", 600, "test", self.clock.realtime())
        self.change("unlimited", "free")
        now = self.clock.boottime()
        self.store.grant_lease("grant", "free1", "ada", "pc", "session", 300, now+300, self.clock.realtime())
        self.assertTrue(self.change("limited", "limit")["pending"])
        self.assertTrue(self.store.is_unlimited("ada"))
        with self.assertRaises(NotAuthorised):
            self.store.renew_lease("renew", "free1", 300, now+600)
        self.store.settle_lease("settle", "free1", 60, self.clock.realtime())
        accounts.finish_adjustment(self.store, "ada")
        self.assertFalse(self.store.is_unlimited("ada"))
        self.assertEqual(self.store.balance("ada").available, 600)
        self.assertEqual(self.store.check_invariants(), [])

    def test_free_renewal_pause_and_saved_balance_edits(self):
        self.store.credit("credit", "ada", 600, "test", self.clock.realtime())
        self.change("unlimited", "free")
        now = self.clock.boottime()
        self.store.grant_lease("grant", "free1", "ada", "pc", "session", 300, now+300, self.clock.realtime())
        self.store.renew_lease("renew", "free1", 300, now+600)
        self.assertEqual(self.store.balance("ada").reserved, 0)
        self.assertFalse(self.change("-5", "debit").get("pending", False))
        self.assertEqual(self.store.balance("ada").available, 300)
        self.assertTrue(self.change("pause", "pause")["pending"])
        with self.assertRaises(NotAuthorised):
            self.store.renew_lease("blocked-renew", "free1", 300, now+900)
        self.store.charge_unclear("free1/unclear", "free1", self.clock.realtime())
        accounts.finish_adjustment(self.store, "ada")
        self.assertTrue(self.store.is_blocked("ada"))
        self.assertTrue(self.store.is_unlimited("ada"))
        self.assertEqual(self.store.balance("ada").available, 300)
        self.assertEqual(self.store.check_invariants(), [])

    def test_retirement_disables_unlimited_and_rejects_reenrollment(self):
        self.change("unlimited", "free")
        now = self.clock.boottime()
        self.store.grant_lease("grant", "free1", "ada", "pc", "session", 300, now+300, self.clock.realtime())
        self.store.add_child("sibling", "other", "Other")
        self.store.authorise("sibling-pc", "pc", "other")
        self.assertTrue(accounts.retire_child(self.store, "ada")["retired"])
        self.assertTrue(self.store.is_blocked("ada"))
        self.assertFalse(self.store.is_unlimited("ada"))
        self.assertEqual(self.store.lease("free1").state, "open")
        with self.assertRaises(NotAuthorised):
            self.store.authorise("newauth", "pc", "ada")
        self.assertFalse(self.store.is_blocked("other"))
        self.assertEqual(self.store._conn.execute("SELECT child_id FROM device_children").fetchone()[0], "other")
        self.store.charge_unclear("free1/unclear", "free1", self.clock.realtime())
        accounts.finish_adjustment(self.store, "ada")
        self.assertEqual(self.store.check_invariants(), [])
