# Copyright (C) 2026 Dr. Peter Pöml
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the time account (DESIGN §4, §5)."""

import os
import sqlite3
import tempfile
import threading
import unittest

from screentime.store import (
    SCHEMA_VERSION,
    InsufficientFunds,
    LeaseConflict,
    NotAuthorised,
    NotFound,
    ReusedOperationId,
    Store,
    StoreError,
)

NOW = "2026-12-06T20:00:00Z"
BOOT = 1000.0


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.store.migrate()
        self.store.add_child("op-child", "ada", "Ada")
        self.store.add_device("op-device", "laptop", "Laptop")
        self.store.authorise("op-auth", "laptop", "ada")

    def tearDown(self):
        self.store.close()

    def credit(self, seconds, op="op-credit", child="ada"):
        return self.store.credit(op, child, seconds, "test", NOW)

    def grant(self, seconds=60, op="op-grant", lease="lease-1"):
        return self.store.grant_lease(
            op, lease, "ada", "laptop", "c1", seconds, BOOT + seconds, NOW
        )

    # -- balance -----------------------------------------------------------

    def test_new_child_has_nothing(self):
        self.assertEqual(self.store.balance("ada").available, 0)

    def test_credit_increases_available(self):
        self.credit(600)
        balance = self.store.balance("ada")
        self.assertEqual(
            (balance.credited, balance.spent, balance.reserved, balance.available),
            (600, 0, 0, 600),
        )

    def test_grant_reserves_without_spending(self):
        self.credit(600)
        self.grant(60)
        balance = self.store.balance("ada")
        self.assertEqual(
            (balance.credited, balance.spent), (600, 0), "reservation must not debit"
        )
        self.assertEqual(balance.reserved, 60)
        self.assertEqual(balance.available, 540)

    def test_settlement_books_used_and_releases_rest(self):
        self.credit(600)
        self.grant(60)
        self.store.settle_lease("op-settle", "lease-1", 42, NOW)
        balance = self.store.balance("ada")
        self.assertEqual((balance.credited, balance.spent), (600, 42))
        self.assertEqual(balance.reserved, 0)
        self.assertEqual(balance.available, 558)
        self.assertEqual(self.store.lease("lease-1").settled_seconds, 42)

    def test_settlement_clamps_to_reservation(self):
        self.credit(600)
        self.grant(60)
        self.store.settle_lease("op-settle", "lease-1", 99_999, NOW)
        self.assertEqual(self.store.balance("ada").spent, 60)

    def test_settlement_clamps_negative_to_zero(self):
        self.credit(600)
        self.grant(60)
        self.store.settle_lease("op-settle", "lease-1", -5, NOW)
        self.assertEqual(self.store.balance("ada").spent, 0)

    def test_credit_rejects_floats_and_zero(self):
        with self.assertRaises(StoreError):
            self.credit(1.5)
        with self.assertRaises(StoreError):
            self.credit(0)

    # -- what is actually left ---------------------------------------------

    def test_left_counts_the_running_block_as_left_not_spent(self):
        """``available`` drops by a whole block the moment one is granted.

        That is right for reserving and misleading for a parent watching: the
        child has not spent the block yet.  ``left`` is the figure that ticks.
        """
        self.credit(600)
        self.grant(60)
        self.assertEqual(self.store.balance("ada").available, 540)
        self.assertEqual(self.store.left("ada", BOOT), 600)
        self.assertEqual(self.store.left("ada", BOOT + 30), 570)
        self.assertEqual(self.store.in_use("ada", BOOT + 30), 30)

    def test_left_never_counts_a_finished_block_twice(self):
        self.credit(600)
        self.grant(60)
        # Well past the deadline: the block is gone, the rest is untouched.
        self.assertEqual(self.store.left("ada", BOOT + 3600), 540)

    def test_a_renewal_does_not_move_left(self):
        """Reserving the next block trades credit for lease at a constant total."""
        self.credit(600)
        self.grant(60)
        before = self.store.left("ada", BOOT + 40)
        self.store.renew_lease("op-renew", "lease-1", 60, BOOT + 120)
        self.assertEqual(self.store.left("ada", BOOT + 40), before)

    def test_a_lease_that_contradicts_its_window_is_reported(self):
        """The case that looks like "the balance never changes".

        A row whose reservation is smaller than its window has consumed time
        it never booked; nothing in this class writes one, so finding one means
        an old writer or a hand-edited database.
        """
        self.credit(600)
        self.grant(60)
        self.assertEqual(self.store.lease_problems(BOOT + 10), [])
        self.store._conn.execute(
            "UPDATE leases SET deadline_boottime = ? WHERE lease_id = ?",
            (BOOT + 600, "lease-1"),
        )
        problems = self.store.lease_problems(BOOT + 10)
        self.assertEqual(len(problems), 1)
        self.assertIn("unbooked", problems[0])

    def test_a_window_that_starts_in_the_future_is_reported(self):
        """Deadlines live on CLOCK_BOOTTIME, which restarts with the machine."""
        self.credit(600)
        self.store.grant_lease(
            "op-grant", "lease-1", "ada", "laptop", "c1", 60, BOOT + 5060, NOW,
            opened_boottime=BOOT + 5000,
        )
        problems = self.store.lease_problems(BOOT)
        self.assertTrue(any("future" in p for p in problems), problems)

    def test_migration_backfills_the_start_of_an_old_lease(self):
        """A row from schema 3 shares its window from the reservation."""
        old = Store()
        self.addCleanup(old.close)
        old.migrate()
        old._conn.execute("DROP TABLE usage_carry")
        old._conn.execute("DROP TABLE spent_requests")
        old._conn.execute("DROP INDEX ledger_lease")
        old._conn.execute("ALTER TABLE leases DROP COLUMN settled_at")
        old._conn.execute("ALTER TABLE children DROP COLUMN retired")
        old._conn.execute("ALTER TABLE children DROP COLUMN unlimited")
        old._conn.execute("ALTER TABLE leases DROP COLUMN free_usage")
        old._conn.execute("DROP TABLE metered_leases")
        old._conn.execute("DROP TABLE live_adjustments")
        old._conn.execute("DROP TABLE daily_refill")
        old._conn.execute("DROP TABLE downtime")
        old._conn.execute("ALTER TABLE leases DROP COLUMN opened_boottime")
        old._conn.execute("PRAGMA user_version = 3")
        old._conn.execute("INSERT INTO children (child_id, display_name) VALUES ('ada', 'Ada')")
        old._conn.execute("INSERT INTO devices (device_id, display_name) VALUES ('laptop', 'Laptop')")
        old._conn.execute(
            "INSERT INTO leases (lease_id, child_id, device_id, reserved_seconds, "
            "deadline_boottime, state, opened_at) VALUES "
            "('l1', 'ada', 'laptop', 900, 1900.0, 'open', 'whenever')"
        )
        self.assertEqual(old.migrate(), SCHEMA_VERSION)
        self.assertEqual(old.lease("l1").opened_boottime, 1000.0)
        self.assertFalse(old.is_unlimited("ada"))
        self.assertFalse(old.lease("l1").free_usage)

    # -- refusal -----------------------------------------------------------

    def test_grant_refused_without_funds(self):
        self.credit(30)
        with self.assertRaises(InsufficientFunds):
            self.grant(60)
        self.assertEqual(self.store.balance("ada").available, 30)
        self.assertEqual(self.store.open_leases(), [])

    def test_grant_refused_for_unauthorised_device(self):
        self.credit(600)
        self.store.add_device("op-d2", "phone", "Phone")
        with self.assertRaises(NotAuthorised):
            self.store.grant_lease("op-g", "lease-1", "ada", "phone", "c1", 60, BOOT, NOW)

    def test_grant_refused_for_unknown_child(self):
        with self.assertRaises(NotFound):
            self.store.grant_lease("op-g", "l", "nobody", "laptop", "c1", 60, BOOT, NOW)

    def test_blocked_child_cannot_obtain_a_lease(self):
        self.credit(600)
        self.store.set_blocked("op-block", "ada", True)
        with self.assertRaises(NotAuthorised):
            self.grant(60)

    def test_unblocking_restores_access(self):
        self.credit(600)
        self.store.set_blocked("op-block", "ada", True)
        self.store.set_blocked("op-unblock", "ada", False)
        self.grant(60)

    def test_settling_twice_is_refused(self):
        self.credit(600)
        self.grant(60)
        self.store.settle_lease("op-s1", "lease-1", 10, NOW)
        with self.assertRaises(LeaseConflict):
            self.store.settle_lease("op-s2", "lease-1", 10, NOW)
        self.assertEqual(self.store.balance("ada").spent, 10)

    # -- idempotency -------------------------------------------------------

    def test_repeated_credit_applies_once(self):
        self.credit(600)
        self.credit(600)  # same operation id
        self.assertEqual(self.store.balance("ada").spent, 0)

    def test_repeated_settlement_applies_once(self):
        self.credit(600)
        self.grant(60)
        self.store.settle_lease("op-settle", "lease-1", 42, NOW)
        self.store.settle_lease("op-settle", "lease-1", 42, NOW)
        self.assertEqual(self.store.balance("ada").spent, 42)

    def test_reused_operation_id_with_other_arguments_is_an_error(self):
        self.credit(600)
        with self.assertRaises(ReusedOperationId):
            self.store.credit("op-credit", "ada", 900, "test", NOW)

    def test_duplicate_grant_does_not_reserve_twice(self):
        self.credit(600)
        self.grant(60)
        self.grant(60)
        self.assertEqual(self.store.balance("ada").reserved, 60)

    def test_failed_operation_leaves_no_trace_of_its_id(self):
        # A refused grant must not consume the operation id, otherwise a retry
        # after the parent adds credit would replay the refusal instead.
        with self.assertRaises(InsufficientFunds):
            self.grant(60)
        self.credit(600)
        self.grant(60)
        self.assertEqual(self.store.balance("ada").reserved, 60)

    # -- what "given" and "used" mean --------------------------------------

    def test_given_does_not_shrink_when_time_is_spent(self):
        """The balance carries totals, so "given" stays put.  It used to be a
        net figure, which made ``show`` print a total that fell with every
        block and a "used" of always zero."""
        self.credit(600)
        self.grant(60)
        self.store.settle_lease("op-s", "lease-1", 42, NOW)
        balance = self.store.balance("ada")
        self.assertEqual((balance.credited, balance.spent), (600, 42))
        self.assertEqual(balance.available, 558)
        self.assertEqual(self.store.left("ada", BOOT), 558)

    def test_check_notices_a_booking_without_a_lease(self):
        self.credit(600)
        self.grant(60)
        self.store.settle_lease("op-s", "lease-1", 42, NOW)
        # A lease row can be lost while the ledger row cannot: this is the
        # shape of a balance that is quietly too high.
        self.store._conn.execute("DELETE FROM leases WHERE lease_id = 'lease-1'")
        problems = self.store.booking_problems()
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("no such lease", problems[0])

    def test_check_notices_a_settlement_nothing_was_booked_for(self):
        self.credit(600)
        self.grant(60)
        self.store.settle_lease("op-s", "lease-1", 0, NOW)
        self.store._conn.execute(
            "UPDATE leases SET settled_seconds = 42 WHERE lease_id = 'lease-1'"
        )
        problems = self.store.booking_problems()
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("too high", problems[0])

    def test_check_notices_a_booking_larger_than_the_settlement(self):
        self.credit(600)
        self.grant(60)
        self.store.settle_lease("op-s", "lease-1", 42, NOW)
        self.store._conn.execute(
            "UPDATE leases SET settled_seconds = 41 WHERE lease_id = 'lease-1'"
        )
        problems = self.store.booking_problems()
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("+1s", problems[0])

    def test_a_clean_ledger_has_no_complaints(self):
        self.credit(600)
        self.grant(60)
        self.store.settle_lease("op-s", "lease-1", 42, NOW)
        self.assertEqual(self.store.booking_problems(), [])

    # -- unclear consumption -----------------------------------------------

    def test_unclear_charges_the_whole_reservation(self):
        self.credit(600)
        self.grant(60)
        self.store.charge_unclear("op-unclear", "lease-1", NOW)
        balance = self.store.balance("ada")
        self.assertEqual((balance.credited, balance.spent), (600, 60))
        self.assertEqual(balance.reserved, 0)

    def test_unclear_after_settlement_is_refused(self):
        self.credit(600)
        self.grant(60)
        self.store.settle_lease("op-s", "lease-1", 5, NOW)
        with self.assertRaises(LeaseConflict):
            self.store.charge_unclear("op-u", "lease-1", NOW)
        self.assertEqual(self.store.balance("ada").spent, 5)

    # -- deadlines ---------------------------------------------------------

    def test_expired_reports_leases_past_their_deadline(self):
        self.credit(600)
        self.store.add_device("op-device2", "desktop", "Desktop")
        self.store.authorise("op-auth2", "desktop", "ada")
        self.grant(60, lease="early")
        self.store.grant_lease("op-g2", "late", "ada", "desktop", "c2", 60, BOOT + 500, NOW)
        self.assertEqual(self.store.expired(BOOT + 50), [])
        self.assertEqual([l.lease_id for l in self.store.expired(BOOT + 400)], ["early"])
        self.assertEqual(
            [l.lease_id for l in self.store.expired(BOOT + 900)], ["early", "late"]
        )

    def test_a_second_open_lease_on_the_same_device_is_refused(self):
        self.credit(600)
        self.grant(60)
        with self.assertRaises(LeaseConflict):
            self.store.grant_lease("op-g2", "lease-2", "ada", "laptop", "c2", 60,
                                   BOOT + 60, NOW)
        self.assertEqual(self.store.balance("ada").reserved, 60)

    def test_expiry_does_not_settle_by_itself(self):
        self.credit(600)
        self.grant(60)
        self.store.expired(BOOT + 10_000)
        self.assertEqual(self.store.balance("ada").reserved, 60)

    # -- ledger immutability -----------------------------------------------

    def test_ledger_rows_cannot_be_changed(self):
        self.credit(600)
        with self.assertRaises(sqlite3.DatabaseError):
            self.store._conn.execute("UPDATE ledger SET seconds = 9999")
        with self.assertRaises(sqlite3.DatabaseError):
            self.store._conn.execute("DELETE FROM ledger")

    def test_ledger_entries_are_stable_strings(self):
        self.credit(600)
        row = self.store._conn.execute(
            "SELECT child_id, seconds, reason, recorded_at FROM ledger"
        ).fetchone()
        self.assertEqual(tuple(row), ("ada", 600, "test", NOW))

    # -- invariants --------------------------------------------------------

    def test_invariants_hold_through_a_full_cycle(self):
        self.credit(600)
        self.grant(60)
        self.store.settle_lease("op-s", "lease-1", 30, NOW)
        self.store.grant_lease("op-g2", "lease-2", "ada", "laptop", "c2", 120, BOOT, NOW)
        self.store.charge_unclear("op-u", "lease-2", NOW)
        self.assertEqual(self.store.check_invariants(), [])
        self.assertEqual(self.store.balance("ada").available, 600 - 30 - 120)

    def test_invariant_check_detects_a_negative_balance(self):
        # Reach past the API on purpose: the check must catch what the API
        # would never write.
        self.store._conn.execute(
            "INSERT INTO ledger (entry_id, child_id, seconds, reason, recorded_at) "
            "VALUES ('x', 'ada', -60, 'sneaky', ?)",
            (NOW,),
        )
        problems = self.store.check_invariants()
        self.assertEqual(len(problems), 1)
        self.assertIn("negative", problems[0])

    # -- schema ------------------------------------------------------------

    def test_migrate_is_idempotent(self):
        self.assertEqual(self.store.migrate(), SCHEMA_VERSION)
        self.assertEqual(self.store.schema_version, SCHEMA_VERSION)

    def test_migrate_refuses_a_newer_database(self):
        self.store._conn.execute("PRAGMA user_version = 99")
        with self.assertRaises(StoreError):
            self.store.migrate()


class PersistenceTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "ledger.sqlite3")

    def tearDown(self):
        self.dir.cleanup()

    def test_data_survives_reopening(self):
        with Store(self.path) as store:
            store.migrate()
            store.add_child("c", "ada", "Ada")
            store.add_device("d", "laptop", "Laptop")
            store.authorise("a", "laptop", "ada")
            store.credit("cr", "ada", 600, "initial", NOW)
            store.grant_lease("g", "l1", "ada", "laptop", "c1", 60, BOOT, NOW)
        with Store(self.path) as store:
            self.assertEqual(store.migrate(), SCHEMA_VERSION)
            self.assertEqual(store.balance("ada").available, 540)
            self.assertEqual(store.lease("l1").state, "open")

    def test_uncommitted_work_is_lost_on_crash(self):
        # Simulates a process dying mid-transaction: the reservation must not
        # exist afterwards, or the seconds would be bound for ever.
        store = Store(self.path)
        store.migrate()
        store.add_child("c", "ada", "Ada")
        store.add_device("d", "laptop", "Laptop")
        store.authorise("a", "laptop", "ada")
        store.credit("cr", "ada", 600, "initial", NOW)
        store._conn.execute("BEGIN IMMEDIATE")
        store._conn.execute(
            "INSERT INTO leases (lease_id, child_id, device_id, session, "
            "reserved_seconds, deadline_boottime, state, opened_at) "
            "VALUES ('ghost', 'ada', 'laptop', 'c1', 60, ?, 'open', ?)",
            (BOOT, NOW),
        )
        store._conn.close()  # no COMMIT: the transaction dies with the process

        with Store(self.path) as fresh:
            fresh.migrate()
            self.assertEqual(fresh.open_leases(), [])
            self.assertEqual(fresh.balance("ada").available, 600)

    def test_two_concurrent_grants_cannot_overdraw(self):
        with Store(self.path) as store:
            store.migrate()
            store.add_child("c", "ada", "Ada")
            for n in range(4):
                store.add_device(f"d{n}", f"device{n}", f"Device {n}")
                store.authorise(f"a{n}", f"device{n}", "ada")
            store.credit("cr", "ada", 100, "initial", NOW)

        results: list[str] = []
        barrier = threading.Barrier(4)

        def attempt(n: int) -> None:
            with Store(self.path, busy_timeout=10.0) as store:
                store.migrate()
                barrier.wait()
                try:
                    # One device per writer, so the only thing standing between
                    # them and an overdraft is the balance check itself.
                    store.grant_lease(
                        f"op-{n}", f"lease-{n}", "ada", f"device{n}", "c1", 60, BOOT + n * 60, NOW
                    )
                    results.append(f"ok-{n}")
                except InsufficientFunds:
                    results.append(f"refused-{n}")

        threads = [threading.Thread(target=attempt, args=(n,)) for n in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        with Store(self.path) as store:
            reserved = store.balance("ada").reserved
            self.assertEqual(len([r for r in results if r.startswith("ok")]), 1, results)
            self.assertEqual(reserved, 60)
            self.assertEqual(store.check_invariants(), [])


if __name__ == "__main__":
    unittest.main()
