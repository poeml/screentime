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

_ops = iter(range(1, 10 ** 6))
from screentime.client import Client

from test_client import lease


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


def make_client(notices, warn_seconds=(15 * 60, 5 * 60, 1 * 60), status_seconds=900.0,
                status_from_seconds=7200.0):
    clock = FakeClock()
    client = Client(
        "ada", "laptop", "s1", FakeLink(), clock,
        notify=lambda title, body: notices.append((title, body)),
        warn_seconds=list(warn_seconds),
        status_seconds=status_seconds,
        status_from_seconds=status_from_seconds,
    )
    # A granted lease (delivered behind the fake's back) puts the client into
    # the regime these tests are about: unanswered requests over minutes.
    # Before the first grant the client locks after its grace, by design.
    client.on_lease(lease())
    clock.t += 600.0
    return client, clock


def grant(client, clock, seconds, action=wire.GRANTED, lease="l1"):
    client.on_message(
        wire.topic_down("ada", "laptop"), wire.encode(wire.message(
            wire.LEASE, f"op/{next(_ops)}", action=action,
            lease=lease, granted_s=float(seconds),
            remaining_s=float(seconds), chunk_s=float(seconds),
            available_s=3600.0,
        ))
    )
    client._pending_id = None


def grant(client, clock, seconds, action=wire.GRANTED, lease="l1", available=0.0):
    """Hand the client a lease.  The child's time is ``available + seconds``."""
    client.on_message(
        wire.topic_down("ada", "laptop"), wire.encode(wire.message(
            wire.LEASE, f"op/{next(_ops)}", action=action,
            lease=lease, granted_s=float(seconds),
            remaining_s=float(seconds), chunk_s=float(seconds),
            available_s=float(available),
        ))
    )
    client._pending_id = None


def at_total(client, clock, total):
    """Move the clock so the child has ``total`` seconds left, all told."""
    clock.t = client.deadline - (total - client.available)


def test_no_notice_while_far_from_the_end():
    notices = []
    client, clock = make_client(notices)
    grant(client, clock, 7200)
    clock.t += 60
    client.tick()
    assert notices == []


def test_the_countdown_is_the_balance_not_the_block():
    """Peter's numbers: 15-minute blocks, 4 hours of balance.

    Measured against the lease, "only 5 minutes left" and then "only 1 minute
    left" fired in every single block, 24 false alarms in three hours, and the
    15-minute warning could never be reached at all -- the lease never starts
    above fifteen minutes.  The countdown is the child's time.
    """
    notices = []
    client, clock = make_client(notices)
    grant(client, clock, 900, available=13500.0)  # 4 hours, 15-minute blocks
    for second in range(0, 4 * 3600 + 1200):
        if second and second % 900 == 0 and not client.locked and client.available:
            grant(client, clock, 900, action=wire.RENEWED,
                  available=max(0.0, client.available - 900.0))
        client.tick()
        clock.t += 1
    bodies = [body for _, body in notices]
    # Every warning exactly once, in the order a child should hear it ...
    assert bodies[-3:] == [
        "Only 15 minutes of screen time left.",
        "Only 5 minutes of screen time left.",
        "Only 1 minute of screen time left.",
    ], bodies
    assert len([b for b in bodies if "Only" in b]) == 3, bodies
    # ... and never twice in the hours before that, block after block.
    assert len(bodies) == 3 + 7, bodies  # 120, 105 ... 30 minutes
    assert client.locked


def test_status_reports_then_warnings_in_order():
    notices = []
    client, clock = make_client(notices)
    grant(client, clock, 3600)  # one hour in a single lease
    at_total(client, clock, 1800)
    client.tick()
    assert len(notices) == 1, notices
    assert "Screen time remaining: 30 minutes." == notices[0][1]
    at_total(client, clock, 890)
    client.tick()
    assert "Only 15 minutes of screen time left." == notices[-1][1]
    at_total(client, clock, 290)
    client.tick()
    assert "Only 5 minutes of screen time left." == notices[-1][1]
    at_total(client, clock, 50)
    client.tick()
    assert "Only 1 minute of screen time left." == notices[-1][1]
    assert len(notices) == 4, notices


def test_status_reports_wait_for_the_window():
    """Four hours of balance must not mean fifteen popups in a row."""
    notices = []
    client, clock = make_client(notices, status_from_seconds=7200.0)
    grant(client, clock, 14400)
    at_total(client, clock, 3 * 3600)
    client.tick()
    assert notices == []
    at_total(client, clock, 7190)
    client.tick()
    assert notices and "120 minutes" in notices[0][1]


def test_status_reports_from_the_start_when_the_window_is_off():
    notices = []
    client, clock = make_client(notices, status_from_seconds=0)
    grant(client, clock, 14400)
    at_total(client, clock, 3 * 3600)
    client.tick()
    assert notices and "minutes" in notices[0][1]


def test_each_mark_fires_once():
    notices = []
    client, clock = make_client(notices)
    grant(client, clock, 3600)
    at_total(client, clock, 290)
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
    grant(client, clock, 1800, available=1800)
    at_total(client, clock, 290)
    client.tick()
    before = len(notices)
    # A renewal trades balance for lease at a constant total; nothing new to say.
    grant(client, clock, 1800, action=wire.RENEWED, available=client.available - 1800)
    at_total(client, clock, 290)
    client.tick()
    assert len(notices) == before


def test_a_renewal_does_not_move_the_peak():
    """Otherwise a renewal would re-arm marks the child has already been told."""
    notices = []
    client, clock = make_client(notices)
    grant(client, clock, 1800, available=1800)
    at_total(client, clock, 290)
    client.tick()
    said = len(notices)
    grant(client, clock, 1800, action=wire.RENEWED, available=client.available - 1800)
    client.tick()
    assert len(notices) == said


def test_fresh_grant_tells_the_story_again():
    notices = []
    client, clock = make_client(notices)
    grant(client, clock, 1800)
    at_total(client, clock, 290)
    client.tick()
    assert notices
    # A brand-new lease id resets what has been said.
    grant(client, clock, 1800, lease="l2")
    at_total(client, clock, 290)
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
    at_total(client, clock, 290)
    client.tick()
    assert len(notices) == 1
    assert "5 minutes" in notices[0][1]


def test_custom_thresholds_and_off_status():
    notices = []
    client, clock = make_client(notices, warn_seconds=(120.0,), status_seconds=0)
    grant(client, clock, 600)
    at_total(client, clock, 110)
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
        assert "no answer to beat" in warned[0]
        assert "screentime-server" in warned[0]
        # Still retrying, but no longer complaining.
        for _ in range(4):
            client.tick()
            clock.t += 30
    assert len([r for r in caplog.records]) == 1


# -- delivery, as opposed to the decision to notify ------------------------


def test_a_notification_that_was_not_delivered_is_not_reported_as_one(monkeypatch, caplog):
    """notify-send exits non-zero when no notification daemon is on the bus.

    The client logged "notification for ..." and the exit status was dropped,
    so the journal said a warning had been shown while nothing appeared on the
    screen -- and there was no way to tell the two apart afterwards.
    """
    from screentime import notify

    class Result:
        returncode = 1
        stderr = "Cannot autolaunch D-Bus without X11 $DISPLAY"

    monkeypatch.setattr(notify.shutil, "which", lambda name: "/usr/bin/notify-send")
    monkeypatch.setattr(notify.pwd, "getpwnam", lambda user: type("P", (), {"pw_uid": 1000}))
    monkeypatch.setattr(notify.os.path, "exists", lambda path: True)
    monkeypatch.setattr(notify.subprocess, "run", lambda *a, **k: Result())

    send = notify.desktop_notifier("ada")
    with caplog.at_level("WARNING", logger="screentime.notify"):
        send("Screen time", "Only 5 minutes of screen time left.")
    failed = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert failed and "not delivered" in failed[0]
    assert "D-Bus" in failed[0]


def test_the_channel_is_looked_up_on_every_send(monkeypatch):
    """A session bus that appears after start-up must still be used.

    Deciding once, at client start, meant a client that began before the
    user's bus existed stayed log-only for the whole session.
    """
    from screentime import notify

    calls = []
    monkeypatch.setattr(notify.shutil, "which", lambda name: "/usr/bin/notify-send")
    monkeypatch.setattr(notify.pwd, "getpwnam", lambda user: type("P", (), {"pw_uid": 1000}))
    present = {"value": False}
    monkeypatch.setattr(notify.os.path, "exists", lambda path: present["value"])

    class Result:
        returncode = 0
        stderr = ""

    def run(*args, **kwargs):
        calls.append(args[0])
        return Result()

    monkeypatch.setattr(notify.subprocess, "run", run)
    send = notify.desktop_notifier("ada")
    send("Screen time", "one")
    assert calls == [], "no bus yet, nothing sent"
    present["value"] = True
    send("Screen time", "two")
    assert len(calls) == 1, "the bus appeared, so the next send went out"


def test_notify_test_reports_failure_and_succeeds_only_when_delivered(tmp_path):
    """``screentime-client --notify-test`` must not claim success it lacks."""
    import contextlib
    import io

    from screentime import daemon, notify

    config = tmp_path / "client.toml"
    config.write_text(
        '[client]\nchild="ada"\ndevice="laptop"\nuser="ada"\n'
        '[broker]\nhost="broker.example.org"\n'
    )
    saved = notify.deliver
    try:
        out = io.StringIO()
        notify.deliver = lambda user, summary, body: (True, "delivered as ada")
        with contextlib.redirect_stdout(out):
            code = daemon.client_main(["--notify-test", "--config", str(config)])
        assert code == 0 and "ok " in out.getvalue()

        notify.deliver = lambda user, summary, body: (False, "notify-send exited 1")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = daemon.client_main(["--notify-test", "--config", str(config)])
        assert code == 1 and "FAILED" in out.getvalue()
    finally:
        notify.deliver = saved


def test_denial_hint_is_transient_and_not_persistent(monkeypatch):
    from screentime import notify
    calls = []
    monkeypatch.setattr(notify, "_channel", lambda user: ("/usr/bin/notify-send", 1000, "unix:path=/run/user/1000/bus"))
    def run(args, **kwargs):
        calls.append(args)
        return type("Result", (), {"returncode": 0, "stderr": ""})()
    monkeypatch.setattr(notify.subprocess, "run", run)
    notify.desktop_notifier("ada", transient=True)("Zeitfarm", "Time is up")
    args = calls[0]
    assert "--hint=boolean:transient:true" in args
    assert "--urgency=normal" in args
    assert args[args.index("--expire-time") + 1] == "20000"
    notify.desktop_notifier("ada", critical=True)("Zeitfarm", "Save your work")
    args = calls[1]
    assert "--urgency=critical" in args
    assert "--hint=boolean:transient:true" not in args
