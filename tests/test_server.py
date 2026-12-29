"""The server's translation between a message and a method call."""

import json
import unittest

from screentime import wire
from screentime.server import Server
from screentime.store import Store

from test_protocol import FakeClock


class FakeBroker:
    """A broker that is a dictionary plus a list of subscriptions."""

    def __init__(self):
        self.retained = {}
        self.published = []
        self.subscriptions = []

    def publish(self, topic, payload, retain=False):
        self.published.append((topic, payload, retain))
        if retain:
            self.retained[topic] = payload

    def subscribe(self, topic, handler):
        self.subscriptions.append((topic, handler))

    def of(self, topic):
        return [json.loads(p) for t, p, _ in self.published if t == topic]

    def last(self, topic):
        messages = self.of(topic)
        return messages[-1] if messages else None


def make_server(chunk_minutes=None):
    store = Store()
    store.migrate()
    store.add_child("c", "ada", "Ada")
    store.add_device("d", "laptop", "Laptop")
    store.authorise("a", "laptop", "ada", trusted_meter=True)
    store.credit("cr", "ada", 4 * 3600, "start", "2026-12-07T08:00:00Z")
    if chunk_minutes:
        store.set_policy("p", "ada", chunk_minutes * 60)
    broker = FakeBroker()
    clock = FakeClock()
    return Server(store, clock, broker), store, broker, clock


def up(child="ada", device="laptop", message=None, **fields):
    topic = wire.topic_up(child, device)
    body = dict(fields, **message) if message else fields
    return topic, wire.encode(wire.message(body.pop("type", "hello"), body.pop("id"), **body))


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.server, self.store, self.broker, self.clock = make_server()
        self.server.start()

    def tearDown(self):
        self.store.close()

    def request(self, kind="hello", op="op-1", **fields):
        topic, payload = up(message={"type": kind, "id": op, "session": "s1", **fields})
        self.server.on_message(topic, payload)
        return self.broker.last(wire.topic_down("ada", "laptop"))

    def test_untrusted_manual_binding_cannot_select_refunds(self):
        self.store.add_device("manual", "pc", "PC")
        self.store.authorise("allow", "pc", "ada")
        self.server.on_message(*up(device="pc", id="pc/hello/1", durable_usage=True))
        answer = self.broker.last(wire.topic_down("ada", "pc"))
        self.assertFalse(answer["metered"])
        self.assertFalse(self.store.is_metered(answer["lease"]))

    def test_bad_json_does_not_interrupt_next_request(self):
        for raw in (b" " * 16385, "[" * 2000 + "]" * 2000,
                    "9" * 5000, "[" * 20 + "]" * 20):
            self.server.on_message(wire.topic_up("ada", "laptop"), raw)
        self.assertEqual(self.request()["action"], "granted")

    def test_access_check_is_read_only_and_respects_parent_policy(self):
        before = self.store.balance("ada")
        answer = self.request(kind=wire.ACCESS_CHECK, op="check1")
        self.assertEqual(answer["type"], wire.ACCESS_STATUS)
        self.assertTrue(answer["possible"])
        self.assertEqual(self.store.balance("ada"), before)
        self.assertEqual(self.store.open_leases("ada"), [])
        self.store.set_blocked("block", "ada", True)
        answer = self.request(kind=wire.ACCESS_CHECK, op="check2")
        self.assertFalse(answer["possible"])
        self.assertEqual(answer["reason"], wire.PAUSED)
        self.assertEqual(self.store.open_leases("ada"), [])
        self.store.set_blocked("unblock", "ada", False)
        self.store.credit("remove", "ada", -before.available, "test", "2026-12-10T12:00:00Z")
        answer = self.request(kind=wire.ACCESS_CHECK, op="check3")
        self.assertEqual(answer["reason"], wire.NO_CREDIT)
        denied = self.request(op="hello-after-zero")
        self.assertEqual(denied["reason"], wire.NO_CREDIT)

    def test_access_check_can_hint_recovery_of_open_lease_without_renewing(self):
        first = self.request(op="laptop/hello/first", durable_usage=True)
        self.clock.advance(700)
        before = self.store.balance("ada")
        answer = self.request(kind=wire.ACCESS_CHECK, op="check-recovery")
        self.assertTrue(answer["possible"])
        self.assertEqual(self.store.balance("ada"), before)
        self.assertEqual(self.store.lease(first["lease"]).reserved_seconds, 900)
        self.store.set_blocked("block-after-grant", "ada", True)
        answer = self.request(kind=wire.ACCESS_CHECK, op="check-blocked")
        self.assertFalse(answer["possible"])
        self.assertEqual(answer["reason"], wire.PAUSED)

    def test_abandon_cannot_retire_a_grant_from_another_child(self):
        operation = "laptop/hello/first"
        first = self.request(op=operation, durable_usage=True)
        self.store.add_child("other-child", "bob", "Bob")
        self.store.authorise("other-pair", "laptop", "bob")
        self.server.on_message(*up(child="bob", message={"type": wire.HELLO_ABANDON,
            "id": operation + "/abandon", "hello": operation}))
        self.assertEqual(self.store.lease(first["lease"]).state, "open")
        self.assertFalse(self.store.request_spent(operation))

    def test_a_reused_operation_id_does_not_escape_the_message_handler(self):
        # A restarted client used to re-send <device>/hello/1 with a new
        # session against a stored id.  The store rightly refused it -- and the
        # exception left the message loop, which killed the broker connection:
        # the process stayed "active", the socket stayed open, and no hello was
        # ever answered again.  A refused request is a line in the journal.
        self.request(op="ada/laptop/hello/1", session="s1")
        with self.assertLogs("screentime.server", level="WARNING") as logs:
            self.request(op="ada/laptop/hello/1", session="s2")
        self.assertIn("already used", " ".join(logs.output))
        # And the server still answers the next request.
        answer = self.request(op="ada/laptop/hello/2", session="s2")
        self.assertEqual(answer["type"], "lease")

    def test_start_subscribes_to_requests_and_commands(self):
        topics = [t for t, _ in self.broker.subscriptions]
        self.assertIn(f"{wire.TOPIC_ROOT}/v1/+/+/up", topics)
        self.assertIn(f"{wire.TOPIC_ROOT}/v1/+/cmd", topics)

    def test_a_hello_gets_a_lease(self):
        reply = self.request()
        self.assertEqual(reply["type"], "lease")
        self.assertEqual(reply["action"], "granted")
        self.assertEqual(reply["remaining_s"], 900.0)
        self.assertEqual(reply["id"], "op-1")

    def test_the_reply_never_carries_an_absolute_time(self):
        reply = self.request()
        self.assertNotIn("deadline", reply)
        self.assertNotIn("expires", reply)
        self.assertIn("remaining_s", reply)

    def test_a_repeated_request_is_answered_from_the_first_result(self):
        first = self.request()
        second = self.request()
        self.assertEqual(first["lease"], second["lease"])
        self.assertEqual(self.store.balance("ada").reserved, 900)

    def test_a_second_beat_renews_and_costs_shorter_because_time_is_short(self):
        self.request()
        self.clock.advance(700)
        reply = self.request(op="op-2", type="beat")
        self.assertIn(reply["action"], ("renewed", "continued"))
        self.assertEqual(reply["lease"], "ada@laptop/2026-12-06T20:00:00Z")

    def test_parent_sets_the_length_and_the_next_grant_uses_it(self):
        self.server.on_message(
            wire.topic_command("ada"),
            wire.encode(wire.message("policy/set", "p-1", chunk_s=120 * 60)),
        )
        reply = self.request()
        self.assertEqual(reply["remaining_s"], 7200.0)
        self.assertTrue(self.broker.last(wire.topic_ack("ada"))["ok"])

    def test_a_policy_that_is_not_a_whole_block_is_refused_with_a_reason(self):
        self.server.on_message(
            wire.topic_command("ada"),
            wire.encode(wire.message("policy/set", "p-1", chunk_s=420)),
        )
        ack = self.broker.last(wire.topic_ack("ada"))
        self.assertFalse(ack["ok"])
        self.assertTrue(ack["error"])

    def test_revoke_tells_the_running_client_before_settling(self):
        reply = self.request()
        self.server.on_message(
            wire.topic_command("ada"),
            wire.encode(wire.message("revoke", "r-1", reason="dinner")),
        )
        down = self.broker.of(wire.topic_down("ada", "laptop"))
        self.assertEqual(down[-1]["action"], "lock")
        self.assertIsNone(down[-1]["lease"])

    def test_a_revoked_child_stays_refused_until_unblocked(self):
        self.request()
        self.server.on_message(
            wire.topic_command("ada"),
            wire.encode(wire.message("revoke", "r-1")),
        )
        self.assertEqual(self.request(op="op-3")["action"], "lock")
        self.server.on_message(
            wire.topic_command("ada"),
            wire.encode(wire.message("unblock", "u-1")),
        )
        self.assertEqual(self.request(op="op-4")["action"], "granted")

    def test_revoke_ends_the_session_and_charges_the_block(self):
        self.request()
        self.server.on_message(
            wire.topic_command("ada"),
            wire.encode(wire.message("revoke", "r-1", reason="dinner")),
        )
        self.assertTrue(self.broker.last(wire.topic_ack("ada"))["ok"])
        self.assertEqual(self.store.balance("ada").reserved, 0)
        self.assertEqual(self.store.balance("ada").available, 4 * 3600 - 900)

    def test_state_is_published_retained_after_a_grant(self):
        self.request()
        state = self.broker.last(wire.topic_state("ada"))
        self.assertEqual(state["type"], "state")
        self.assertEqual(state["available_s"], 4 * 3600 - 900)
        self.assertEqual(state["lease"]["device"], "laptop")
        self.assertGreater(state["lease"]["remaining_s"], 0)
        self.assertTrue(any(t == wire.topic_state("ada") and r for t, _, r in self.broker.published))

    def test_a_bye_reports_usage_and_frees_the_rest(self):
        reply = self.request()
        self.clock.advance(120)
        self.request(type="bye", op="bye-1", lease=reply["lease"], used_s=120)
        balance = self.store.balance("ada")
        self.assertEqual(balance.reserved, 0)
        self.assertEqual(balance.available, 4 * 3600 - 120)

    def test_a_bye_for_someone_elses_lease_is_refused(self):
        reply = self.request()
        topic, payload = up(
            device="laptop",
            message={"type": "bye", "id": "bye-1", "lease": reply["lease"], "used_s": 0},
        )
        self.server.on_message(wire.topic_up("marie", "laptop"), payload)
        self.assertFalse(self.broker.last(wire.topic_ack("marie"))["ok"])

    def test_a_broken_message_is_ignored_without_raising(self):
        self.server.on_message(wire.topic_up("ada", "laptop"), b"{not json")
        self.server.on_message(wire.topic_up("ada", "laptop"), b'{"v":1,"type":"lease","id":"x"}')
        self.assertEqual(self.broker.of(wire.topic_down("ada", "laptop")), [])

    def test_a_client_may_not_send_a_policy_command(self):
        # Commands come in on the command topic; a client's own topic refuses
        # them at decode time, because a child must not set its own length.
        payload = wire.encode(wire.message("policy/set", "x", chunk_s=86400))
        self.server.on_message(wire.topic_up("ada", "laptop"), payload)
        self.assertEqual(self.store.policy("ada", 900), 900)


class UnknownChildTest(unittest.TestCase):
    def test_a_child_the_server_does_not_know_is_locked_out(self):
        store = Store()
        store.migrate()
        broker = FakeBroker()
        server = Server(store, FakeClock(), broker)
        topic, payload = up(message={"type": "hello", "id": "op-1", "session": "s1"})
        server.on_message(topic, payload)
        self.assertEqual(broker.last(wire.topic_down("ada", "laptop"))["action"], "lock")
        store.close()


if __name__ == "__main__":
    unittest.main()

class DeviceReportTest(unittest.TestCase):
    def test_running_version_sent_on_existing_packet(self):
        from unittest.mock import Mock
        from screentime import __version__
        from screentime.mqtt import MqttLink
        link = MqttLink(Mock())
        link._ready = True
        link._client = Mock()
        link._client.publish.return_value.rc = 0
        link.send(*up(id="check", type=wire.ACCESS_CHECK))
        link._client.publish.assert_called_once()
        topic, payload = link._client.publish.call_args.args
        self.assertEqual(json.loads(payload)["client_version"], __version__)
        server, store, _, _ = make_server()
        self.addCleanup(store.close)
        server.start()
        server.on_message(topic, payload)
        row = store._conn.execute("SELECT * FROM device_status").fetchone()
        self.assertEqual(dict(row), dict(device_id="laptop", contact_day="2026-12-06",
                                         client_version=__version__))

    def test_contact_is_replaced_and_forgotten(self):
        _, store, _, _ = make_server()
        self.addCleanup(store.close)
        db = store._conn
        def reports():
            return [tuple(row) for row in db.execute("SELECT * FROM device_status")]
        now = "2026-12-06T23:10:00Z"
        store.record_contact("unknown", "laptop", "0.8.0", now)
        self.assertEqual(reports(), [])
        for version in ("0.8.0", None, "invalid"):
            store.record_contact("ada", "laptop", version, now)
            self.assertEqual(reports(), [("laptop", "2026-12-07",
                                         version if version == "0.8.0" else None)])
        store.purge_usage("2027-01-05T12:00:00Z")
        self.assertTrue(reports())
        store.purge_usage("2027-01-06T12:00:00Z")
        self.assertEqual(reports(), [])
        store.record_contact("ada", "laptop", None, now)
        db.execute("DELETE FROM device_children")
        self.assertEqual(reports(), [])
