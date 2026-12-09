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


_ops = iter(range(1, 10 ** 6))


def lease(action="granted", remaining=900.0, granted=900.0, available=3600.0,
          lease="ada@laptop/1", op=None, chunk=None):
    if op is None:
        # Real replies carry the operation id of the request they answer, so
        # no two replies share one.  A counter here keeps that property.
        op = f"op-{next(_ops)}"
    return wire.message(
        "lease", op, action=action, lease=lease, granted_s=granted,
        remaining_s=remaining, available_s=available,
        chunk_s=granted if chunk is None else chunk,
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
        # makes a lost reply harmless -- and the unanswered hello now locks
        # after its grace, which is the fail-closed answer to the same
        # situation.
        self.clock.advance(31)
        self.client.tick()
        self.assertEqual(self.client.locked, True)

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

    def test_duplicate_lock_and_late_grant_are_terminal(self):
        self.client.tick()
        refusal = lease(action="lock", remaining=0.0, granted=0.0, available=0.0, lease=None)
        for _ in range(10):
            self.deliver(refusal)
        self.deliver(lease())
        self.client.tick()
        self.assertEqual(self.locked, ["no time left"])
        self.assertTrue(self.client.locked)
        self.assertIsNone(self.client.deadline)

    def test_recover_refused_renewal_restores_deadline_and_usage(self):
        self.client.tick()
        self.deliver(lease(action="lock", remaining=99, granted=300, available=0))
        self.assertFalse(self.client.locked)
        self.assertTrue(self.client.no_more_time)
        self.assertAlmostEqual(self.client.remaining(), 99)
        self.assertEqual(self.client.used_seconds(), 201)
        self.clock.advance(60)
        self.client.tick()
        self.assertEqual(self.link.count("hello"), 1)
        self.clock.advance(39)
        self.client.tick()
        self.assertTrue(self.client.locked)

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

    def test_goodbye_after_renewals_reports_the_whole_lease_not_one_block(self):
        # The regression the second review caught: used_seconds was bounded
        # by one block, so a lease three blocks old settled as one block and
        # gave the other two back to the balance.
        self.client.tick()
        self.deliver(lease())                      # block 1: 900s
        self.clock.advance(880)
        self.client.tick()
        self.deliver(lease(action="renewed", remaining=900.0, granted=1800.0,
                           chunk=900.0))           # block 2
        self.clock.advance(880)
        self.client.tick()
        self.deliver(lease(action="renewed", remaining=900.0, granted=2700.0,
                           chunk=900.0))           # block 3
        self.clock.advance(500)
        self.assertEqual(self.client.used_seconds(), 2260)
        self.client.goodbye()
        self.assertEqual(self.link.last("bye")["used_s"], 2260)

    def test_a_duplicate_reply_does_not_extend_the_deadline(self):
        # QoS 1 delivers at least once.  A repeated "renewed" replayed onto
        # the fresh deadline would grant another block for free.
        self.client.tick()
        self.deliver(lease())
        first_deadline = self.client.deadline
        # A real renewal answers with the new window: more time left than
        # before, and that is what moves the deadline.
        self.deliver(lease(action="renewed", remaining=1800.0, granted=1800.0,
                           op="renew-1"))
        self.assertEqual(self.client.deadline, first_deadline + 900.0)
        # The same reply, delivered a second time under the same id.
        self.deliver(lease(action="renewed", remaining=1800.0, granted=1800.0,
                           op="renew-1"))
        self.assertEqual(self.client.deadline, first_deadline + 900.0,
                         "the duplicate must not move the deadline again")

    def test_a_refused_renewal_lets_the_granted_block_run_out(self):
        # The server says lock while the block still has time on it.  The
        # granted time keeps running to its deadline; locking at once would
        # revoke time the child already owns.  And no further request goes
        # out: there is nothing left to ask for.
        self.client.tick()
        self.deliver(lease())
        self.clock.advance(700)
        self.client.tick()
        before = self.link.count("beat")
        self.deliver(lease(action="lock", remaining=200.0, granted=900.0,
                           available=0.0, lease="ada@laptop/1"))
        self.assertFalse(self.client.locked, "granted time was revoked")
        self.clock.advance(30)
        self.client.tick()
        self.assertEqual(self.link.count("beat"), before, "no renewal is asked for")
        self.clock.advance(170)
        self.client.tick()
        self.assertTrue(self.client.locked, "the deadline still ends the session")
        self.assertEqual(self.locked, ["grant expired"])


if __name__ == "__main__":
    unittest.main()

    def test_an_unanswered_hello_locks_after_thirty_seconds(self):
        # Before the first grant the child holds no deadline and nothing is
        # authorised.  Waiting forever on a hello would mean free use for
        # anyone who can keep the broker away; the grace bounds that.
        self.client.tick()
        self.assertEqual(self.locked, [])
        self.clock.advance(29)
        self.client.tick()
        self.assertEqual(self.locked, [])
        self.clock.advance(2)
        self.client.tick()
        self.assertEqual(self.locked, ["no answer to the first hello in 30s"])
        # The retries meanwhile kept going out, and stop once locked.
        self.assertGreaterEqual(self.link.count("hello"), 2)

    def test_no_lock_before_the_last_granted_second(self):
        # The lock must land at the deadline the grant promised, not before
        # it: a renewal refused at 300s left does not end the session at 300s
        # left, it ends it when the granted second is actually spent.
        self.client.tick()
        self.deliver(lease())                    # 900s granted
        self.clock.advance(600)
        self.client.tick()                       # renew threshold crossed
        self.deliver(lease(action="renewed", remaining=0.0, granted=0.0,
                           available=0.0))
        # refused: nothing further, but the remaining 300s stay granted
        self.assertEqual(self.client.locked, False)
        self.clock.advance(299)
        self.client.tick()
        self.assertEqual(self.client.locked, False)
        self.clock.advance(2)
        self.client.tick()
        self.assertEqual(self.locked, ["grant expired"])


class QuietLogTest(unittest.TestCase):
    """A broken link must not become a journal entry per second."""

    def setUp(self):
        self.clock = FakeClock()
        self.link = FakeLink(fail=True)
        self.client = Client("ada", "laptop", "s1", self.link, self.clock)
        # These tests are about how a failing link is *reported*, over many
        # minutes.  That regime exists only once a lease is held: before the
        # first grant the client locks after its grace, by design, which
        # would end the reporting window early.  A granted block (which the
        # client cannot receive while the link is down -- so deliver it
        # behind the fake's back) puts the clock on our side of that line.
        self.client.on_lease(lease())
        # ... and past the renew threshold, so ticks actually send.
        self.clock.boot_time += 600.0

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
        self.assertIn("could not send beat", logs.output[0])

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



class TheBlockLengthTest(unittest.TestCase):
    """The renew threshold is the *block*, never the whole reservation.

    ``reserved_seconds`` covers the lease's whole window and grows with every
    renewal, so after a few renewals it is many times the block length.  The
    client used it as its own block length, which pushed the renew threshold
    (a third of the block) above the time remaining -- so it asked, the server
    answered "continued" without extending, and it asked again on the next
    tick.  One such client wrote a line per second into the journal.
    """

    def setUp(self):
        self.link = FakeLink()
        self.clock = FakeClock()
        self.client = Client("ada", "laptop", "s1", self.link, self.clock)

    def deliver(self, message):
        self.client.on_message(wire.topic_down("ada", "laptop"), wire.encode(message))

    def test_a_long_reservation_does_not_move_the_renew_threshold(self):
        # A lease renewed into a 3.5-hour window, 417s of it left: 900s blocks.
        self.deliver(lease(action="continued", remaining=417.0, granted=12600.0,
                           chunk=900.0))
        self.client.tick()
        self.assertEqual(self.link.count("beat"), 0, "a third of the block is 300s, not 4200s")

    def test_the_threshold_comes_from_chunk_s(self):
        self.client.on_message(
            wire.topic_down("ada", "laptop"), wire.encode(wire.message(
                wire.LEASE, "op", action="renewed", lease="ada@laptop/1",
                granted_s=12600.0, remaining_s=300.0, available_s=0.0,
                chunk_s=900.0,
            ))
        )
        self.client.tick()
        self.assertEqual(self.link.count("beat"), 1, "300s left of a 900s block is time to renew")

    def test_continued_answers_stop_repeating(self, ):
        """A renewed client asks once per block, not once per second.

        Reproduces the journal exactly: repeated "continued" replies, each one
        a second apart, with the remaining time falling by one second each time.
        """
        self.clock.boot_time = 1000.0
        self.deliver(lease(action="granted", remaining=900.0, granted=900.0))
        self.client._pending_id = None
        asks = 0
        for _ in range(650):
            before = self.link.count("beat")
            self.client.tick()
            asks += self.link.count("beat") - before
            if self.link.count("beat") > before:
                # The server hears it and says nothing has changed, every time.
                remaining = max(0.0, self.client.deadline - self.clock.boot_time)
                self.deliver(lease(action="continued", remaining=remaining,
                                   granted=12600.0, chunk=900.0))
                self.client._pending_id = None
            self.clock.boot_time += 1
        # It asks at 300s, and after a reply that extends nothing it waits half
        # a minute before asking again -- a handful of asks in seven minutes,
        # not one per second.
        self.assertGreaterEqual(asks, 1, "it never asked at all")
        self.assertLessEqual(asks, 5, f"{asks} asks in 650 seconds")
