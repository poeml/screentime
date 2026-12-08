"""A server and a client, talking over a bus that is a pair of dicts."""

import json
import unittest

from screentime import wire

_ops = iter(range(1, 10 ** 6))
from screentime.client import Client
from screentime.server import Server
from screentime.store import Store

from test_protocol import FakeClock


class Bus:
    """Delivers messages synchronously and records them."""

    def __init__(self):
        self.subscribers = []
        self.log = []

    def publish(self, topic, payload, retain=False):
        body = json.loads(payload)
        self.log.append((topic, body))
        for pattern, handler in list(self.subscribers):
            if _match(pattern, topic):
                handler(topic, payload)

    def subscribe(self, pattern, handler):
        self.subscribers.append((pattern, handler))

    def messages(self, kind):
        return [b for _, b in self.log if b.get("type") == kind]


def _match(pattern, topic):
    p, t = pattern.split("/"), topic.split("/")
    for i, part in enumerate(p):
        if part == "#":
            return True
        if i >= len(t):
            return False
        if part != "+" and part != t[i]:
            return False
    return len(p) == len(t)


class Link:
    def __init__(self, bus):
        self.bus = bus

    def send(self, topic, payload):
        self.bus.publish(topic, payload)


class EndToEndTest(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.store.migrate()
        self.store.add_child("c", "ada", "Ada")
        self.store.add_device("d", "laptop", "Laptop")
        self.store.authorise("a", "laptop", "ada")
        self.store.credit("cr", "ada", 20 * 60, "start", "2026-12-07T08:00:00Z")
        self.clock = FakeClock()
        self.bus = Bus()
        self.server = Server(self.store, self.clock, self.bus, default_chunk=300)
        self.server.start()
        self.locks = []
        self.client = Client(
            "ada", "laptop", "s42", Link(self.bus), self.clock, lock=self.locks.append
        )
        self.bus.subscribe(wire.topic_down("ada", "laptop"), self.client.on_message)

    def tearDown(self):
        self.store.close()

    def run_for(self, seconds, step=1):
        for _ in range(0, seconds, step):
            self.client.tick()
            self.server.sweep()
            self.clock.advance(step)

    def test_a_session_is_granted_renewed_and_ends_when_the_budget_is_spent(self):
        self.run_for(20 * 60 + 5)
        self.assertTrue(self.client.locked, "the client should have locked")
        balance = self.store.balance("ada")
        self.assertEqual(balance.reserved, 0, "no lease may be left reserved")
        self.assertEqual(balance.available, 0, "exactly the budget should be spent")
        self.assertGreaterEqual(len(self.bus.messages("lease")), 2)

    def test_the_client_keeps_working_while_the_network_is_gone(self):
        self.client.tick()            # hello
        self.client.tick()            # (answered synchronously)
        self.assertTrue(self.client.running)
        self.bus.subscribers.clear()  # the link is gone
        self.run_for(240)
        self.assertFalse(self.client.locked)
        self.assertAlmostEqual(self.client.remaining(), 60, delta=2)

    def test_a_revoke_ends_the_session_before_the_lease_expires(self):
        self.client.tick()
        self.assertTrue(self.client.running)
        self.server.on_message(
            wire.topic_command("ada"),
            wire.encode(wire.message("revoke", "r-1", reason="dinner")),
        )
        self.assertTrue(self.client.locked, "the lock reaches the client at once")

    def test_a_policy_from_home_changes_the_grants(self):
        self.server.on_message(
            wire.topic_command("ada"),
            wire.encode(wire.message("policy/set", "p-1", chunk_s=600)),
        )
        self.client.tick()
        self.assertEqual(self.client.remaining(), 600.0)


if __name__ == "__main__":
    unittest.main()
