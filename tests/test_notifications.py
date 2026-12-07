"""The countdown a child sees: status reports on a rhythm, warnings once.

Nothing here touches the deadline.  A missing or broken notifier must never
stop the meter, which is why the hook in these tests records into a list and
never raises.
"""

# Copyright (C) 2026 Dr. Peter Poeml
#
# SPDX-License-Identifier: GPL-3.0-or-later
#

import time

import pytest

from screentime import wire
from screentime.client import Client


class FakeClock:
    def __init__(self) -> None:
        self.t = 1000.0

    def boottime(self) -> float:
        return self.t

    def realtime(self) -> str:
        return "2026-12-07T21:00:00Z"


class FakeLink:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    def send(self, topic: str, payload: str) -> None:
        self.sent.append((topic, payload))


def make_client(notices, warn_seconds=(15 * 60, 5 * 60, 1 * 60), status_seconds=900.0):
    clock = FakeClock()
    client = Client(
        "ada", "laptop", "s1", FakeLink(), clock,
        notify=lambda title, body: notices.append((title, body)),
        warn_seconds=list(warn_seconds),
        status_seconds=status_seconds,
    )
    return client, clock


def grant(client, clock, seconds, action=wire.GRANTED, lease="l1"):
    client.on_message(
        wire.topic_down("ada", "laptop"), wire.encode(wire.message(
            wire.LEASE, "op/1", action=action,
            lease=lease, granted_s=float(seconds),
            remaining_s=float(seconds), chunk_s=float(seconds),
            available_s=3600.0,
        ))
    )
    client._pending_id = None


def test_no_notice_while_far_from_the_end():
    notices = []
    client, clock = make_client(notices)
    grant(client, clock, 7200)
    clock.t += 60
    client.tick()
    assert notices == []


def test_status_reports_then_warnings_in_order():
    notices = []
    client, clock = make_client(notices)
    grant(client, clock, 7200)
    # 31 min left: nothing yet.  At 30 min the first status report.
    # The jump from grant to this tick crosses several status marks; they
    # collapse into one honest report of the actual remaining time.
    clock.t = client.deadline - 1860
    client.tick()
    assert len(notices) == 1
    assert "31 minutes" in notices[0][1]
    # At 15 min the warning takes over; no second status message at 15.
    clock.t = client.deadline - 900 + 0.5
    client.tick()
    titles = [n for n in notices]
    assert len(titles) == 2
    assert "15 minutes" in titles[-1][1]
    # Then 5 and 1.
    clock.t = client.deadline - 300 + 0.5
    client.tick()
    clock.t = client.deadline - 60 + 0.5
    client.tick()
    assert len(notices) == 4
    assert "5 minutes" in notices[2][1]
    assert "Only 1 minute of screen time left." in notices[3][1]


def test_each_mark_fires_once():
    notices = []
    client, clock = make_client(notices)
    grant(client, clock, 3600)
    clock.t = client.deadline - 300 + 0.5
    client.tick()
    # One honest report even though 900, 300 and 60 were all crossed in the
    # jump; the marks count as said, so the 1-minute warning stays silent.
    assert len(notices) == 1
    assert "5 minutes" in notices[0][1]
    for _ in range(50):
        clock.t += 1
        client.tick()
    assert len(notices) == 1  # then silence


def test_renewal_keeps_already_said_marks():
    notices = []
    client, clock = make_client(notices)
    grant(client, clock, 1800)
    clock.t = client.deadline - 300 + 0.5
    client.tick()
    before = len(notices)
    # A renewal extends the deadline; the 5-minute mark was already named.
    grant(client, clock, 1800, action=wire.RENEWED)
    clock.t = client.deadline - 300 + 0.5
    client.tick()
    assert len(notices) == before


def test_fresh_grant_tells_the_story_again():
    notices = []
    client, clock = make_client(notices)
    grant(client, clock, 1800)
    clock.t = client.deadline - 300 + 0.5
    client.tick()
    assert notices
    # A brand-new lease id resets what has been said.
    grant(client, clock, 1800, lease="l2")
    clock.t = client.deadline - 300 + 0.5
    client.tick()
    assert len(notices) > 1


def test_no_notice_after_lock():
    notices = []
    client, clock = make_client(notices)
    grant(client, clock, 600)
    client.locked = True
    client.tick()
    assert notices == []


def test_small_lease_still_gets_its_warning():
    notices = []
    client, clock = make_client(notices)
    grant(client, clock, 600)  # 10 min: no 15-min mark, but 5-min comes
    clock.t = client.deadline - 300 + 0.5
    client.tick()
    assert len(notices) == 1
    assert "5 minutes" in notices[0][1]


def test_custom_thresholds_and_off_status():
    notices = []
    client, clock = make_client(notices, warn_seconds=(120.0,), status_seconds=0)
    grant(client, clock, 600)
    clock.t = client.deadline - 120 + 0.5
    client.tick()
    assert len(notices) == 1


def test_says_so_when_the_request_goes_unanswered(caplog):
    """A connected client publishing into a broker nobody listens on is silent.

    Treating "no answer" as normal would leave the child's machine looking
    connected while nothing is ever granted; after three retries the client
    names the likely culprit -- once, not on every retry.
    """
    notices = []
    client, clock = make_client(notices)
    with caplog.at_level("WARNING", logger="screentime.client"):
        for _ in range(4):
            client.tick()
            clock.t += 30
        warned = [r.getMessage() for r in caplog.records]
        assert len(warned) == 1
        assert "no answer to hello" in warned[0]
        assert "screentime-server" in warned[0]
        # Still retrying, but no longer complaining.
        for _ in range(4):
            client.tick()
            clock.t += 30
    assert len([r for r in caplog.records]) == 1
