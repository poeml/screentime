# SPDX-License-Identifier: GPL-3.0-or-later
"""Metered usage: independent authority/client clocks, durable outbox and retries."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

from screentime import accounts, wire
from screentime.client_runtime import Meter
from screentime.config import ClientConfig
from screentime.server import Server
from screentime.store import Store, StoreError, NotAuthorised
from screentime.usage_journal import UsageJournal
from test_client import FakeLink
from test_protocol import FakeClock
from test_server import FakeBroker

STAMP = "2026-12-10T08:00:00Z"


class UsageTest(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.store.migrate()
        self.addCleanup(self.store.close)
        self.store.add_child("c", "ada", "Ada")
        self.store.add_device("d", "pc", "PC")
        self.store.authorise("a", "pc", "ada", trusted_meter=True)
        self.store.credit("credit", "ada", 3600, "test", STAMP)
        self.server_clock = FakeClock()
        self.clock = FakeClock(boot=4000)
        self.broker = FakeBroker()
        self.server = Server(self.store, self.server_clock, self.broker)
        self.server.start()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "usage.db"
        self.journal = None
        self.addCleanup(self.close_journal)
        self.link = FakeLink()
        self.denials = []
        self.up_index = self.down_index = 0
        self.make_meter()
        self.enter()
        self.old = self.m.client.lease_id
        self.assertTrue(self.store.is_metered(self.old))

    def close_journal(self):
        if self.journal is not None:
            self.journal.close()
            self.journal = None

    def make_meter(self, boot="boot-a"):
        self.journal = UsageJournal(self.path, self.clock, boot_id=boot)
        self.m = Meter(ClientConfig(child="ada", device="pc", user="ada"),
                       self.clock, self.link, True, lambda *x: self.denials.append(x),
                       lambda *x: None, journal=self.journal)

    def advance(self, seconds):
        self.clock.advance(seconds)
        self.server_clock.advance(seconds)

    def sleep(self, seconds):
        self.clock.suspend(seconds)
        self.server_clock.advance(seconds)
        self.server.sweep()

    def pump(self, drop_ack=False, drop_lease=False, drop_abandon_ack=False):
        for _ in range(50):
            progressed = False
            while self.up_index < len(self.link.sent):
                topic, payload = self.link.sent[self.up_index]
                self.up_index += 1
                self.server.on_message(topic, wire.encode(payload))
                progressed = True
            while self.down_index < len(self.broker.published):
                topic, payload, _ = self.broker.published[self.down_index]
                self.down_index += 1
                if topic == wire.topic_down("ada", "pc"):
                    kind = wire.decode(payload)["type"]
                    if not ((drop_ack and kind == wire.USAGE_ACK) or
                            (drop_lease and kind == wire.LEASE) or
                            (drop_abandon_ack and kind == wire.HELLO_ABANDON_ACK)):
                        self.m.receive(topic, payload)
                progressed = True
            if not progressed:
                return
        self.fail("message loop did not become quiescent")

    def enter(self):
        self.m.observe(True, NS(id="3"))
        self.m.step()
        self.pump()
        self.assertTrue(self.m.client.running)

    def left(self):
        return self.store.left("ada", self.server_clock.boottime())

    def lost_hello_after_resume(self):
        """The authority grants on wake; the MQTT reply disappears before lock."""
        self.advance(120)
        self.m.observe(True, None)
        self.m.step()
        self.pump()
        self.assertEqual(self.left(), 3480)
        self.sleep(478)
        self.m.dry_run = False
        self.m.observe(True, NS(id="3"))
        self.m.step()
        request = self.link.last(wire.HELLO)
        self.assertEqual(self.journal.admissions(), [request["id"]])
        self.pump(drop_lease=True)
        lost = self.store.open_leases("ada")[0].lease_id
        self.assertNotEqual(lost, self.old)
        self.advance(4)
        self.m.step()
        self.assertIsNone(self.m.client)
        self.assertTrue(self.denials)
        self.m.observe(True, None)
        return request, lost

    def test_resume_lost_grant_recovers_without_reboot_or_false_charge(self):
        request, lost = self.lost_hello_after_resume()
        self.link.fail = True
        self.m.step()
        self.advance(660)  # eleven minutes blocked; grant still open
        self.link.fail = False
        self.m.step()
        self.pump()
        self.assertEqual(self.store.lease(lost).settled_seconds, 0)
        self.assertEqual(self.left(), 3480)
        self.assertEqual(self.journal.admissions(), [])
        # The locked client probes eligibility before attempting a new lease.
        self.m.step()
        self.pump()
        self.enter()
        fresh = self.m.client.lease_id
        self.assertNotEqual(fresh, lost)
        self.assertEqual(self.m.client.total_remaining(), 3480)
        # A delayed/replayed HELLO is retired even with a newer lease open.
        self.server.on_message(wire.topic_up("ada", "pc"), wire.encode(request))
        self.pump()
        self.assertEqual(self.store.open_leases("ada")[0].lease_id, fresh)
        self.advance(300)
        self.m.observe(True, None)
        self.m.step()
        self.pump()
        self.assertEqual(self.store.lease(fresh).settled_seconds, 300)
        self.assertEqual(self.left(), 3180)
        self.assertEqual(self.store.check_invariants(), [])

    def test_sleep_replaces_link_while_locked_and_rejects_a_queued_reply(self):
        self.m.dry_run = False
        self.m.observe(True, None)
        self.m.step()
        self.pump()
        old = self.link
        new = FakeLink()
        def resume():
            self.assertIs(self.m.link, old)
            self.m.link = new
        self.m.on_resume = resume
        self.sleep(85639)
        # A message from the old thread can precede logind's wake signal.
        self.m.receive(wire.topic_down("ada", "pc"), wire.encode(wire.message(
            wire.CREDIT_CHANGED, "stale", credited_s=60, left_s=60, blocked=False, resumed=False)))
        self.assertIs(self.m.link, new)
        self.assertNotIn("stale", self.m.seen_credit)
        self.m.step()
        self.m.subscription_ready()
        self.m.step()
        self.assertEqual(new.sent, [])
        self.link, self.up_index = new, 0
        self.enter()
        self.assertEqual(new.count(wire.HELLO), 1)
        self.assertEqual(self.denials, [])

    def test_suback_immediately_retries_outbox_before_new_grant(self):
        self.advance(20)
        self.m.dry_run = False
        self.sleep(120)
        self.link.fail = True
        self.m.step()
        self.assertEqual(self.journal.pending(), [(self.old, 20)])
        self.link.fail = False
        self.m.subscription_ready()
        self.m.step()
        self.assertEqual(self.link.last()["type"], wire.USAGE_FINAL)
        self.assertIsNone(self.m.client)
        self.pump()
        self.enter()
        self.assertEqual(self.left(), 3580)
        self.assertEqual(self.denials, [])
        self.assertEqual(self.store.check_invariants(), [])

    def test_never_applied_admission_survives_restart_expiry_and_lost_ack(self):
        request, lost = self.lost_hello_after_resume()
        self.close_journal()  # crash while the HELLO is still unresolved
        self.sleep(3600)
        self.assertEqual(self.store.lease(lost).settled_seconds, 900)
        self.make_meter("boot-b")
        self.assertEqual(self.journal.admissions(), [request["id"]])
        self.m.step()
        self.pump(drop_abandon_ack=True)
        self.assertEqual(self.store.lease(lost).settled_seconds, 0)
        self.assertEqual(self.left(), 3480)
        self.assertEqual(self.journal.admissions(), [request["id"]])
        self.advance(2)
        self.m.step()
        self.pump()
        self.assertEqual(self.journal.admissions(), [])
        self.assertEqual(self.left(), 3480)
        self.enter()
        self.assertEqual(self.m.client.total_remaining(), 3480)
        self.assertEqual(self.store.check_invariants(), [])

    def test_abandon_before_hello_delivery_cannot_create_a_late_lease(self):
        self.m.observe(True, None)
        self.m.step()
        self.pump()
        self.m.dry_run = False
        self.link.fail = True
        self.m.observe(True, NS(id="3"))
        self.m.step()
        operation = self.journal.admissions()[0]
        self.advance(4)
        self.m.step()
        self.m.observe(True, None)
        self.link.fail = False
        self.m.step()
        self.pump()
        self.assertEqual(self.journal.admissions(), [])
        self.server.on_message(wire.topic_up("ada", "pc"), wire.encode(
            wire.message(wire.HELLO, operation, session="3", lease=None, durable_usage=True)))
        self.pump()
        self.assertEqual(self.store.open_leases("ada"), [])
        self.assertEqual(self.left(), 3600)

    def test_abandoning_a_recovery_hello_cannot_refund_an_older_grant(self):
        self.advance(120)
        operation = "pc/hello/recovery"
        self.server.on_message(wire.topic_up("ada", "pc"), wire.encode(
            wire.message(wire.HELLO, operation, session="3", lease=None, durable_usage=True)))
        self.server.on_message(wire.topic_up("ada", "pc"), wire.encode(
            wire.message(wire.HELLO_ABANDON, operation + "/abandon", hello=operation)))
        self.assertEqual(self.store.lease(self.old).state, "open")
        self.assertEqual(self.journal.admissions(), [])
        self.m.observe(True, None)
        self.m.step()
        self.pump()
        self.assertEqual(self.store.lease(self.old).settled_seconds, 120)
        self.assertEqual(self.left(), 3480)

    def test_suspend_after_renewal_refunds_only_unused_time(self):
        self.advance(600)
        self.m.step()
        self.pump()
        self.assertEqual(self.m.client.reserved, 1800)
        self.advance(84)
        self.sleep(9840)
        self.assertEqual(self.store.lease(self.old).settled_seconds, 1800)
        self.m.step()
        self.assertIsNone(self.m.client)
        self.pump()
        self.assertEqual(self.store.lease(self.old).settled_seconds, 684)
        self.assertEqual(self.left(), 2916)
        self.m.step()
        self.pump()
        self.assertTrue(self.m.client.running)
        self.assertNotEqual(self.m.client.lease_id, self.old)
        self.assertEqual(self.m.client.total_remaining(), 2916)
        self.assertEqual(self.store.balance("ada").credited, 3600)
        self.assertEqual(self.store.balance("ada").spent, 684)
        self.assertEqual(self.store.check_invariants(), [])

    def test_short_suspend_returns_still_open_grant_without_waiting_for_expiry(self):
        self.advance(120)
        self.sleep(180)
        self.assertEqual(self.store.lease(self.old).state, "open")
        self.m.step()
        self.pump()
        self.assertEqual(self.store.lease(self.old).settled_seconds, 120)
        self.assertEqual(self.left(), 3480)
        self.enter()
        self.assertNotEqual(self.m.client.lease_id, self.old)
        self.assertEqual(self.left(), 3480)

    def test_live_debit_still_works_with_metered_grants(self):
        self.advance(120)
        accounts.adjust_live(self.store, "ada", "debit", "-5", None,
                             self.server_clock.boottime())
        self.server._advance_adjustment("ada")
        self.pump()
        self.m.step()
        self.pump()
        self.assertEqual(self.left(), 3180)
        self.assertEqual(self.store.lease(self.old).settled_seconds, 120)
        self.assertIsNone(self.m.returning)
        self.m.step()
        self.pump()
        self.assertTrue(self.m.client.running)
        self.assertEqual(self.m.client.total_remaining(), 3180)
        self.assertEqual(self.denials, [])

    def test_pending_reset_cancels_refund_after_offline_expiry(self):
        self.advance(120)
        self.m.close()
        accounts.adjust_live(self.store, "ada", "reset", "reset", 3480,
                             self.server_clock.boottime())
        self.sleep(3600)
        self.assertIsNone(self.store.pending_adjustment("ada"))
        self.assertEqual(self.left(), 0)
        self.m.step()
        self.pump()
        self.assertEqual(self.left(), 0)
        self.assertEqual(self.journal.pending(), [])

    def test_screen_lock_preserves_credit_without_sleep(self):
        self.advance(120)
        self.m.observe(True, None)
        self.m.step()
        self.pump()
        self.assertEqual(self.left(), 3480)
        self.advance(3600)
        self.enter()
        self.assertEqual(self.left(), 3480)

    def test_offline_lock_final_report_survives_reboot_and_lost_ack(self):
        self.advance(120)
        self.link.fail = True
        self.m.observe(True, None)
        self.m.step()
        self.assertEqual(self.journal.pending(), [(self.old, 120)])
        self.close_journal()
        self.sleep(3600)
        self.clock = FakeClock(boot=10)
        self.link.fail = False
        self.make_meter("boot-b")
        self.m.observe(True, NS(id="3"))
        self.m.step()
        self.assertIsNone(self.m.client)
        self.pump(drop_ack=True)
        self.assertEqual(self.left(), 3480)
        self.assertEqual(self.journal.pending(), [(self.old, 120)])
        self.advance(2)
        self.m.step()
        self.pump()
        self.assertEqual(self.journal.pending(), [])
        self.enter()
        self.assertEqual(self.left(), 3480)
        self.assertEqual(self.store.check_invariants(), [])

    def test_clean_shutdown_before_reboot(self):
        self.advance(42)
        self.m.close()  # run_client finally queues the final report
        self.close_journal()
        self.sleep(7200)
        self.clock = FakeClock(boot=5)
        self.make_meter("boot-b")
        self.m.step()
        self.pump()
        self.assertEqual(self.left(), 3558)
        self.enter()
        self.assertEqual(self.left(), 3558)

    def test_unclean_restart_same_boot_counts_only_awake_gap(self):
        self.advance(15)
        self.m.step()
        self.close_journal()  # no clean finalization
        self.sleep(3600)
        self.advance(5)
        self.make_meter()
        self.m.step()
        self.pump()
        self.assertEqual(self.left(), 3580)
        self.assertEqual(self.store.check_invariants(), [])

    def test_unclean_reboot_keeps_conservative_charge(self):
        self.advance(15)
        self.m.step()
        self.close_journal()
        self.sleep(3600)
        self.clock = FakeClock(boot=5)
        self.make_meter("boot-b")
        self.m.step()
        self.pump()
        self.assertEqual(self.left(), 2700)

    def test_reset_after_expiry_cancels_late_refund(self):
        self.advance(120)
        self.m.close()
        self.sleep(3600)
        self.assertTrue(self.store.has_provisional_usage("ada"))
        accounts.adjust_live(self.store, "ada", "reset", "reset", 2700,
                             self.server_clock.boottime())
        self.assertEqual(self.left(), 0)
        self.m.step()
        self.pump()
        self.assertEqual(self.left(), 0)
        self.assertEqual(self.journal.pending(), [])
        self.assertEqual(self.store.check_invariants(), [])

    def test_live_pause_retains_unused_and_waits_for_observed_lock(self):
        self.advance(120)
        self.m.dry_run = False
        accounts.adjust_live(self.store, "ada", "pause", "pause", None,
                             self.server_clock.boottime())
        self.server._advance_adjustment("ada")
        self.pump()
        self.assertTrue(self.denials)
        self.assertEqual(self.store.lease(self.old).state, "open")
        self.assertEqual(self.journal.pending(), [])
        self.advance(2)
        self.m.observe(True, None)
        self.m.step()
        self.pump()
        self.assertEqual(self.left(), 3478)
        self.assertIsNone(self.store.pending_adjustment("ada"))
        self.assertTrue(self.store.is_blocked("ada"))
        self.assertEqual(self.store.check_invariants(), [])

    def test_same_report_twice_cannot_credit_twice_or_change_amount(self):
        self.sleep(3600)
        first = self.store.final_usage("ada", "pc", self.old, 120, STAMP)
        again = self.store.final_usage("ada", "pc", self.old, 120, STAMP)
        self.assertEqual(first, again)
        self.assertEqual(self.left(), 3480)
        with self.assertRaises(StoreError):
            self.store.final_usage("ada", "pc", self.old, 0, STAMP)
        with self.assertRaises(StoreError):
            self.store.final_usage("ada", "other", self.old, 120, STAMP)
        self.assertEqual(self.left(), 3480)
        self.assertEqual(self.store.check_invariants(), [])

    def test_late_heartbeat_cannot_reopen_finalized_lease(self):
        self.advance(120)
        self.m.close()
        self.m.step()
        self.pump()
        self.server.on_message(wire.topic_up("ada", "pc"), wire.encode(
            wire.message(wire.BEAT, "stale-beat", lease=self.old, session="3",
                         durable_usage=True)))
        self.assertEqual(self.store.open_leases("ada"), [])
        self.assertEqual(self.left(), 3480)

    def test_legacy_grant_cannot_be_refunded(self):
        self.store.add_device("old-device", "old", "Old")
        self.store.authorise("old-a", "old", "ada")
        result = self.server.keeper.keep_alive("old-hello", "ada", "old", "4")
        self.assertFalse(self.store.is_metered(result.lease_id))
        self.sleep(3600)
        with self.assertRaises(StoreError):
            self.store.final_usage("ada", "old", result.lease_id, 0, STAMP)

    def test_zero_balance_reset_invalidates_provisional_refund(self):
        self.store.credit("debit", "ada", -2700, "test", STAMP)
        self.sleep(3600)
        self.assertEqual(self.left(), 0)
        accounts.adjust_live(self.store, "ada", "reset-zero", "reset", 0,
                             self.server_clock.boottime())
        self.store.final_usage("ada", "pc", self.old, 120, STAMP)
        self.assertEqual(self.left(), 0)
        self.assertEqual(self.store.check_invariants(), [])
