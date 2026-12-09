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

    def test_provision_and_retry(self):
        self.assertTrue(self.request("ensure", name="One")["ok"])
        self.assertTrue(self.request("adjust", operation="web/test/1", action="+15")["ok"])
        self.assertTrue(self.request("adjust", operation="web/test/1", action="+15")["ok"])
        self.assertTrue(self.request("ensure", name="One")["ok"])
        self.assertEqual(self.request("snapshot")["data"]["left_seconds"], 900)

    def test_pause_preserves_credit(self):
        self.request("ensure", name="One")
        self.request("adjust", operation="web/test/1", action="+15")
        self.request("adjust", operation="web/test/2", action="pause")
        state = self.request("snapshot")["data"]
        self.assertEqual(state["left_seconds"], 900)
        self.assertTrue(state["blocked"])
        self.assertEqual({e["reason"] for e in state["entries"]}, {"pause", "parent web grant"})

    def test_disabled_by_default(self):
        server = Server(self.store, FakeClock(), self.broker)
        server.on_message(web_rpc.REQUEST + "b"*32, json.dumps(
            {"v": 1, "method": "ensure", "child": "two", "name": "Two"}))
        with self.assertRaises(NotFound):
            accounts.snapshot(self.store, "two", 0)

    def test_missing_and_invalid(self):
        self.assertEqual(self.request("snapshot")["error"], "not_found")
        self.assertEqual(self.request("ensure", name="")["error"], "refused")
