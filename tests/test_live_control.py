# SPDX-License-Identifier: GPL-3.0-or-later
"""Live control integration, with a deterministic clock and separate MQTT queues."""
import json
import unittest
from types import SimpleNamespace
from screentime import accounts, wire, web_rpc
from screentime.config import ClientConfig
from screentime.client_runtime import Meter
from screentime.server import Server
from screentime.store import Store, NotAuthorised
from test_protocol import FakeClock
from test_server import FakeBroker
from test_client import FakeLink


class LiveControlTest(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.store.migrate()
        self.addCleanup(self.store.close)
        self.store.add_child("c", "ada", "Ada")
        self.store.add_device("d", "pc", "PC")
        self.store.authorise("a", "pc", "ada", trusted_meter=True)
        self.store.credit("credit", "ada", 1800, "test", "2026-12-09T12:00:00Z")
        self.clock = FakeClock()
        self.broker = FakeBroker()
        self.server = Server(self.store, self.clock, self.broker, web_commands=True)
        self.server.start()
        self.link = FakeLink()
        self.denials = []
        self.m = Meter(ClientConfig(child="ada", device="pc", user="ada"),
                       self.clock, self.link, True,
                       lambda sid, reason: self.denials.append((sid, reason)),
                       lambda *args: None)
        self.up_index = self.down_index = 0
        self.m.observe(True, SimpleNamespace(id="3"))
        self.m.step()
        self.pump()
        self.assertTrue(self.m.client.running)
        self.old = self.m.client.lease_id
        self.clock.advance(60)

    def pump(self):
        # FakeLink records decoded messages, FakeBroker records encoded ones.
        # Deliver all messages in order without recursive network callbacks.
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
                    self.m.receive(topic, payload)
                progressed = True
            if not progressed:
                return
        self.fail("message loop did not become quiescent")

    def adjust(self, action, op="web/test/change", **fields):
        self.server.on_message(web_rpc.REQUEST + "a" * 32, json.dumps(
            {"v":1, "method":"adjust", "child":"ada", "operation":op,
             "action":action, **fields}))
        return self.broker.last(web_rpc.REPLY + "a" * 32)

    def state(self):
        return accounts.snapshot(self.store, "ada", self.clock.boottime(), live=True)

    def test_online_debit_replaces_lease_without_extra_grace(self):
        result = self.adjust("-5")
        self.assertTrue(result["ok"])
        self.assertTrue(result["data"]["pending"])
        self.assertEqual(self.state()["left_seconds"], 1740)
        self.assertEqual(self.state()["pending_action"], "-5")
        self.assertEqual(self.store.lease(self.old).state, "open")
        self.pump()
        self.assertIsNone(self.state()["pending_action"])
        self.assertEqual(self.state()["left_seconds"], 1440)
        self.assertEqual(self.store.lease(self.old).settled_seconds, 60)
        self.m.step()
        self.pump()
        self.assertTrue(self.m.client.running)
        self.assertNotEqual(self.m.client.lease_id, self.old)
        self.assertEqual(self.m.client.total_remaining(), 1440)
        self.assertEqual(self.denials, [])
        self.assertEqual(self.store.check_invariants(), [])
        # Retry after completion returns the same booked result, not a debit.
        self.assertEqual(self.adjust("-5")["data"]["seconds"], -300)
        self.assertEqual(self.state()["left_seconds"], 1440)

    def test_pause_retains_unused_credit_and_resume_wakes(self):
        self.assertTrue(self.adjust("pause")["data"]["pending"])
        self.assertTrue(self.state()["blocked"])
        self.assertEqual(self.state()["left_seconds"], 1740)
        self.pump()
        self.assertEqual(len(self.denials), 1)
        self.assertIsNone(self.state()["pending_action"])
        self.assertEqual(self.state()["left_seconds"], 1740)
        self.assertEqual(self.store.open_leases("ada"), [])
        self.assertTrue(self.adjust("resume", "web/test/resume")["ok"])
        self.pump()
        self.m.step()
        self.pump()
        self.assertTrue(self.m.client.running)
        self.assertFalse(self.state()["blocked"])
        self.assertEqual(self.state()["left_seconds"], 1740)

    def test_real_pause_waits_for_observation_not_lock_request(self):
        self.m.dry_run = False
        self.adjust("pause")
        self.pump()
        self.assertEqual(len(self.denials), 1)
        self.assertEqual(self.link.count(wire.RETURNED), 0)
        self.assertEqual(self.store.lease(self.old).state, "open")
        self.m.observe(False, None)
        self.m.step()
        self.pump()
        self.assertEqual(self.link.count(wire.RETURNED), 0)
        self.clock.advance(2)
        self.m.observe(True, None)
        self.m.step()
        self.pump()
        self.assertEqual(self.link.count(wire.RETURNED), 1)
        self.assertIsNone(self.state()["pending_action"])
        self.assertEqual(self.state()["left_seconds"], 1738)

    def test_offline_reservation_is_never_released_early(self):
        self.adjust("-5")
        # No delivery to the client: server can neither assume a lock nor
        # hand the outstanding reservation to another device.
        self.store.add_device("other", "other", "Other")
        self.store.authorise("other-a", "other", "ada")
        with self.assertRaises(NotAuthorised):
            self.store.grant_lease("other-grant", "other-lease", "ada", "other", "4",
                                   300, self.clock.boottime()+300, "2026-12-09T12:00:00Z")
        self.assertFalse(self.adjust("+5", "web/test/concurrent")["ok"])
        self.assertEqual(self.state()["pending_action"], "-5")
        self.assertEqual(self.store.balance("ada").reserved, 900)
        # Reconstruct the server as after restart; barrier remains durable.
        self.server = Server(self.store, self.clock, self.broker, web_commands=True)
        self.server.start()
        self.server.sweep()
        self.assertEqual(self.store.balance("ada").reserved, 900)
        self.clock.advance(840)
        self.server.sweep()
        self.assertEqual(self.state()["left_seconds"], 600)
        self.assertIsNone(self.state()["pending_action"])
        self.assertEqual(self.store.lease(self.old).settled_seconds, 900)
        self.assertEqual(self.store.check_invariants(), [])

    def test_multiple_reservations_wait_for_every_device(self):
        self.store.add_device("d2", "pc2", "PC 2")
        self.store.authorise("a2", "pc2", "ada", trusted_meter=True)
        self.store.grant_lease("other-grant", "other-lease", "ada", "pc2", "4",
                               600, self.clock.boottime()+600, "2026-12-09T12:00:00Z")
        self.adjust("-5")
        self.pump()
        # PC returned its own grant; PC2 has not returned anything.
        self.assertEqual(self.state()["pending_action"], "-5")
        self.assertEqual(self.store.balance("ada").reserved, 600)
        self.assertIsNotNone(self.m.returning)
        self.assertFalse(self.adjust("resume", "web/test/early-resume")["ok"])
        self.clock.advance(10)
        self.server.on_message(wire.topic_up("ada", "pc2"), wire.encode(
            wire.message(wire.RETURNED, "second-return", operation="web/test/change",
                         lease="other-lease", used_s=10)))
        self.pump()
        self.assertIsNone(self.state()["pending_action"])
        self.assertEqual(self.state()["left_seconds"], 1430)
        self.assertEqual(self.store.check_invariants(), [])

    def test_return_from_wrong_device_is_ignored(self):
        self.adjust("pause")
        msg = wire.message(wire.RETURNED, "wrong", operation="web/test/change",
                           lease=self.old, used_s=0)
        self.server.on_message(wire.topic_up("ada", "wrong"), wire.encode(msg))
        self.assertEqual(self.store.lease(self.old).state, "open")
        self.assertEqual(self.state()["pending_action"], "pause")

    def test_lost_completion_retries_without_second_settlement(self):
        self.adjust("-5")
        # Deliver the return, then ACK to the server but drop control/done.
        topic = wire.topic_down("ada", "pc")
        message = self.broker.last(topic)
        self.m.receive(topic, wire.encode(message))
        ack_topic, ack = self.link.sent[-1]
        self.server.on_message(ack_topic, wire.encode(ack))
        self.assertIsNone(self.state()["pending_action"])
        self.assertIsNotNone(self.m.returning)
        self.down_index = len(self.broker.published)
        self.up_index = len(self.link.sent)
        self.clock.advance(2)
        self.m.step()
        self.pump()
        self.assertIsNone(self.m.returning)
        self.assertEqual(self.state()["left_seconds"], 1440)
        self.assertEqual(self.store.check_invariants(), [])

    def test_reset_waits_for_return_and_never_resurrects_credit(self):
        self.assertTrue(self.adjust("reset", expected=1800)["data"]["pending"])
        self.assertGreater(self.state()["left_seconds"], 0)
        self.pump()
        self.assertEqual(self.state()["left_seconds"], 0)
        self.assertEqual(self.store.open_leases("ada"), [])
        self.assertFalse(self.state()["blocked"])
        self.assertEqual(self.store.check_invariants(), [])

    def test_debit_handoff_times_out_without_replacement(self):
        self.adjust("-5")
        # Drop all messages after the local client has relinquished its grant.
        self.m.receive(wire.topic_down("ada", "pc"), wire.encode(
            self.broker.last(wire.topic_down("ada", "pc"))))
        self.clock.advance(3)
        self.m.step()
        self.assertEqual(len(self.denials), 1)
        self.assertIsNone(self.m.client)
        self.assertIsNotNone(self.m.returning)

    def test_unlimited_mode_switch_replaces_paid_lease_without_charging_free_time(self):
        self.assertTrue(self.adjust("unlimited", "web/test/free")["data"]["pending"])
        self.pump()
        self.m.step()
        self.pump()
        self.assertTrue(self.m.client.running)
        self.assertTrue(self.m.client.unlimited)
        self.assertEqual(self.state()["left_seconds"], 1740)
        self.clock.advance(60)
        self.assertTrue(self.adjust("limited", "web/test/limit")["data"]["pending"])
        self.pump()
        self.m.step()
        self.pump()
        self.assertTrue(self.m.client.running)
        self.assertFalse(self.m.client.unlimited)
        self.assertEqual(self.state()["left_seconds"], 1740)
        self.assertEqual(self.store.check_invariants(), [])

    def test_retire_child_through_rpc_withdraws_running_grant(self):
        self.server.on_message(web_rpc.REQUEST + "a" * 32, json.dumps(
            {"v": 1, "method": "retire_child", "child": "ada"}))
        reply = self.broker.last(web_rpc.REPLY + "a" * 32)
        self.assertTrue(reply["ok"])
        self.assertTrue(reply["data"]["retired"])
        self.assertTrue(self.store.is_blocked("ada"))
        self.pump()
        self.assertEqual(self.store.open_leases("ada"), [])
        self.assertTrue(self.denials)
        self.assertFalse(self.state()["unlimited"])
        self.assertEqual(self.store.check_invariants(), [])
