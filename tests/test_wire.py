"""The contract: topics, versions, and what a duration may be."""

import json
import unittest

from screentime import wire


class TopicTest(unittest.TestCase):
    def test_the_four_shapes(self):
        self.assertEqual(
            wire.topic_up("ada", "laptop"), "screentime/v1/ada/laptop/up"
        )
        self.assertEqual(
            wire.parse_topic("screentime/v1/ada/laptop/down"),
            {"child": "ada", "device": "laptop", "kind": "down"},
        )
        self.assertEqual(
            wire.parse_topic("screentime/v1/ada/cmd"),
            {"child": "ada", "kind": "cmd"},
        )
        self.assertEqual(wire.topic_state("ada"), "screentime/v1/ada/state")

    def test_another_protocol_version_is_refused_not_guessed(self):
        with self.assertRaises(wire.WireError):
            wire.parse_topic("screentime/v2/ada/laptop/up")

    def test_foreign_topics_are_refused(self):
        for topic in ("homeassistant/x", "screentime/v1", "screentime/ada/up"):
            with self.assertRaises(wire.WireError):
                wire.parse_topic(topic)


class MessageTest(unittest.TestCase):
    def test_round_trip(self):
        message = wire.message("beat", "op-1", session="s1")
        self.assertEqual(wire.decode(wire.encode(message)), message)

    def test_the_version_is_required_and_must_agree(self):
        with self.assertRaises(wire.WireError):
            wire.decode(json.dumps({"type": "beat", "id": "x"}))
        with self.assertRaises(wire.WireError):
            wire.decode(json.dumps({"v": 2, "type": "beat", "id": "x"}))

    def test_an_id_is_required(self):
        with self.assertRaises(wire.WireError):
            wire.decode(json.dumps({"v": 1, "type": "beat"}))

    def test_unknown_types_are_refused(self):
        with self.assertRaises(wire.WireError):
            wire.decode(json.dumps({"v": 1, "type": "grant", "id": "x"}))

    def test_a_client_may_not_be_answered_with_a_client_message(self):
        with self.assertRaises(wire.WireError):
            wire.decode(wire.encode(wire.message("beat", "x")), allowed=wire.SERVER_TYPES)

    def test_garbage_is_a_wire_error_not_a_crash(self):
        for raw in (b"", b"null", b"[]", b"{", b"\xff\xfe"):
            with self.assertRaises(wire.WireError):
                wire.decode(raw)


class DurationTest(unittest.TestCase):
    def test_durations_must_be_finite_and_non_negative(self):
        with self.assertRaises(wire.WireError):
            wire.seconds(-1, "remaining_s")
        with self.assertRaises(wire.WireError):
            wire.seconds(float("nan"), "remaining_s")
        with self.assertRaises(wire.WireError):
            wire.seconds("60", "remaining_s")

    def test_a_ledger_amount_is_whole_seconds(self):
        self.assertEqual(wire.whole_seconds(60, "used_s"), 60)
        with self.assertRaises(wire.WireError):
            wire.whole_seconds(60.5, "used_s")


class LimitsTest(unittest.TestCase):
    def test_byte_and_depth_boundaries(self):
        raw = wire.encode(wire.message(wire.HELLO, "test"))
        self.assertEqual(wire.decode(raw.ljust(wire.MAX_BYTES))["id"], "test")
        nested = wire.message(wire.HELLO, "test")
        value = 0
        for _ in range(17):
            value = [value]
        nested["extra"] = value
        for bad in (raw.ljust(wire.MAX_BYTES+1), json.dumps(nested),
                    json.dumps(dict(nested, extra=chr(0xd800))),
                    json.dumps(dict(nested, extra="ä" * 8300), ensure_ascii=False)):
            with self.assertRaises(wire.WireError):
                wire.decode(bad)
        with self.assertRaises(wire.WireError):
            wire.seconds(10**400, "duration")

    def test_device_names_match_manual_enrollment(self):
        for bad in ("", "a+", "#", "a b", "a"*129):
            with self.assertRaises(wire.WireError):
                wire.parse_topic(wire.topic_up("ada", bad))


if __name__ == "__main__":
    unittest.main()
