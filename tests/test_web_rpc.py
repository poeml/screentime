"""Authority protocol tests without a live broker."""
import json
import unittest
from screentime import web_rpc, accounts
from screentime.store import Store, NotFound
from screentime.server import Server
from test_server import FakeBroker
from test_protocol import FakeClock


class WebRPCTest(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.store.migrate()
        self.addCleanup(self.store.close)
        self.broker = FakeBroker()
        self.server = Server(self.store, FakeClock(), self.broker, web_commands=True)
        self.server.start()

    def request(self, method, **fields):
        token = "a" * 32
        self.server.on_message(web_rpc.REQUEST + token, json.dumps({
            "v": 1, "method": method, "child": "one", **fields}))
        return self.broker.last(web_rpc.REPLY + token)

    def test_downtime_rpc_validates_and_persists(self):
        self.request("ensure", name="One")
        self.assertFalse(self.request("snapshot")["data"]["downtime_enabled"])
        self.assertFalse(self.request("downtime", operation="web/test/bad", start=1320, end=1320)["ok"])
        self.assertFalse(self.request("downtime", operation="web/test/bad2")["ok"])
        self.assertTrue(self.request("downtime", operation="web/test/set", start=1320, end=480)["ok"])
        self.assertTrue(self.request("downtime", operation="web/test/set", start=1320, end=480)["ok"])
        state = self.request("snapshot")["data"]
        self.assertTrue(state["downtime_enabled"])
        self.assertEqual((state["downtime_start"], state["downtime_end"]), ("22:00", "08:00"))
        self.assertTrue(self.request("downtime", operation="web/test/off", start=None, end=None)["ok"])
        self.assertFalse(self.request("snapshot")["data"]["downtime_enabled"])

    def test_downtime_config_preserves_disabled_settings(self):
        self.request("ensure", name="One")
        self.assertFalse(self.request("downtime_config", operation="web/test/bad",
                                      start=1325, end=490, enabled="false")["ok"])
        self.assertTrue(self.request("downtime_config", operation="web/test/draft",
                                     start=1325, end=490, enabled=False)["ok"])
        state = self.request("snapshot")["data"]
        self.assertFalse(state["downtime_enabled"])
        self.assertFalse(state["downtime_active"])
        self.assertEqual((state["downtime_start"], state["downtime_end"]), ("22:05", "08:10"))
        self.assertTrue(self.request("downtime_config", operation="web/test/on",
                                     start=1325, end=490, enabled=True)["ok"])
        self.assertTrue(self.request("snapshot")["data"]["downtime_enabled"])
        self.assertTrue(self.request("downtime", operation="web/test/off", start=None, end=None)["ok"])
        state = self.request("snapshot")["data"]
        self.assertFalse(state["downtime_enabled"])
        self.assertEqual((state["downtime_start"], state["downtime_end"]), ("22:05", "08:10"))

    def test_downtime_conflict_is_a_specific_normal_rpc_rejection(self):
        self.request("ensure", name="One")
        self.request("adjust", operation="web/test/credit", action="+15")
        clock = self.server.clock
        clock.wall = "2026-12-16T20:55:00Z"
        self.store.add_device("d1", "pc", "PC")
        self.store.authorise("a1", "pc", "one")
        self.store.grant_lease("l1", "lease1", "one", "pc", "s1", 300,
                               clock.boottime() + 300, clock.realtime())
        self.assertTrue(self.request("downtime_config", operation="web/test/safe",
                                     start=1320, end=480, enabled=True)["ok"])
        with self.assertLogs("screentime.web_rpc", level="INFO") as logs:
            result = self.request("downtime_config", operation="web/test/overlap",
                                  start=1319, end=480, enabled=True)
        self.assertEqual(result["error"], "downtime_conflict")
        self.assertFalse(result["ok"])
        self.assertEqual(len(logs.records), 1)
        self.assertEqual(logs.records[0].levelname, "INFO")
        self.assertIsNone(logs.records[0].exc_info)
        self.assertEqual(self.request("snapshot")["data"]["downtime_start"], "22:00")

    def test_history_pages_mix_bookings_and_control_events(self):
        self.request("ensure", name="One")
        self.request("ensure", child="two", name="Two")
        for i in range(35):
            self.store.credit(f"booking/{i}", "one", 300, "test",
                              "2026-12-01T10:00:00Z")
        self.store.credit("other", "two", 300, "test", "2026-12-01T10:00:00Z")
        self.request("adjust", operation="web/test/pause-history", action="pause")
        self.request("adjust", operation="web/test/resume-history", action="resume")
        short = self.request("snapshot")["data"]
        first = self.request("history_snapshot", offset=0)["data"]
        second = self.request("history_snapshot", offset=20)["data"]
        self.assertEqual(len(short["entries"]), 10)
        self.assertEqual(len(first["entries"]), 20)
        self.assertEqual(len(second["entries"]), 17)
        self.assertTrue(first["history_has_more"])
        self.assertFalse(second["history_has_more"])
        ids = [row["operation_id"] for row in first["entries"] + second["entries"]]
        self.assertEqual(len(set(ids)), 37)
        self.assertNotIn("other", ids)
        self.assertIn("web/test/pause-history", ids)
        self.assertIn("web/test/resume-history", ids)
        self.assertEqual(short["entries"], first["entries"][:10])
        for offset in (-1, None, "20", True, 1000001):
            self.assertFalse(self.request("history_snapshot", offset=offset)["ok"])

    def test_provision_and_retry(self):
        self.assertTrue(self.request("ensure", name="One")["ok"])
        self.assertTrue(self.request("adjust", operation="web/test/1", action="+15")["ok"])
        self.assertTrue(self.request("adjust", operation="web/test/1", action="+15")["ok"])
        self.assertTrue(self.request("ensure", name="One")["ok"])
        self.assertEqual(self.request("snapshot")["data"]["left_seconds"], 900)

    def test_snapshot_exposes_relative_reservations_not_unreserved_countdown(self):
        self.request("ensure", name="One")
        self.request("adjust", operation="web/test/1", action="+15")
        self.store.add_device("d1", "pc", "PC")
        self.store.authorise("a1", "pc", "one")
        self.store.grant_lease("l1", "lease1", "one", "pc", "s1",
                               300, 400, "2026-12-09T12:00:00Z", opened_boottime=100)
        state = accounts.snapshot(self.store, "one", 150)
        self.assertEqual(state["left_seconds"], 850)
        self.assertEqual(state["available_seconds"], 600)
        self.assertEqual(state["lease_remaining_ms"], [250000])
        state = accounts.snapshot(self.store, "one", 500)
        self.assertEqual(state["left_seconds"], 600)
        self.assertEqual(state["lease_remaining_ms"], [0])

    def test_pause_preserves_credit(self):
        self.request("ensure", name="One")
        self.request("adjust", operation="web/test/1", action="+15")
        self.request("adjust", operation="web/test/2", action="pause")
        state = self.request("snapshot")["data"]
        self.assertEqual(state["left_seconds"], 900)
        self.assertTrue(state["blocked"])
        self.assertEqual({e["reason"] for e in state["entries"]}, {"pause", "parent web grant"})
        self.assertEqual({e["reason"]: e["operation_id"] for e in state["entries"]},
                         {"pause": "web/test/2", "parent web grant": "web/test/1"})

    def test_disabled_by_default(self):
        server = Server(self.store, FakeClock(), self.broker)
        server.on_message(web_rpc.REQUEST + "b"*32, json.dumps(
            {"v": 1, "method": "ensure", "child": "two", "name": "Two"}))
        with self.assertRaises(NotFound):
            accounts.snapshot(self.store, "two", 0)

    def test_missing_and_invalid(self):
        self.assertEqual(self.request("snapshot")["error"], "not_found")
        self.assertEqual(self.request("ensure", name="")["error"], "refused")


    def test_credit_push_only_after_commit_to_authorised_devices(self):
        from screentime import wire
        self.request("ensure", name="One")
        self.store.add_device("d1", "pc", "PC")
        self.store.add_device("d2", "other", "Other")
        self.store.authorise("a1", "pc", "one")
        topic = wire.topic_down("one", "pc")
        self.assertTrue(self.request("adjust", operation="web/test/push", action="+5")["ok"])
        self.assertEqual(self.broker.last(topic)["type"], wire.CREDIT_CHANGED)
        self.assertEqual(self.broker.last(topic)["credited_s"], 300)
        self.assertEqual(self.broker.last(topic)["left_s"], 300)
        self.assertNotIn(topic, self.broker.retained)
        self.assertIsNone(self.broker.last(wire.topic_down("one", "other")))
        self.assertTrue(self.request("adjust", operation="web/test/push", action="+5")["ok"])
        self.assertEqual(len(self.broker.of(topic)), 1)
        self.assertFalse(self.request("adjust", operation="web/test/push", action="+15")["ok"])
        self.assertEqual(len(self.broker.of(topic)), 1)

    def test_credit_while_blocked_is_not_a_lease(self):
        from screentime import wire
        self.request("ensure", name="One")
        self.store.add_device("d1", "pc", "PC")
        self.store.authorise("a1", "pc", "one")
        self.request("adjust", operation="web/test/pause", action="pause")
        self.request("adjust", operation="web/test/push", action="+5")
        topic = wire.topic_down("one", "pc")
        self.assertTrue(self.broker.last(topic)["blocked"])
        self.assertEqual(self.store.open_leases("one"), [])
        self.request("adjust", operation="web/test/resume", action="resume")
        self.assertTrue(self.broker.last(topic)["resumed"])
        self.assertFalse(self.broker.last(topic)["blocked"])


    def test_batch_credit_is_one_entry_and_one_push(self):
        from screentime import wire
        self.request("ensure", name="One")
        self.store.add_device("d1", "pc", "PC")
        self.store.authorise("a1", "pc", "one")
        topic = wire.topic_down("one", "pc")
        for _ in range(2):
            self.assertTrue(self.request("adjust", operation="web/test/batch", action="+85")["ok"])
        self.assertEqual(self.store.balance("one").available, 5100)
        self.assertEqual(len(self.broker.of(topic)), 1)
        self.assertEqual(self.broker.last(topic)["credited_s"], 5100)
        self.assertEqual(len(self.request("snapshot")["data"]["entries"]), 1)
        for action in ("+0", "+7", "+1445", "-1445", "+005"):
            self.assertFalse(self.request("adjust", operation="web/test/" + action, action=action)["ok"])
        self.assertEqual(self.store.balance("one").available, 5100)
