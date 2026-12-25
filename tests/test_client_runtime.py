"""Exercise the new runtime without a broker, logind or graphical session."""
import unittest
from types import SimpleNamespace as NS
from screentime import wire, notify
from screentime.config import ClientConfig
from screentime.client_runtime import Meter
from screentime.session_bus import from_properties
from test_client import FakeLink, lease
from test_protocol import FakeClock
from unittest.mock import patch


class MeterTest(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.link = FakeLink()
        self.denials = []
        self.m = Meter(ClientConfig(child="ada", device="pc", user="ada"),
                       self.clock, self.link, True,
                       lambda sid, reason: self.denials.append((sid, reason)),
                       lambda *args: None)

    def session(self, sid="3"):
        self.m.observe(True, NS(id=sid))
        self.m.step()

    def reply(self, **fields):
        op = self.link.last("hello")["id"]
        data = lease(op=op, **fields)
        self.m.receive(wire.topic_down("ada", "pc"), wire.encode(data))

    def test_entry_notice_after_confirmed_grant_not_after_renewal(self):
        notices = []
        self.m.notification = lambda title, body: notices.append((title, body))
        self.session()
        self.assertEqual(notices, [])
        self.reply(remaining=900, granted=900, available=1500)
        self.assertEqual(notices, [("Zeitfarm", "Screen time available: 40 min.")])
        self.reply(remaining=900, granted=900, available=1500)
        self.assertEqual(len(notices), 1)
        self.m.client.refresh_credit()
        self.m.step()
        op = self.link.last("beat")["id"]
        self.m.receive(wire.topic_down("ada", "pc"), wire.encode(
            lease(op=op, action="continued", remaining=900, granted=900, available=1500)))
        self.assertEqual(len(notices), 1)
        self.m.observe(True, None)
        self.session()
        self.reply(remaining=600, granted=600, available=1200)
        self.assertEqual(notices[-1], ("Zeitfarm", "Screen time available: 30 min."))
        self.assertEqual(len(notices), 2)

    def test_entry_waits_for_known_session(self):
        notices = []
        self.m.notification = lambda title, body: notices.append(body)
        self.session()
        self.m.observe(False, None)
        self.reply(remaining=900, granted=900, available=1500)
        self.assertEqual(notices, [])
        self.m.observe(True, NS(id="3"))
        self.m.step()
        self.assertEqual(notices, ["Screen time available: 40 min."])

    def test_entry_in_last_minute_prefers_urgent_warning(self):
        normal, urgent = [], []
        self.m.notification = lambda *args: normal.append(args)
        self.m.urgent_notification = lambda *args: urgent.append(args)
        self.session()
        self.reply(remaining=50, granted=50, available=0)
        self.m.step()
        self.assertEqual(normal, [])
        self.assertEqual(len(urgent), 1)

    def test_downtime_denial_has_specific_notice_and_preserves_credit(self):
        self.m.dry_run = False
        normal, denied = [], []
        self.m.notification = lambda title, body: normal.append(body)
        self.m.denial_notification = lambda title, body: denied.append(body)
        self.session()
        op = self.link.last("hello")["id"]
        self.m.receive(wire.topic_down("ada", "pc"), wire.encode(dict(
            lease(op=op, remaining=30, granted=30, available=7200),
            reason=wire.DOWNTIME)))
        self.assertEqual(normal, [])
        self.m.step()
        self.clock.advance(30)
        self.m.step()
        self.assertEqual(self.denials, [("3", wire.DOWNTIME)])
        self.assertEqual(self.m.denial_reason, wire.DOWNTIME)
        self.assertIn("remaining screen time is preserved", denied[0])

    def test_real_denial_survives_lock_unlock_and_offline_attempts(self):
        self.m.dry_run = False
        notices = []
        self.m.denial_notification = lambda title, body: notices.append(body)
        self.session()
        self.reply(action="lock", remaining=0, granted=0, available=0, lease=None)
        self.m.step()
        self.assertEqual(len(self.denials), 1)
        self.assertIn("screen time is up", notices[0])
        self.m.observe(True, None)
        self.link.fail = True
        for _ in range(3):
            self.clock.advance(1)
            self.session()
            self.assertIsNone(self.m.client)
            self.m.observe(True, None)
        self.assertEqual(self.link.count(wire.HELLO), 1)
        self.assertEqual(len(self.denials), 4)
        self.assertEqual(len(notices), 1)

    def test_real_denial_rechecks_without_grant_and_recovers_on_fresh_status(self):
        self.m.dry_run = False
        self.session()
        self.reply(action="lock", remaining=0, granted=0, available=0, lease=None)
        self.m.step()
        self.m.observe(True, None)
        self.m.step()
        op = self.link.last(wire.ACCESS_CHECK)["id"]
        topic = wire.topic_down("ada", "pc")
        self.m.receive(topic, wire.encode(wire.message(wire.ACCESS_STATUS, "stale",
                                                      possible=True, reason=None)))
        self.assertEqual(self.m.access_until, 0)
        self.m.receive(topic, wire.encode(wire.message(wire.ACCESS_STATUS, op,
                                                      possible=True, reason=None)))
        self.m.step()
        self.assertIsNone(self.m.client)
        self.assertEqual(self.link.count(wire.HELLO), 1)
        self.session()
        self.assertEqual(self.link.count(wire.HELLO), 2)
        self.reply()
        self.assertTrue(self.m.client.running)
        self.assertIsNone(self.m.denial_reason)

    def test_idle_negative_access_checks_back_off_but_credit_wakes_them(self):
        self.m.dry_run = False
        self.session()
        self.reply(action="lock", remaining=0, granted=0, available=0, lease=None)
        self.m.step()
        self.m.observe(True, None)
        self.m.step()
        op = self.link.last(wire.ACCESS_CHECK)["id"]
        topic = wire.topic_down("ada", "pc")
        self.m.receive(topic, wire.encode(wire.message(wire.ACCESS_STATUS, op,
                                                      possible=False, reason=wire.NO_CREDIT)))
        self.assertGreaterEqual(self.m.access_next_at, self.clock.boottime() + 30)
        before = self.link.count(wire.ACCESS_CHECK)
        self.clock.advance(5)
        self.m.step()
        self.assertEqual(self.link.count(wire.ACCESS_CHECK), before)
        self.m.receive(topic, wire.encode(wire.message(wire.CREDIT_CHANGED, "credit/test",
                                      credited_s=300, left_s=300, blocked=False, resumed=False)))
        self.m.step()
        self.assertEqual(self.link.count(wire.ACCESS_CHECK), before + 1)
        self.assertIsNone(self.m.client)

    def test_real_final_warning_does_not_extend_grant(self):
        self.m.dry_run = False
        warnings = []
        self.m.urgent_notification = lambda title, body: warnings.append(body)
        self.session()
        self.reply(remaining=120, granted=120, available=0)
        deadline = self.m.client.deadline
        self.clock.advance(60)
        self.m.step()
        self.clock.advance(51)
        self.m.step()
        self.assertIn("screen may lock", warnings[-1])
        count = len(warnings)
        self.m.step()
        self.assertEqual(len(warnings), count)
        self.assertEqual(self.m.client.deadline, deadline)
        self.clock.advance(9)
        self.m.step()
        self.assertTrue(self.denials)

    def test_initial_real_grace_is_not_restarted_by_session_switch(self):
        self.m.dry_run = False
        self.link.fail = True
        self.session()
        self.clock.advance(2)
        self.m.observe(True, None)
        self.clock.advance(2)
        self.session()
        self.assertIsNone(self.m.client)
        self.assertTrue(self.denials)
        self.assertIsNotNone(self.m.denial_reason)

    def test_real_initial_offline_grace_is_short(self):
        self.m.dry_run = False
        self.link.fail = True
        self.session()
        self.clock.advance(4)
        self.m.step()
        self.assertEqual(len(self.denials), 1)
        self.assertIsNotNone(self.m.denial_reason)

    def test_suback_retries_hello_without_extending_entry(self):
        self.m.dry_run = False
        self.session()
        op = self.link.last(wire.HELLO)["id"]
        self.clock.advance(2)
        self.m.subscription_ready()
        self.m.step()
        self.assertEqual(self.link.count(wire.HELLO), 2)
        self.assertEqual(self.link.last(wire.HELLO)["id"], op)
        self.clock.advance(1.1)
        self.m.subscription_ready()
        self.m.step()
        self.assertEqual(self.denials, [("3", "authorisation unavailable")])

    def test_suback_while_denied_rechecks_without_granting_time(self):
        self.m.dry_run = False
        self.session()
        self.reply(action="lock", remaining=0, granted=0, available=0, lease=None)
        self.m.observe(True, None)
        self.link.fail = True
        self.m.step()
        self.link.fail = False
        self.m.subscription_ready()
        self.m.step()
        self.assertEqual(self.link.count(wire.ACCESS_CHECK), 1)
        self.assertIsNone(self.m.client)
        self.assertEqual(self.m.access_until, 0)
        self.assertIsNotNone(self.m.denial_reason)

    def test_unknown_snapshot_does_not_settle(self):
        self.session()
        self.reply()
        c = self.m.client
        self.m.observe(False, None)
        self.m.step()
        self.assertIs(self.m.client, c)
        self.assertEqual(self.link.count("bye"), 0)
        self.m.observe(True, None)
        self.assertEqual(self.link.count("bye"), 1)

    def test_denial_retries_same_link_after_thirty_seconds(self):
        self.session()
        self.reply(action="lock", remaining=0, granted=0, available=0, lease=None)
        self.m.step()
        self.assertEqual(len(self.denials), 1)
        self.clock.advance(29)
        self.m.step()
        self.assertEqual(self.link.count("hello"), 1)
        self.clock.advance(1)
        self.m.step()
        self.assertEqual(self.link.count("hello"), 2)

    def test_late_old_session_reply_ignored(self):
        self.session()
        old = self.link.last("hello")["id"]
        self.session("4")
        self.m.receive(wire.topic_down("ada", "pc"), wire.encode(lease(op=old)))
        self.assertIsNone(self.m.client.deadline)
        self.reply()
        self.assertTrue(self.m.client.running)

    def test_offline_start_expires_without_connect(self):
        self.link.fail = True
        self.session()
        self.clock.advance(31)
        self.m.step()
        self.assertEqual(len(self.denials), 1)


class SessionPropertiesTest(unittest.TestCase):
    def test_native_variants(self):
        values = {k: NS(value=v) for k, v in {
            "Id":"3", "User":[1000, "/user"], "Name":"ada",
            "Seat":["seat0", "/seat"], "Type":"wayland", "Class":"user",
            "Active":True, "State":"active", "Remote":False, "LockedHint":False,
        }.items()}
        session = from_properties(values)
        self.assertEqual(session.uid, 1000)
        self.assertEqual(session.seat, "seat0")
        self.assertIs(session.locked_hint, False)


class NotifyTest(unittest.TestCase):
    def test_manager_launches_unprivileged_notifier(self):
        with patch.object(notify, "_channel", return_value=("/usr/bin/notify-send", 1000, "unix:path=/run/user/1000/bus")), \
             patch.object(notify.subprocess, "run", return_value=NS(returncode=0)) as run:
            self.assertTrue(notify.deliver("ada", "title", "$literal")[0])
            args, kw = run.call_args
            self.assertEqual(args[0][0], "/usr/bin/systemd-run")
            self.assertIn("--uid=1000", args[0])
            self.assertIn("--expand-environment=no", args[0])
            self.assertNotIn("user", kw)


class SessionSnapshotTest(unittest.IsolatedAsyncioTestCase):
    async def test_only_local_target_user_is_queried(self):
        from unittest.mock import AsyncMock
        from screentime.session_bus import SessionMonitor
        monitor = SessionMonitor("ada", lambda: None)
        props = {k: NS(value=v) for k, v in {
            "Id":"3", "User":[1000, "/user"], "Name":"ada",
            "Seat":["seat0", "/seat"], "Type":"wayland", "Class":"user",
            "Active":True, "State":"active", "Remote":False, "LockedHint":False,
        }.items()}
        rows = [["1", 0, "root", "", "/root_session"],
                ["2", 1001, "other", "seat0", "/other_session"],
                ["3", 1000, "ada", "seat0", "/ada_session"]]
        monitor.call = AsyncMock(side_effect=[[rows], [props]])
        self.assertEqual((await monitor.snapshot()).id, "3")
        self.assertEqual(monitor.call.await_count, 2)
        self.assertEqual(monitor.call.call_args.args[1], "/ada_session")

    async def test_locked_or_background_desktop_is_not_chargeable(self):
        from unittest.mock import AsyncMock
        from screentime.session_bus import SessionMonitor
        monitor = SessionMonitor("ada", lambda: None)
        for state, active, locked in (("active", True, True), ("online", False, False)):
            props = {k: NS(value=v) for k, v in {
                "Id":"3", "User":[1000, "/user"], "Name":"ada",
                "Seat":["seat0", "/seat"], "Type":"wayland", "Class":"user",
                "Active":active, "State":state, "Remote":False, "LockedHint":locked,
            }.items()}
            monitor.call = AsyncMock(side_effect=[[[["3", 1000, "ada", "seat0", "/s"]]], [props]])
            self.assertIsNone(await monitor.snapshot())
            self.assertEqual(monitor.desktop_session.id, "3")
        monitor.call = AsyncMock(return_value=[[]])
        self.assertIsNone(await monitor.snapshot())
        self.assertIsNone(monitor.desktop_session)

    async def test_unknown_lock_hint_is_not_a_confirmed_inactive_session(self):
        from unittest.mock import AsyncMock
        from screentime.session_bus import SessionMonitor
        from screentime.logind import LogindError
        monitor = SessionMonitor("ada", lambda: None)
        props = {k: NS(value=v) for k, v in {
            "Id":"3", "User":[1000, "/user"], "Name":"ada",
            "Seat":["seat0", "/seat"], "Type":"wayland", "Class":"user",
            "Active":True, "State":"active", "Remote":False,
        }.items()}
        monitor.call = AsyncMock(side_effect=[[[["3", 1000, "ada", "seat0", "/s"]]], [props]])
        with self.assertRaises(LogindError):
            await monitor.snapshot()

    async def test_snapshot_failure_is_not_an_empty_snapshot(self):
        from unittest.mock import AsyncMock
        from screentime.session_bus import SessionMonitor
        from screentime.logind import LogindError
        monitor = SessionMonitor("ada", lambda: None)
        monitor.call = AsyncMock(side_effect=LogindError("bus lost"))
        with self.assertRaises(LogindError):
            await monitor.snapshot()


class PersistentLinkTest(unittest.TestCase):
    def test_only_a_successful_subscription_wakes_the_meter(self):
        from unittest.mock import Mock
        from screentime.mqtt import MqttLink, BrokerSettings
        link = MqttLink(BrokerSettings(host="test"))
        ready = Mock()
        with patch.object(link, "_build") as build:
            link.start_persistent(on_ready=ready)
            client = build.return_value
            link._on_connect(client, None, None, 0)
            client.on_subscribe(client, None, 1, [128])
            ready.assert_not_called()
            client.on_subscribe(client, None, 2, [1])
            ready.assert_called_once_with()
            link.stop()
            client.on_subscribe(client, None, 3, [1])
            ready.assert_called_once_with()

    def test_not_ready_until_subscription_ack(self):
        from unittest.mock import Mock
        from screentime.mqtt import MqttLink, BrokerSettings
        link = MqttLink(BrokerSettings(host="test"))
        link._client = Mock()
        link._client.is_connected.return_value = True
        link._client.publish.return_value = NS(rc=0)
        with self.assertRaises(OSError):
            link.send("topic", "hello")
        link._on_subscribe(None, None, 1, [1])
        link.send("topic", "hello")
        link._client.publish.assert_called_once()
        link._on_disconnect(None, None, 1)
        with self.assertRaises(OSError):
            link.send("topic", "hello")


class WarningUrgencyTest(unittest.TestCase):
    def test_downtime_warns_before_lock_even_in_unlimited_mode_with_credit(self):
        from screentime.client import Client
        from screentime.client_runtime import denial_message
        for unlimited in (False, True):
            with self.subTest(unlimited=unlimited):
                normal, urgent, locks = [], [], []
                clock = FakeClock()
                link = FakeLink(fail=True)
                client = Client("ada", "pc", "3", link, clock,
                                lock=locks.append,
                                notify=lambda *args: normal.append(args),
                                notify_urgent=lambda *args: urgent.append(args))
                client.on_lease(dict(lease(remaining=300, granted=300, available=7200),
                                     reason=wire.DOWNTIME, unlimited=unlimited))
                client.tick()
                client.tick()
                self.assertEqual(len(normal), 1)
                self.assertIn("daily downtime begins in 5 minutes", normal[0][1])
                clock.advance(240)
                client.tick()
                client.tick()
                self.assertEqual(len(urgent), 1)
                self.assertIn("daily downtime begins in 1 minute", urgent[0][1])
                self.assertEqual(locks, [])
                clock.advance(60)
                client.tick()
                self.assertEqual(locks, [wire.DOWNTIME])
                self.assertIn("downtime has started", denial_message(locks[0]))

    def test_only_final_warning_is_urgent(self):
        from screentime.client import Client
        normal, urgent = [], []
        clock = FakeClock()
        client = Client("ada", "pc", "3", FakeLink(), clock,
                        notify=lambda *args: normal.append(args),
                        notify_urgent=lambda *args: urgent.append(args))
        client.on_lease(lease(remaining=600, granted=600, available=0))
        clock.advance(300)
        client.tick()
        self.assertEqual(len(normal), 1)
        self.assertEqual(urgent, [])
        clock.advance(240)
        client.tick()
        client.tick()
        self.assertEqual(len(urgent), 1)
        self.assertIn("1 minute", urgent[0][1])

    def test_short_recovered_reservation_warns_once(self):
        from screentime.client import Client
        urgent = []
        clock = FakeClock()
        client = Client("ada", "pc", "3", FakeLink(), clock,
                        notify_urgent=lambda *args: urgent.append(args))
        client.on_lease(lease(action="lock", remaining=20, granted=300, available=0))
        client.tick()
        client.tick()
        self.assertEqual(len(urgent), 1)
        self.assertIn("20 seconds", urgent[0][1])

    def test_critical_delivery_sets_app_icon_and_urgency(self):
        with patch.object(notify, "_channel", return_value=("/usr/bin/notify-send", 1000, "unix:path=/run/user/1000/bus")), \
             patch.object(notify.subprocess, "run", return_value=NS(returncode=0)) as run:
            self.assertTrue(notify.deliver("ada", "title", "body", critical=True)[0])
            args = run.call_args.args[0]
            self.assertIn("--urgency=critical", args)
            self.assertIn("--icon=dialog-warning", args)
            self.assertIn("--app-name=Zeitfarm", args)
            self.assertEqual(args[args.index("--expire-time") + 1], "0")

    def test_reservation_log_distinguishes_credit(self):
        from screentime.client import Client
        client = Client("ada", "pc", "3", FakeLink(), FakeClock())
        with self.assertLogs("screentime.client", level="INFO") as logs:
            client.on_lease(lease(remaining=300, granted=300, available=0))
        self.assertIn("Screen time left: 5 min (5 min reserved locally, 0 s unreserved)", logs.output[0])
        self.assertNotIn("ada@laptop", logs.output[0])


class CreditPushTest(MeterTest):
    def setUp(self):
        super().setUp()
        self.notices = []
        self.m.notification = lambda title, body: self.notices.append(body)

    def push(self, op="credit/1", blocked=False, added=300, left=300, resumed=False):
        msg = wire.message(wire.CREDIT_CHANGED, op, credited_s=added,
                           left_s=left, blocked=blocked, resumed=resumed)
        self.m.receive(wire.topic_down("ada", "pc"), wire.encode(msg))

    def test_push_interrupts_denied_retry_without_granting_time(self):
        self.session()
        self.reply(action="lock", remaining=0, granted=0, available=0, lease=None)
        self.m.step()
        self.push()
        self.m.step()
        self.assertEqual(self.link.count("hello"), 2)
        self.assertIsNone(self.m.client.deadline)
        self.assertIn("5 min", self.notices[0])
        self.push()
        self.assertEqual(len(self.notices), 1)

    def test_push_while_blocked_does_not_restart(self):
        self.session()
        self.reply(action="lock", remaining=0, granted=0, available=0, lease=None)
        self.m.step()
        self.push(blocked=True)
        self.m.step()
        self.assertEqual(self.link.count("hello"), 1)
        self.assertIn("still suspended", self.notices[0])

    def test_active_final_reservation_rechecks_on_topup(self):
        self.session()
        self.reply(remaining=300, granted=300, available=0)
        c = self.m.client
        self.clock.advance(201)
        c.tick()
        op = self.link.last("beat")["id"]
        self.m.receive(wire.topic_down("ada", "pc"), wire.encode(
            lease(op=op, action="lock", remaining=99, granted=300, available=0)))
        self.assertTrue(c.no_more_time)
        deadline = c.deadline
        self.push()
        self.m.step()
        self.assertEqual(self.link.count("beat"), 2)
        self.assertEqual(c.deadline, deadline)
        op = self.link.last("beat")["id"]
        self.m.receive(wire.topic_down("ada", "pc"), wire.encode(
            lease(op=op, action="renewed", remaining=399, granted=600, available=0)))
        self.assertFalse(c.no_more_time)
        self.assertEqual(c.remaining(), 399)
