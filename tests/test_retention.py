# SPDX-License-Identifier: GPL-3.0-or-later
import sqlite3
import unittest

from screentime.store import LeaseConflict
from test_server import make_server

START = "2026-12-07T08:00:00Z"
END = "2027-01-06T08:00:00Z"
ID = "ada@laptop/" + START


class RetentionTest(unittest.TestCase):
    def setUp(self):
        self.server, self.store, self.broker, self.clock = make_server()
        self.addCleanup(self.store.close)
        self.db = self.store._conn
        self.grant()

    def grant(self):
        self.store.grant_lease("grant", ID, "ada", "laptop", "private-session",
                               60, 1060, START, metered=True)

    def test_expiry(self):
        self.store.charge_unclear(ID + "/unclear", ID, START)
        self.store.final_usage("ada", "laptop", ID, 21, START)
        before = self.store.balance("ada").balance
        self.assertEqual(self.store.purge_usage("2027-01-06T08:59:59+01:00"), 0)
        self.clock.wall = END
        self.server.sweep()
        self.assertEqual(self.store.balance("ada").balance, before)
        self.assertEqual(self.store.purge_usage(END), 0)
        self.assertEqual(self.store.check_invariants(), [])
        dump = '\n'.join(self.db.iterdump())
        self.assertNotIn(ID, dump)
        self.assertNotIn("private-session", dump)
        with self.assertRaises(LeaseConflict):
            self.grant()
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("DELETE FROM ledger")
        self.server._final_usage("ada", "laptop", dict(lease=ID, used_s=21, id=ID+"/final-usage"))
        self.assertTrue(self.broker.published)
        self.assertEqual(self.store.balance("ada").balance, before)

    def test_open_then_zero_cost(self):
        self.assertEqual(self.store.purge_usage(END), 0)
        self.store.settle_lease("close", ID, 0, END)
        self.assertEqual(self.store.purge_usage(END), 0)
        self.assertEqual(self.store.purge_usage("2027-02-06T00:00:00Z"), 1)

    def test_transaction_rollback(self):
        self.store.settle_lease("close", ID, 40, START)
        self.db.execute("CREATE TRIGGER fail BEFORE DELETE ON leases BEGIN SELECT RAISE(ABORT,'fail'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.purge_usage(END)
        self.assertEqual(self.store.balance("ada").balance, 14400-40)
        self.assertEqual(self.store.check_invariants(), [])
        self.db.execute("DROP TRIGGER fail")
        self.assertEqual(self.store.purge_usage(END), 1)

    def test_refill_and_two_cycles(self):
        self.store.settle_lease("close", ID, 50, START)
        self.store.set_daily_refill("policy", "ada", 14400)
        self.store.refill_due(START, 1100)
        self.assertEqual(self.store.balance("ada").balance, 14400)
        self.store.purge_usage(END)
        self.assertEqual(self.store.balance("ada").balance, 14400)
        self.store.grant_lease("next", "other", "ada", "laptop", "s", 60, 2000, END)
        self.store.settle_lease("done", "other", 11, END)
        self.store.purge_usage("2027-02-06T00:00:00Z")
        self.assertEqual(self.store.balance("ada").balance, 14389)

    def test_upgrade_from_11(self):
        self.store.settle_lease("close", ID, 35, END)
        for sql in ("DROP TABLE usage_carry", "DROP TABLE spent_requests",
                    "DROP INDEX ledger_lease", "ALTER TABLE leases DROP COLUMN settled_at",
                    "PRAGMA user_version=11"):
            self.db.execute(sql)
        self.store.migrate()
        self.assertEqual(self.store.purge_usage(END), 0)
        self.assertEqual(self.store.purge_usage("2027-02-06T00:00:00Z"), 1)
        self.assertEqual(self.store.balance("ada").balance, 14365)

    def test_expired_ack_uses_same_30_day_window(self):
        missing = "ada@laptop/2026-12-07T08:00:00Z~2"
        report = dict(lease=missing, used_s=5, id=missing + "/final-usage")
        self.clock.wall = "2026-12-22T08:00:00Z"
        self.server._final_usage("ada", "laptop", report)
        self.assertFalse(self.broker.published)
        self.clock.wall = END
        self.server._final_usage("ada", "laptop", report)
        self.assertEqual(len(self.broker.published), 1)
