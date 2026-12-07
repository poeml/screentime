"""The client's state machine: deadline, renewal, lock."""

import json
import unittest

from screentime import wire
from screentime.client import Client

from test_protocol import FakeClock


class FakeLink:
    def __init__(self, fail=False):
        self.sent = []
        self.fail = fail

    def send(self, topic, payload):
        if self.fail:
            raise OSError("network is down")
        self.sent.append((topic, json.loads(payload)))

    def last(self, kind=None):
        for _, message in reversed(self.sent):
            if kind is None or message["type"] == kind:
                return message
        return None

    def count(self, kind):
        return sum(1 for _, m in self.sent if m["type"] == kind)


def lease(action="granted", remaining=900.0, granted=900.0, available=3600.0,
          lease="ada@laptop/1", op="op"):
    return wire.message(
        "lease", op, action=action, lease=lease, granted_s=granted,
        remaining_s=remaining, available_s=available, chunk_s=granted,
    )


class ClientTest(unittest.TestCase):
    def setUp(self):
        self.link = FakeLink()
        self.clock = FakeClock()
        self.locked = []
        self.client = Client(
            "ada", "laptop", "s1", self.link, self.clock,
            lock=self.locked.append,
        )

    def deliver(self, message, device="laptop"):
        self.client.on_message(
            wire.topic_down("ada", device), wire.encode(message)
        )

    def test_a_restarted_client_does_not_reuse_yesterdays_operation_id(self):
        # The counter restarts with the process.  Without a per-run tag, the
        # first request after every restart carried an id the server had
        # already stored under different arguments -- and answered none of
        # them.  Two runs must never produce the same id.
        self.client.tick()
        first = self.link.last("hello")["id"]
        second_client = Client("ada", "laptop", "s1", self.link, self.clock)
        second_client.tick()
        second = self.link.last("hello")["id"]
        self.assertNotEqual(first, second)
        # ... while retries inside one run still repeat the id, which is what
        # makes a lost reply harmless.
        before = self.link.count("hello")
        self.clock.advance(31)
        self.client.tick()
        self.assertEqual(self.link.count("hello"), before + 1)
        self.assertEqual(self.link.last("hello")["id"], first)

    def test_the_first_tick_asks_for_time(self):
        self.client.tick()
        hello = self.link.last("hello")
        self.assertEqual(hello["session"], "s1")
        self.assertNotIn("minutes", hello)
        self.assertNotIn("chunk_s", hello)
        self.assertIsNone(hello["lease"])

    def test_a_grant_becomes_a_local_deadline(self):
        self.client.tick()
        self.deliver(lease())
        self.assertTrue(self.client.running)
        self.assertAlmostEqual(self.client.remaining(), 900.0)
        self.assertEqual(self.client.available, 3600.0)

    def test_a_long_grant_keeps_running_while_the_network_is_gone(self):
        self.client.tick()
        self.deliver(lease(remaining=7200.0, granted=7200.0))
        self.clock.advance(3600)      # an hour of tunnel
        self.client.link.fail = True
        self.client.tick()
        self.assertTrue(self.client.running)
        self.assertAlmostEqual(self.client.remaining(), 3600.0)
        self.assertEqual(self.locked, [])

    def test_nothing_is_asked_while_most_of_the_lease_is_left(self):
        self.client.tick()
        self.deliver(lease())
        self.client.tick()
        self.assertEqual(self.link.count("beat"), 0)

    def test_a_beat_goes_out_when_a_third_is_left(self):
        self.client.tick()
        self.deliver(lease())
        self.clock.advance(700)      # inside the last third of 900
        self.client.tick()
        beat = self.link.last("beat")
        self.assertIsNotNone(beat)
        self.assertEqual(beat["lease"], "ada@laptop/1")

    def test_an_unanswered_beat_is_repeated_with_the_same_id(self):
        self.client.tick()
        self.deliver(lease())
        self.clock.advance(700)
        self.client.tick()
        self.client.tick()
        self.assertEqual(self.link.count("beat"), 1)   # still waiting
        self.clock.advance(30)
        self.client.tick()
        first = [m for _, m in self.link.sent if m["type"] == "beat"]
        self.assertEqual(len(first), 2)
        self.assertEqual(first[0]["id"], first[1]["id"])

    def test_a_lock_from_the_server_ends_the_session_now(self):
        self.client.tick()
        self.deliver(lease())
        self.deliver(lease(action="lock", remaining=0.0, granted=0.0, available=0.0, lease=None))
        self.assertTrue(self.client.locked)
        self.assertEqual(self.locked, ["no time left"])

    def test_a_lapsed_lease_locks_without_asking(self):
        self.client.tick()
        self.deliver(lease(remaining=60.0, granted=60.0))
        self.clock.advance(61)
        self.client.tick()
        self.assertTrue(self.client.locked)
        self.assertEqual(self.locked, ["grant expired"])

    def test_a_failing_transport_is_not_an_event(self):
        self.link.fail = True
        self.client.tick()           # nothing sent, nothing raised
        self.assertFalse(self.client.locked)
        self.link.fail = False
        self.client.tick()           # tries again and succeeds
        self.assertIsNotNone(self.link.last("hello"))

    def test_a_message_for_another_device_is_ignored(self):
        self.deliver(lease(), device="desktop")
        self.assertIsNone(self.client.lease_id)

    def test_goodbye_reports_the_time_actually_used(self):
        self.client.tick()
        self.deliver(lease())
        self.clock.advance(300)
        self.client.goodbye()
        bye = self.link.last("bye")
        self.assertEqual(bye["used_s"], 300)
        self.assertEqual(bye["lease"], "ada@laptop/1")

    def test_goodbye_does_nothing_before_a_grant(self):
        self.client.goodbye()
        self.assertEqual(self.link.count("bye"), 0)

    def test_a_renewal_does_not_reset_the_usage_counter(self):
        self.client.tick()
        self.deliver(lease())
        self.clock.advance(700)
        self.client.tick()
        self.deliver(lease(action="renewed", remaining=900.0, granted=900.0))
        self.assertEqual(self.client.used_seconds(), 700)


if __name__ == "__main__":
    unittest.main()

class QuietLogTest(unittest.TestCase):
    """A broken link must not become a journal entry per second."""

    def setUp(self):
        self.clock = FakeClock()
        self.link = FakeLink(fail=True)
        self.client = Client("ada", "laptop", "s1", self.link, self.clock)

    def run_ticks(self, seconds):
        for _ in range(seconds):
            self.client.tick()
            self.clock.boot_time += 1.0

    def test_an_outage_reports_once_then_once_a_minute(self):
        with self.assertLogs("screentime.client", level="INFO") as logs:
            self.run_ticks(150)
        # 150 failed sends; two or three lines.  The recorded gap is what
        # matters, not the exact count.
        self.assertLessEqual(len(logs.output), 4, logs.output)
        self.assertIn("could not send", logs.output[0])
        self.assertTrue(any("attempts" in line for line in logs.output), logs.output)

    def test_the_attempt_count_keeps_climbing(self):
        """Two warnings an hour apart must not both say "60"."""
        with self.assertLogs("screentime.client", level="INFO") as logs:
            self.run_ticks(200)
        counts = [
            int(line.split("after ")[1].split(" attempts")[0])
            for line in logs.output if "attempts" in line
        ]
        self.assertGreaterEqual(len(counts), 2, logs.output)
        self.assertEqual(counts, sorted(counts))
        self.assertLess(counts[0], counts[-1])

    def test_the_first_failure_is_reported_immediately(self):
        with self.assertLogs("screentime.client", level="INFO") as logs:
            self.client.tick()
        self.assertEqual(len(logs.output), 1)
        self.assertIn("could not send hello", logs.output[0])

    def test_a_working_send_gives_the_next_outage_its_own_first_line(self):
        self.link.fail = False
        self.client.tick()
        self.link.fail = True
        # Past the retry window, so the next tick actually sends again.
        self.clock.boot_time += 60.0
        with self.assertLogs("screentime.client", level="INFO") as logs:
            self.run_ticks(2)
        self.assertEqual(len(logs.output), 1, logs.output)
        self.assertIn("could not send", logs.output[0])
        self.assertNotIn("attempts", logs.output[0])

