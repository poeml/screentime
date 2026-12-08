# Copyright (C) 2026 Dr. Peter Pöml
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the lease handshake (DESIGN §5), with simulated clocks.

Every scenario here is one that a real machine produces eventually and a
developer cannot reproduce on demand: a suspend, a crash, a server restart, a
client that keeps talking after it was told to stop.
"""

import os
import tempfile
import unittest

from screentime.protocol import LeaseKeeper, LeaseLapsed, TTL_SECONDS
from screentime.store import NotAuthorised, Store

#: A short chunk for the handshake tests, so "later" fits in a few lines.  The
#: size of a chunk is a separate decision and is tested separately below.
CHUNK = 300

#: Enough for three whole chunks, plus a remainder, so most tests never have to
#: think about the budget running out.
BUDGET = 3 * CHUNK + 30


class FakeClock:
    """A clock that moves only when told to.

    ``boot_time`` and ``monotonic_time`` are separate on purpose: suspending
    advances the first and not the second, and confusing the two is the bug
    this class exists to make visible.
    """

    def __init__(self, boot=1000.0, monotonic=None, wall="2026-12-06T20:00:00Z"):
        self.boot_time = boot
        self.monotonic_time = boot if monotonic is None else monotonic
        self.wall = wall

    def boottime(self):
        return self.boot_time

    def monotonic(self):
        return self.monotonic_time

    def realtime(self):
        return self.wall

    def advance(self, seconds):
        """Time passes with the machine awake."""
        self.boot_time += seconds
        self.monotonic_time += seconds

    def suspend(self, seconds):
        """Time passes with the machine asleep: BOOTTIME moves, MONOTONIC stops."""
        self.boot_time += seconds


class KeeperTest(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.store.migrate()
        self.store.add_child("op-child", "ada", "Ada")
        self.store.add_device("op-device", "laptop", "Laptop")
        self.store.authorise("op-auth", "laptop", "ada")
        self.store.credit("op-credit", "ada", BUDGET, "start", "2026-12-06T20:00:00Z")
        self.clock = FakeClock()
        self.keeper = LeaseKeeper(self.store, self.clock, ttl=CHUNK)

    def tearDown(self):
        self.store.close()

    def beat(self, op="op-1", child="ada", device="laptop", session="s1"):
        return self.keeper.keep_alive(op, child, device, session)

    # -- granting ----------------------------------------------------------

    def test_first_heartbeat_grants_a_lease_and_reserves_a_minute(self):
        result = self.beat()
        self.assertEqual(result.action, "granted")
        self.assertEqual(result.reserved_seconds, CHUNK)
        self.assertAlmostEqual(result.deadline_boottime, 1000.0 + CHUNK)
        self.assertEqual(self.store.balance("ada").available, BUDGET - CHUNK)

    def test_a_child_with_no_time_is_told_to_lock_and_nothing_is_reserved(self):
        self.store.credit("op-drain", "ada", -BUDGET, "spent", "2026-12-06T20:00:00Z")
        result = self.beat()
        self.assertTrue(result.should_lock)
        self.assertIsNone(result.lease_id)
        self.assertEqual(self.store.open_leases("ada"), [])

    def test_repeating_the_request_does_not_reserve_twice(self):
        first = self.beat()
        second = self.beat()
        self.assertEqual(first.lease_id, second.lease_id)
        self.assertEqual(self.store.balance("ada").reserved, CHUNK)

    def test_a_blocked_child_is_refused(self):
        self.store.set_blocked("op-block", "ada", True)
        with self.assertRaises(NotAuthorised):
            self.beat()

    # -- renewing ----------------------------------------------------------

    def test_nothing_happens_while_the_lease_has_time_left(self):
        self.beat()
        self.clock.advance(10)
        result = self.beat("op-2")
        self.assertEqual(result.action, "continued")
        self.assertEqual(self.store.balance("ada").reserved, CHUNK)

    def test_renewing_before_the_deadline_reserves_more_and_moves_it(self):
        lease_id = self.beat().lease_id
        self.clock.advance(250)  # less than a third left
        result = self.beat("op-2")
        self.assertEqual(result.action, "renewed")
        self.assertEqual(result.reserved_seconds, 2 * CHUNK)
        self.assertAlmostEqual(result.deadline_boottime, 1000.0 + 2 * CHUNK)
        lease = self.store.lease(lease_id)
        self.assertEqual(lease.reserved_seconds, 2 * CHUNK)

    def test_the_reservation_always_covers_the_whole_window(self):
        # This is the invariant that makes settlement simple: what is bound is
        # what can be spent, for the entire life of the lease.
        self.beat()
        for i in range(2, 12):
            self.clock.advance(20)
            self.beat(f"op-{i}")
        lease = self.store.lease(self.beat("op-9").lease_id)
        window = lease.deadline_boottime - 1000.0
        self.assertEqual(lease.reserved_seconds, window)

    def test_a_repeated_renewal_cannot_reserve_twice(self):
        self.beat()
        self.clock.advance(250)
        first = self.beat("op-2")
        second = self.beat("op-2")  # same request, retried after a lost reply
        self.assertEqual(first.reserved_seconds, second.reserved_seconds)
        self.assertEqual(self.store.balance("ada").reserved, 2 * CHUNK)

    def test_renewal_is_refused_without_funds_and_tells_the_client_to_lock(self):
        self.store.credit("op-trim", "ada", -(BUDGET - CHUNK), "trim", "2026-12-06T20:00:00Z")
        self.beat()  # one chunk reserved, 0 available
        self.clock.advance(250)
        result = self.beat("op-2")
        self.assertTrue(result.should_lock)
        self.assertEqual(self.store.balance("ada").reserved, CHUNK)
        self.assertEqual(len(self.store.open_leases("ada")), 1)

    # -- lapsing -----------------------------------------------------------

    def test_a_late_heartbeat_reports_the_lapse_instead_of_reviving_it(self):
        self.beat()
        self.clock.advance(CHUNK + 5)
        with self.assertRaises(LeaseLapsed):
            self.beat("op-2")

    def test_a_lapsed_lease_is_charged_in_full(self):
        self.beat()
        self.clock.suspend(3600)  # the machine slept; BOOTTIME noticed
        settled = self.keeper.sweep()
        self.assertEqual(len(settled), 1)
        self.assertEqual(settled[0]["used_seconds"], CHUNK)
        balance = self.store.balance("ada")
        self.assertEqual(balance.spent, CHUNK)
        self.assertEqual(balance.reserved, 0)

    def test_a_monotonic_deadline_would_have_given_the_suspend_away_for_free(self):
        # The counter-example, kept as a test because it is the reason the
        # deadline uses BOOTTIME: after an hour asleep, MONOTONIC has moved 0s,
        # so a lease timed on it would still have 59s left and the session
        # would resume as if nothing had happened.
        self.beat()
        self.clock.suspend(3600)
        self.assertEqual(self.clock.monotonic(), 1000.0)
        self.assertGreater(self.clock.boottime(), 1000.0 + CHUNK)

    # -- ending a session --------------------------------------------------

    def test_a_clean_end_books_what_was_used_and_releases_the_rest(self):
        lease_id = self.beat().lease_id
        self.clock.advance(23)
        self.keeper.report_used(lease_id, 23)
        balance = self.store.balance("ada")
        self.assertEqual(balance.spent, 23)
        self.assertEqual(balance.reserved, 0)
        self.assertEqual(self.store.lease(lease_id).state, "settled")

    def test_a_client_cannot_report_more_than_it_reserved(self):
        lease_id = self.beat().lease_id
        result = self.keeper.report_used(lease_id, 100000)
        self.assertEqual(result["used_seconds"], CHUNK)

    def test_settling_twice_is_idempotent_but_a_different_figure_conflicts(self):
        from screentime.store import LeaseConflict

        lease_id = self.beat().lease_id
        self.keeper.report_used(lease_id, 10)
        self.keeper.report_used(lease_id, 10)  # retry of the same report
        with self.assertRaises(LeaseConflict):
            self.keeper.report_used(lease_id, 20)

    def test_a_client_that_vanishes_is_charged_for_everything_it_held(self):
        self.beat()
        self.clock.advance(250)
        self.beat("op-2")  # two chunks reserved
        self.clock.suspend(600)
        self.keeper.sweep()
        self.assertEqual(self.store.balance("ada").spent, 2 * CHUNK)

    def test_a_report_below_the_deadline_is_brought_up_to_it(self):
        # What the lease granted and no longer holds was spent, whatever the
        # client says.  A client that restarts mid-lease loses its counter and
        # would otherwise talk its session cheaper than it was.
        lease_id = self.beat().lease_id
        self.clock.advance(200)
        self.beat("op-2")                       # renewed: deadline 1000+200+300
        self.clock.advance(100)
        result = self.keeper.report_used(lease_id, 100)
        # granted 600, of which 300 are still granted at report time -- those
        # cannot count as spent, whatever the client claims.
        self.assertEqual(result["used_seconds"], 300)

    def test_a_renewal_reply_carries_the_lease_s_own_block(self):
        # The client sets its renew threshold from chunk_s.  If that came
        # from the current policy instead of the lease, a policy change
        # mid-session would put client and server on different schedules.
        lease_id = self.beat().lease_id
        self.clock.advance(200)
        renewed = self.beat("op-2")
        self.assertEqual(renewed.chunk_seconds, CHUNK)
        self.assertEqual(renewed.action, "renewed")
        self.assertEqual(renewed.lease_id, lease_id)

    # -- restarts ----------------------------------------------------------

    def test_a_client_restart_cannot_spend_the_same_time_twice(self):
        self.beat(session="s1")
        # The client crashed and comes back at once, with a new session id.
        result = self.beat("op-new", session="s2")
        # It gets nothing: the old reservation is still open and still bound.
        self.assertTrue(result.should_lock)
        self.assertEqual(self.store.balance("ada").reserved, CHUNK)

    def test_a_client_restart_after_the_old_lease_lapsed_gets_a_fresh_lease(self):
        self.beat(session="s1")
        self.clock.advance(CHUNK + 1)
        self.keeper.sweep()
        result = self.beat("op-new", session="s2")
        self.assertEqual(result.action, "granted")

    def test_a_server_restart_keeps_leases_that_still_have_time(self):
        directory = tempfile.mkdtemp()
        path = os.path.join(directory, "ledger.sqlite")
        store = Store(path)
        store.migrate()
        store.add_child("op-child", "ada", "Ada")
        store.add_device("op-device", "laptop", "Laptop")
        store.authorise("op-auth", "laptop", "ada")
        store.credit("op-credit", "ada", BUDGET, "start", "2026-12-06T20:00:00Z")
        clock = FakeClock()
        keeper = LeaseKeeper(store, clock, ttl=CHUNK)
        lease_id = keeper.keep_alive("op-1", "ada", "laptop", "s1").lease_id
        store.close()

        clock.advance(10)
        store2 = Store(path)
        keeper2 = LeaseKeeper(store2, clock, ttl=CHUNK)
        self.assertEqual(keeper2.recover(), [])  # nothing lapsed
        continued = keeper2.keep_alive("op-2", "ada", "laptop", "s1")
        self.assertEqual(continued.lease_id, lease_id)
        self.assertEqual(continued.action, "continued")
        store2.close()

    def test_a_server_restart_charges_lease_that_lapsed_while_it_was_down(self):
        directory = tempfile.mkdtemp()
        path = os.path.join(directory, "ledger.sqlite")
        store = Store(path)
        store.migrate()
        store.add_child("op-child", "ada", "Ada")
        store.add_device("op-device", "laptop", "Laptop")
        store.authorise("op-auth", "laptop", "ada")
        store.credit("op-credit", "ada", BUDGET, "start", "2026-12-06T20:00:00Z")
        clock = FakeClock()
        LeaseKeeper(store, clock, ttl=CHUNK).keep_alive("op-1", "ada", "laptop", "s1")
        store.close()

        clock.suspend(CHUNK + 60)
        store2 = Store(path)
        self.assertEqual(len(LeaseKeeper(store2, clock, ttl=CHUNK).recover()), 1)
        self.assertEqual(store2.balance("ada").spent, CHUNK)
        store2.close()

    # -- revocation --------------------------------------------------------

    def test_blocking_a_child_ends_its_session_at_once(self):
        self.beat()
        self.clock.advance(10)
        self.store.set_blocked("op-block", "ada", True)
        self.keeper.revoke("ada")
        self.assertEqual(self.store.open_leases("ada"), [])
        self.assertEqual(self.store.balance("ada").reserved, 0)
        with self.assertRaises(NotAuthorised):
            self.beat("op-2")

    # -- sweeping ----------------------------------------------------------

    def test_sweeping_twice_charges_once(self):
        self.beat()
        self.clock.suspend(CHUNK + 60)
        self.assertEqual(len(self.keeper.sweep()), 1)
        self.assertEqual(self.keeper.sweep(), [])
        self.assertEqual(self.store.balance("ada").spent, CHUNK)

    def test_invariants_hold_after_every_scenario(self):
        self.beat()
        self.clock.advance(45)
        self.beat("op-2")
        self.clock.suspend(300)
        self.keeper.sweep()
        self.assertEqual(self.store.check_invariants(), [])
    # -- the size of a chunk (ADR 0003) ------------------------------------


class LastChunkTest(unittest.TestCase):
    """The default chunk against a budget that is not a multiple of it.

    Separate from the handshake tests because it is a different question: not
    how a lease behaves, but how much time one lease is worth.
    """

    def setUp(self):
        self.store = Store()
        self.store.migrate()
        self.store.add_child("c", "ada", "Ada")
        self.store.add_device("d", "laptop", "Laptop")
        self.store.authorise("a", "laptop", "ada")
        self.store.credit("cr", "ada", 1000, "start", "2026-12-06T20:00:00Z")
        self.clock = FakeClock()
        self.keeper = LeaseKeeper(self.store, self.clock)  # the default chunk

    def tearDown(self):
        self.store.close()

    def beat(self, op="op-1"):
        return self.keeper.keep_alive(op, "ada", "laptop", "s1")

    def test_the_last_chunk_of_a_budget_is_short_and_still_given(self):
        first = self.beat()
        self.assertEqual(first.reserved_seconds, TTL_SECONDS)
        self.clock.advance(TTL_SECONDS - 1)
        second = self.beat()
        self.assertEqual(second.action, "renewed")
        self.assertEqual(second.reserved_seconds, 1000)
        self.assertEqual(self.store.balance("ada").available, 0)

    def test_a_short_last_chunk_still_covers_its_whole_window(self):
        first = self.beat()
        self.clock.advance(TTL_SECONDS - 1)
        second = self.beat()
        # The second chunk starts where the first one ends, so the reservation
        # must cover [old deadline, new deadline] exactly.
        self.assertEqual(
            second.reserved_seconds - first.reserved_seconds,
            second.deadline_boottime - first.deadline_boottime
        )
        self.assertEqual(self.store.check_invariants(), [])

    def test_no_network_uses_up_the_chunk_and_then_locks(self):
        # The child on a train: no heartbeat gets through at all.
        self.store.credit("drain", "ada", -100, "spent", "2026-12-06T20:00:00Z")
        self.beat()
        self.clock.advance(TTL_SECONDS)
        with self.assertRaises(LeaseLapsed):
            self.beat()
        self.keeper.sweep()
        self.assertEqual(self.store.balance("ada").available, 0)
        self.assertEqual(self.beat().action, "lock")


class ParentChosenLengthTest(unittest.TestCase):
    """ADR 0004: the parent sets the block, the child keeps it offline."""

    def setUp(self):
        self.store = Store()
        self.store.migrate()
        self.store.add_child("c", "ada", "Ada")
        self.store.add_device("d", "laptop", "Laptop")
        self.store.authorise("a", "laptop", "ada")
        self.store.credit("cr", "ada", 4 * 3600, "start", "2026-12-07T08:00:00Z")
        self.clock = FakeClock()
        self.keeper = LeaseKeeper(self.store, self.clock)

    def tearDown(self):
        self.store.close()

    def set_policy(self, minutes):
        self.store.set_policy(f"policy-{minutes}", "ada", minutes * 60)

    def beat(self, op, minutes=None, session="s1"):
        # No length reaches the client call: the policy is the parent's, and
        # the client only ever asks for time (ADR 0005).
        if minutes is not None:
            self.set_policy(minutes)
        return self.keeper.keep_alive(op, "ada", "laptop", session)

    def test_a_twenty_minute_grant_is_twenty_minutes(self):
        result = self.beat("op-1", minutes=20)
        self.assertEqual(result.reserved_seconds, 20 * 60)
        self.assertAlmostEqual(result.remaining_seconds, 20 * 60)
        self.assertEqual(self.store.lease(result.lease_id).chunk_seconds, 20 * 60)

    def test_a_two_hour_grant_survives_an_hour_offline(self):
        result = self.beat("op-1", minutes=120)
        self.assertEqual(result.reserved_seconds, 120 * 60)
        self.clock.suspend(3600)
        # Nothing to renew, and the lease still has an hour on it.
        again = self.beat("op-2")
        self.assertEqual(again.action, "continued")
        self.assertEqual(again.lease_id, result.lease_id)
        self.assertAlmostEqual(again.remaining_seconds, 3600)

    def test_renewal_keeps_the_length_the_parent_chose(self):
        first = self.beat("op-1", minutes=20)
        self.clock.advance(20 * 60 - 60)  # inside the last third
        second = self.beat("op-2")
        self.assertEqual(second.action, "renewed")
        self.assertEqual(second.reserved_seconds, 2 * 20 * 60)
        lease = self.store.lease(first.lease_id)
        self.assertEqual(lease.chunk_seconds, 20 * 60)
        self.assertEqual(lease.reserved_seconds, 2 * 20 * 60)

    def test_five_minutes_is_the_smallest_block(self):
        self.assertEqual(self.beat("op-1", minutes=5).reserved_seconds, 300)

    def test_a_length_below_five_minutes_is_refused(self):
        self.store.set_policy("policy-4", "ada", 4 * 60)
        with self.assertRaises(ValueError):
            self.beat("op-1")

    def test_a_length_that_is_not_a_whole_block_is_refused(self):
        for minutes in (7, 22, 61):
            self.store.set_policy(f"policy-{minutes}", "ada", minutes * 60)
            with self.assertRaises(ValueError):
                self.beat(f"op-{minutes}")

    def test_the_policy_is_not_something_the_client_can_name(self):
        import inspect

        signature = inspect.signature(LeaseKeeper.keep_alive)
        self.assertNotIn("minutes", signature.parameters)
        self.assertNotIn("seconds", signature.parameters)

    def test_a_default_that_is_not_a_whole_block_is_refused(self):
        with self.assertRaises(ValueError):
            LeaseKeeper(self.store, self.clock, ttl=45)

    def test_a_grant_longer_than_the_budget_is_cut_to_the_budget(self):
        self.store.credit("drain", "ada", -(4 * 3600 - 300), "spent", "2026-12-07T08:00:00Z")
        result = self.beat("op-1", minutes=120)
        self.assertEqual(result.reserved_seconds, 300)
        # The block the parent asked for is recorded, so the client knows this
        # was a short tail and not a five-minute policy.
        self.assertEqual(self.store.lease(result.lease_id).chunk_seconds, 120 * 60)

    def test_a_policy_change_does_not_shorten_a_running_lease(self):
        first = self.beat("op-1", minutes=120)
        self.set_policy(5)
        self.clock.advance(60)
        again = self.beat("op-2")
        self.assertEqual(again.action, "continued")
        self.assertEqual(self.store.lease(first.lease_id).chunk_seconds, 120 * 60)

    def test_without_a_policy_the_default_applies(self):
        result = self.beat("op-1")
        self.assertEqual(result.reserved_seconds, self.keeper.ttl)
        self.assertEqual(result.reserved_seconds, 15 * 60)

    def test_the_policy_is_per_child(self):
        self.store.add_child("c2", "marie", "Marie")
        self.store.authorise("a2", "laptop", "marie")
        self.store.credit("cr2", "marie", 4 * 3600, "start", "2026-12-07T08:00:00Z")
        self.store.set_policy("p-ada", "ada", 10 * 60)
        self.store.set_policy("p-marie", "marie", 60 * 60)
        self.assertEqual(
            self.keeper.keep_alive("op-1", "ada", "laptop", "s1").reserved_seconds, 600
        )
        self.assertEqual(
            self.keeper.keep_alive("op-2", "marie", "laptop", "s2").reserved_seconds, 3600
        )

    def test_the_tail_of_a_budget_shorter_than_the_block_is_still_given(self):
        self.store.credit("drain", "ada", -(4 * 3600 - 200), "spent", "2026-12-07T08:00:00Z")
        result = self.beat("op-1", minutes=15)
        self.assertEqual(result.reserved_seconds, 200)


if __name__ == "__main__":
    unittest.main()


def test_a_credential_copy_wins_over_the_configured_path(tmp_path, monkeypatch):
    """systemd hands the service a copy; the file on disk may be root-only.

    That is the difference between a server that connects and one that reports
    errno 13 for a whole evening, so it is worth pinning down.
    """
    from screentime import mqtt

    configured = "/etc/screentime/server.key"
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    assert mqtt._credential(configured) == configured
    assert mqtt._credential(None) is None

    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    # Nothing there yet: the configured path is still the answer.
    assert mqtt._credential(configured) == configured

    (tmp_path / "server.key").write_text("x")
    assert mqtt._credential(configured) == str(tmp_path / "server.key")
    # A file that was not handed in keeps its path.
    assert mqtt._credential("/etc/screentime/ca.crt") == "/etc/screentime/ca.crt"


def test_an_unreadable_key_names_the_file_and_the_uid():
    """errno 13 on connect reads as a network fault; say what it really is."""
    from screentime import mqtt

    text = mqtt._unreadable("/etc/screentime/server.key", PermissionError(13, "Permission denied"))
    assert "/etc/screentime/server.key" in text
    assert "Permission denied" in text
    assert "uid" in text
    assert "LoadCredential" in text


def test_a_failing_handler_does_not_kill_the_network_thread():
    """One bad message must not silence the server for everyone.

    ``_on_message`` runs on paho's network thread.  An exception there ends the
    thread while the socket stays open and unread: the client sees CLOSE-WAIT,
    systemd still reports "active (running)", and nothing is answered again.
    """
    import logging
    from types import SimpleNamespace

    from screentime import mqtt

    link = mqtt._Connection(mqtt.BrokerSettings(host="broker"))
    seen = []

    def explode(topic, payload):
        raise RuntimeError("boom")

    def note(topic, payload):
        seen.append(topic)

    link._handlers = [("screentime/v1/+/+/up", explode), ("screentime/v1/+/+/up", note)]
    message = SimpleNamespace(
        topic="screentime/v1/ada/laptop/up", payload=b"{}"
    )

    records = []
    handler = logging.Handler()
    handler.emit = records.append
    log = logging.getLogger("screentime.mqtt")
    log.addHandler(handler)
    try:
        link._on_message(None, None, message)
    finally:
        log.removeHandler(handler)

    assert seen == ["screentime/v1/ada/laptop/up"], "the next handler still ran"
    assert records and records[0].levelno >= logging.ERROR
    assert "carrying on" in records[0].getMessage()


class RenewalBandTest(unittest.TestCase):
    """Client and server must agree on when a renewal is due.

    The client renews at a third of the *block*; the server renewed at a third
    of its *default* block.  They agree until the policy differs from the
    default, which is the normal case -- the parent sets 15 minutes for a
    child and the server's default is something else.  Then the client asks
    while the server answers "continued", every second, for as long as the
    band lasts.
    """

    def setUp(self):
        self.store = Store()
        self.store.migrate()
        self.store.add_child("op-child", "ada", "Ada")
        self.store.add_device("op-device", "laptop", "Laptop")
        self.store.authorise("op-auth", "laptop", "ada")
        self.store.credit("op-credit", "ada", 4 * 3600, "start", "2026-12-06T20:00:00Z")
        self.clock = FakeClock()
        self.keeper = LeaseKeeper(self.store, self.clock, ttl=CHUNK)

    def tearDown(self):
        self.store.close()

    def test_the_renewal_point_moves_with_the_lease_not_the_default(self):
        self.store.set_policy("op-policy", "ada", 10 * 60)
        first = self.keeper.keep_alive("op-1", "ada", "laptop", "s1")
        self.assertEqual(first.reserved_seconds, 600)
        # 200s left of a 600s block is a third: due.  Against the 300s default
        # it looked like plenty and was continued instead -- the band in which
        # a client asks every second and never receives more time.
        self.clock.boot_time += first.remaining_seconds - 200
        answer = self.keeper.keep_alive("op-2", "ada", "laptop", "s1")
        self.assertIn(answer.action, ("renewed", "granted"))
