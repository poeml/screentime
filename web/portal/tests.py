# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile
import uuid
from pathlib import Path
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from screentime.store import Store
from .models import Family, ParentMembership, ChildAccount

class ParentDashboardTests(TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / ".web-dev-ledger.db"
        settings_override = self.settings(SCREENTIME_LEDGER=str(self.path))
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        with Store(str(self.path)) as store:
            store.migrate()
            store.add_child("c1", "one", "One")
            store.add_child("c2", "two", "Two")
        User = get_user_model()
        self.parent = User.objects.create_user(username="parent", password="not-a-real-password")
        f1, f2 = Family.objects.create(name="First"), Family.objects.create(name="Second")
        ParentMembership.objects.create(user=self.parent, family=f1)
        self.child = ChildAccount.objects.create(family=f1, name="First child", ledger_child_id="one")
        self.other = ChildAccount.objects.create(family=f2, name="Other child", ledger_child_id="two")

    def test_history_has_daily_totals_without_usage_times(self):
        from unittest.mock import patch
        self.client.force_login(self.parent)
        with Store(str(self.path)) as db:
            db.add_device("device", "desk", "Kitchen Mac")
            db.authorise("pair", "desk", "one", trusted_meter=True)
            db.credit("credit", "one", 3600, "test", "2026-12-29T08:00:00Z")
            db.grant_lease("grant", "lease", "one", "desk", "private", 600, 700,
                           "2026-12-29T09:17:00Z", opened_boottime=100, metered=True)
            db.final_usage("one", "desk", "lease", 420, "2026-12-29T09:24:00Z")
        url = reverse("child_history", args=[self.child.pk])
        with patch("screentime.accounts._timestamp", return_value="2026-12-29T10:00:00Z"):
            response = self.client.get(url)
            self.assertContains(response, "Kitchen Mac")
            self.assertContains(response, "7 min")
            self.assertContains(response, "53 min")
            self.assertNotContains(response, "10:17")
            self.assertNotContains(response, "10:24")
            self.assertEqual(response.context["week_total"], 420)
            self.assertEqual(self.client.get(url, {"day": 30}).status_code, 404)
            self.assertEqual(self.client.get(url, {"day": 7}).context["week_total"], 0)

    def test_daily_downtime_form_is_child_scoped_and_can_be_disabled(self):
        self.client.force_login(self.parent)
        def save(child, **fields):
            return self.client.post(reverse("adjust", args=[child.pk]), {
                "action": "downtime", "operation": uuid.uuid4(), **fields},
                HTTP_X_ZEITFARM_FRAGMENT="1")
        self.assertFalse(self.state()["downtime_enabled"])
        self.assertEqual(save(self.other, enabled="on", start="22:00", end="08:00").status_code, 404)
        self.assertFalse(save(self.child, enabled="on", start="22:00", end="22:00").json()["ok"])
        self.assertTrue(save(self.child, enabled="on", start="22:00", end="08:00").json()["ok"])
        self.assertEqual(self.state()["downtime_start"], "22:00")
        self.assertEqual(self.state()["downtime_end"], "08:00")
        self.assertContains(self.client.get(reverse("dashboard")), "22:00")
        self.assertTrue(save(self.child).json()["ok"])
        self.assertFalse(self.state()["downtime_enabled"])
        with Store(str(self.path)) as store:
            self.assertIsNone(store.downtime("two"))

    def test_downtime_picker_and_disabled_schedule_persist(self):
        self.client.force_login(self.parent)
        def save(**fields):
            return self.client.post(reverse("adjust", args=[self.child.pk]), {
                "action": "downtime", "operation": uuid.uuid4(), **fields},
                HTTP_X_ZEITFARM_FRAGMENT="1")
        # A legacy, non-grid setting must not silently round.
        self.assertTrue(save(enabled="on", start="21:03", end="07:10").json()["ok"])
        response = self.client.get(reverse("dashboard"))
        fields = response.context["cards"][0]["downtime_fields"]
        self.assertEqual([n for n, _ in fields[0]["minutes"]], [0, 3, *range(5, 60, 5)])
        self.assertEqual([n for n, _ in fields[1]["minutes"]], list(range(0, 60, 5)))
        self.assertContains(response, 'name="start_minute"')
        self.assertContains(response, 'value="3" selected')
        self.assertTrue(save(start_hour=21, start_minute=3, end_hour=7, end_minute=10).json()["ok"])
        state = self.state()
        self.assertFalse(state["downtime_enabled"])
        self.assertEqual((state["downtime_start"], state["downtime_end"]), ("21:03", "07:10"))
        self.assertTrue(save(start_hour=21, start_minute=5, end_hour=7, end_minute=15).json()["ok"])
        self.assertTrue(save(enabled="on", start_hour=21, start_minute=5,
                             end_hour=7, end_minute=15).json()["ok"])
        state = self.state()
        self.assertTrue(state["downtime_enabled"])
        self.assertEqual((state["downtime_start"], state["downtime_end"]), ("21:05", "07:15"))
        self.assertFalse(save(enabled="on", start_hour=24, start_minute=5,
                              end_hour=7, end_minute=15).json()["ok"])

    def test_daily_refill_summary_shows_configured_minutes(self):
        self.client.force_login(self.parent)
        self.assertContains(self.client.get(reverse("dashboard")), "Daily refill (0 min)")
        response = self.client.post(reverse("adjust", args=[self.child.pk]), {
            "action": "refill", "operation": uuid.uuid4(), "refill_minutes": 75},
            HTTP_X_ZEITFARM_FRAGMENT="1")
        self.assertTrue(response.json()["ok"])
        self.assertIn("Daily refill (75 min)", response.json()["html"])
        self.assertContains(self.client.get(reverse("dashboard")), "Daily refill (75 min)")

    def test_child_history_has_pages_and_overview_remains_short(self):
        self.client.force_login(self.parent)
        with Store(str(self.path)) as store:
            for i in range(35):
                store.credit(f"booking/{i}", "one", 300, "test", "2026-12-01T10:00:00Z")
            store.credit("other", "two", 300, "other booking", "2026-12-01T10:00:00Z")
        url = reverse("child_history", args=[self.child.pk])
        first = self.client.get(url)
        second = self.client.get(url, {"page": 2})
        self.assertContains(first, "Older entries")
        self.assertContains(first, "20 entries per page")
        self.assertContains(second, "Newer entries")
        self.assertNotContains(second, "Older entries")
        entries1 = first.context["cards"][0]["state"]["entries"]
        entries2 = second.context["cards"][0]["state"]["entries"]
        self.assertEqual(len(entries1), 20)
        self.assertEqual(len(entries2), 15)
        self.assertEqual(len({entry["operation_id"] for entry in entries1 + entries2}), 35)
        self.assertNotContains(first, "other booking")
        self.assertNotContains(second, "other booking")
        overview = self.client.get(reverse("history"))
        self.assertEqual(len(overview.context["cards"][0]["state"]["entries"]), 10)
        self.assertContains(overview, "Full history")
        self.assertEqual(self.client.get(url, {"page": 0}).status_code, 404)
        self.assertEqual(self.client.get(url, {"page": "bad"}).status_code, 404)

    def test_history_identifies_accessible_child(self):
        from unittest.mock import patch
        from django.utils import timezone
        self.client.force_login(self.parent)
        state = {"entries": [{"reason": "usage correction", "seconds": 60,
                              "recorded_at": timezone.now()}]}
        with patch("portal.views.ledger.snapshot", return_value=state):
            response = self.client.get(reverse("history"))
        self.assertContains(response, self.child.name + " ·")
        self.assertNotContains(response, self.other.name)

    def test_child_history_loads_only_selected_child(self):
        from unittest.mock import patch
        from django.utils import timezone
        sibling = ChildAccount.objects.create(family=self.child.family,
                                              name="Selected sibling", ledger_child_id="sibling")
        self.client.force_login(self.parent)
        state = {"entries": [{"reason": "Selected booking", "seconds": 300,
                              "recorded_at": timezone.now()}],
                 "left_seconds": 5100}
        with patch("portal.views.ledger.snapshot", return_value=state) as snapshot:
            response = self.client.get(reverse("child_history", args=[sibling.pk]))
            self.assertContains(response, sibling.name)
            self.assertContains(response, "Selected booking")
            self.assertNotContains(response, self.child.name)
            self.assertNotContains(response, self.other.name)
            snapshot.assert_called_once_with("sibling", history_offset=0)
            snapshot.reset_mock()
            self.assertEqual(self.client.get(reverse("child_history", args=[self.other.pk])).status_code, 404)
            snapshot.assert_not_called()
        with patch("portal.views.ledger.snapshot", return_value=state):
            response = self.client.get(reverse("dashboard"))
            self.assertContains(response, reverse("child_history", args=[sibling.pk]))
            self.assertContains(response, reverse("child_history", args=[self.child.pk]))
            response = self.client.get(reverse("history"))
            self.assertContains(response, sibling.name)
            self.assertContains(response, self.child.name)

    def test_child_history_requires_login(self):
        response = self.client.get(reverse("child_history", args=[self.child.pk]))
        self.assertEqual(response.status_code, 302)

    def balance(self, child="one"):
        with Store(str(self.path)) as store:
            return store.balance(child).credited

    def post_credit(self, child, operation, minutes=15):
        return self.client.post(reverse("credit", args=[child.pk]),
                                {"operation": operation, "minutes": minutes})

    def test_anonymous_cannot_read_or_credit(self):
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 302)
        self.assertEqual(self.post_credit(self.child, uuid.uuid4()).status_code, 302)
        self.assertEqual(self.balance(), 0)

    def test_parent_sees_only_own_family(self):
        self.client.force_login(self.parent)
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "First child")
        self.assertNotContains(response, "Other child")
        self.assertEqual(self.post_credit(self.other, uuid.uuid4()).status_code, 404)
        self.assertEqual(self.balance("two"), 0)

    def test_dashboard_shows_only_own_devices_and_history(self):
        with Store(str(self.path)) as store:
            store.add_device("d1", "laptop", "My laptop")
            store.add_device("d2", "other-laptop", "Other laptop")
            store.authorise("a1", "laptop", "one")
            store.authorise("a2", "other-laptop", "two")
            store.credit("g1", "one", 5400, "My grant", "2026-12-08T12:00:00Z")
            store.credit("g2", "two", 3600, "Other grant", "2026-12-08T12:00:00Z")
        self.client.force_login(self.parent)
        response = self.client.get(reverse("devices"))
        self.assertContains(response, "My laptop")
        self.assertNotContains(response, "Other laptop")
        response = self.client.get(reverse("history"))
        self.assertContains(response, "My grant")
        self.assertNotContains(response, "Other grant")
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.context["cards"][0]["state"]["hours"], 1)
        self.assertEqual(response.context["cards"][0]["state"]["minutes"], 30)

    def test_retry_credits_once_and_conflict_does_not_change_balance(self):
        self.client.force_login(self.parent)
        op = uuid.uuid4()
        self.post_credit(self.child, op)
        self.post_credit(self.child, op)
        self.post_credit(self.child, op, 30)
        self.assertEqual(self.balance(), 900)

    def test_booking_names_are_immutable_and_shared_with_family(self):
        from .models import BookingActor
        self.parent.first_name = "Alex"
        self.parent.save(update_fields=["first_name"])
        other = get_user_model().objects.create_user(username="second", first_name="Sam")
        member = ParentMembership.objects.create(family=self.child.family, user=other, manage_members=False)
        self.client.force_login(self.parent)
        operation = uuid.uuid4()
        self.action("+15", operation)
        self.parent.first_name = "Renamed"
        self.parent.save(update_fields=["first_name"])
        self.action("+15", operation)
        self.client.force_login(other)
        self.action("-5")
        self.action("pause")
        self.action("resume")
        self.assertEqual(BookingActor.objects.filter(child=self.child).count(), 4)
        self.assertEqual(self.state()["left_seconds"], 600)
        page = self.client.get(reverse("child_history", args=[self.child.pk]))
        history = page.context["cards"][0]["state"]["entries"]
        self.assertEqual({e["reason"]: e["parent_name"] for e in history},
                         {"parent web grant": "Alex", "parent web debit": "Sam",
                          "pause": "Sam", "resume": "Sam"})
        self.assertContains(page, "Alex")
        self.assertContains(page, "Sam")
        member.delete()
        self.assertEqual(self.client.get(reverse("child_history", args=[self.child.pk])).status_code, 404)
        self.client.force_login(self.parent)
        self.assertContains(self.client.get(reverse("history")), "Sam")

    def test_unconfirmed_or_legacy_bookings_are_not_falsely_attributed(self):
        from unittest.mock import patch
        from .ledger import AuthorityUnavailable
        from .models import BookingActor
        self.client.force_login(self.parent)
        op = uuid.uuid4()
        with patch("portal.ledger.adjust", side_effect=AuthorityUnavailable("timeout")):
            self.action("+5", op)
        self.assertEqual(BookingActor.objects.count(), 1)
        self.assertEqual(self.state()["entries"], [])
        with Store(str(self.path)) as store:
            store.credit("legacy", "one", 300, "parent web grant", "2026-12-08T12:00:00Z")
        page = self.client.get(reverse("history"))
        history = page.context["cards"][0]["state"]["entries"]
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["parent_name"], "")
        self.action("+5", op)
        page = self.client.get(reverse("history"))
        history = page.context["cards"][0]["state"]["entries"]
        self.assertEqual(len(history), 2)
        self.assertEqual({e["parent_name"] for e in history}, {"", "parent"})

    def test_live_state_is_read_only_scoped_and_uncached(self):
        url = reverse("account_state", args=[self.child.pk])
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.parent)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertIn('data-left="0"', response.json()["html"])
        self.assertIn('data-available="0"', response.json()["html"])
        self.assertNotIn("Other child", response.json()["html"])
        self.assertEqual(self.client.get(reverse("account_state", args=[self.other.pk])).status_code, 404)
        self.assertEqual(self.client.post(url).status_code, 405)
        self.assertEqual(self.balance(), 0)
        from unittest.mock import patch
        from screentime.store import StoreError
        with patch("portal.ledger.snapshot", side_effect=StoreError("unavailable")):
            self.assertEqual(self.client.get(url).status_code, 503)

    def test_invalid_duration_and_get_do_not_credit(self):
        self.client.force_login(self.parent)
        self.post_credit(self.child, uuid.uuid4(), -15)
        self.assertEqual(self.client.get(reverse("credit", args=[self.child.pk])).status_code, 405)
        self.assertEqual(self.balance(), 0)

    def action(self, action, operation=None, child=None, **extra):
        if action == "pause":
            extra.setdefault("confirmed_pause", "1")
        return self.client.post(reverse("adjust", args=[(child or self.child).pk]),
                                {"operation": operation or uuid.uuid4(), "action": action, **extra})

    def test_unlimited_mode_preserves_balance_and_is_family_scoped(self):
        self.client.force_login(self.parent)
        self.action("+15")
        self.action("unlimited")
        self.assertTrue(self.state()["unlimited"])
        self.assertEqual(self.state()["left_seconds"], 900)
        page = self.client.get(reverse("dashboard"))
        self.assertContains(page, 'value="limited"')
        self.assertContains(page, "Unlimited")
        self.assertEqual(self.action("unlimited", child=self.other).status_code, 404)
        self.action("pause")
        self.assertTrue(self.state()["blocked"])
        self.assertTrue(self.state()["unlimited"])
        self.action("resume")
        self.action("limited")
        self.assertFalse(self.state()["unlimited"])
        self.assertEqual(self.state()["left_seconds"], 900)

    def state(self):
        from .ledger import snapshot
        return snapshot("one")

    def test_batch_books_one_net_change_and_retries_once(self):
        self.client.force_login(self.parent)
        op = uuid.uuid4()
        self.action("book", op, minutes=85)
        self.action("book", op, minutes=85)
        self.action("book", op, minutes=90)
        self.assertEqual(self.state()["left_seconds"], 5100)
        self.assertEqual(len(self.state()["entries"]), 1)
        self.action("book", minutes=-35)
        self.assertEqual(self.state()["left_seconds"], 3000)
        for minutes in (0, 7, 1445, -1445, "invalid"):
            self.action("book", minutes=minutes)
        self.assertEqual(self.state()["left_seconds"], 3000)
        self.assertEqual(self.action("book", child=self.other, minutes=85).status_code, 404)

    def test_debit_clamps_and_retries_do_not_repeat(self):
        self.client.force_login(self.parent)
        self.action("+15")
        op = uuid.uuid4()
        self.action("-5", op)
        self.action("-5", op)
        self.action("+5", op)
        self.assertEqual(self.state()["left_seconds"], 600)
        self.action("-30")
        self.action("-30")
        self.assertEqual(self.state()["left_seconds"], 0)
        self.assertEqual(sorted(e["seconds"] for e in self.state()["entries"] if e["seconds"] < 0),
                         [-600, -300])

    def test_pause_requires_explicit_confirmation(self):
        self.client.force_login(self.parent)
        self.action("+15")
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "data-pause-confirm")
        self.assertContains(response, 'name="confirmed_pause" value="1"')
        self.assertContains(response, "Pause now")
        for action in ("pause30", "pause60", "pause300"):
            self.assertContains(response, f'value="{action}"')
        url = reverse("adjust", args=[self.child.pk])
        response = self.client.post(url, {"action": "pause", "operation": uuid.uuid4()},
                                    HTTP_X_ZEITFARM_FRAGMENT="1")
        self.assertFalse(response.json()["ok"])
        self.assertFalse(self.state()["blocked"])
        self.assertEqual(self.state()["left_seconds"], 900)
        self.action("pause")
        self.assertTrue(self.state()["blocked"])
        self.assertEqual(self.state()["left_seconds"], 900)
        self.action("resume")
        self.assertFalse(self.state()["blocked"])

    def test_planned_pause_and_cancel(self):
        self.client.force_login(self.parent)
        self.action("+15")
        self.action("pause300", confirmed_pause="1")
        self.assertIn(self.state()["pause_seconds"], (299, 300))
        self.assertContains(self.client.get(reverse("dashboard")), "data-pause-left")
        self.action("cancel")
        self.assertIsNone(self.state()["pause_seconds"])
        self.assertFalse(self.state()["blocked"])

    def test_pause_resume_independent_of_credit(self):
        self.client.force_login(self.parent)
        self.action("+15")
        self.action("pause")
        self.assertTrue(self.state()["blocked"])
        self.assertEqual(self.state()["left_seconds"], 900)
        self.action("+5")
        self.action("-5")
        self.assertTrue(self.state()["blocked"])
        self.action("resume")
        self.assertFalse(self.state()["blocked"])
        self.assertEqual(self.state()["left_seconds"], 900)
        self.assertTrue({"pause", "resume"}.issubset({e["reason"] for e in self.state()["entries"]}))

    def test_reset_requires_confirmation_and_preserves_history_and_pause(self):
        self.client.force_login(self.parent)
        self.action("+15")
        self.action("pause")
        self.action("reset")
        self.action("reset", expected=600)
        self.assertEqual(self.state()["left_seconds"], 900)
        response = self.client.get(reverse("confirm_reset", args=[self.child.pk]))
        self.assertContains(response, "Confirm reset")
        op = uuid.uuid4()
        self.action("reset", op, expected=900)
        self.action("+5")
        self.action("reset", op, expected=900)
        self.assertEqual(self.state()["left_seconds"], 300)
        self.assertTrue(self.state()["blocked"])
        self.assertEqual(sum(e["reason"] == "parent web reset" for e in self.state()["entries"]), 1)

    def test_live_authority_controls_available_and_pending_status(self):
        from unittest.mock import patch
        self.client.force_login(self.parent)
        state = self.state()
        state.update(live_controls=True, has_open_leases=True, left_seconds=600,
                     available_seconds=0, lease_remaining_ms=[600000])
        with patch("portal.ledger.snapshot", return_value=state):
            html = self.client.get(reverse("account_state", args=[self.child.pk])).json()["html"]
            self.assertIn('data-live-controls="1"', html)
            self.assertIn('data-adjustment-pending="0"', html)
            self.assertNotIn('value="pause" disabled', html)
            self.assertIn('data-step="-5"', html)
            state.update(pending_action="pause", blocked=True)
            html = self.client.get(reverse("account_state", args=[self.child.pk])).json()["html"]
            self.assertIn('data-adjustment-pending="1"', html)
            self.assertIn('value="resume" disabled', html)
            self.assertIn('Waiting for outstanding reservations', html)

    def test_permission_status_and_action_are_separate_from_credit(self):
        self.client.force_login(self.parent)
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "Usage allowed")
        self.assertContains(response, 'value="pause"')
        html = response.content.decode()
        self.assertLess(html.index('data-step="-5"'), html.index('value="pause"'))
        self.action("pause")
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "Usage suspended")
        self.assertContains(response, 'value="resume"')

    def test_last_unused_time_correction_is_visible_on_card_and_history(self):
        from datetime import datetime, timezone
        from unittest.mock import patch
        self.client.force_login(self.parent)
        state = self.state()
        state["entries"] = [
            {"reason": "parent web grant", "seconds": 300,
             "recorded_at": datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)},
            {"reason": "usage correction", "seconds": 1116,
             "recorded_at": datetime(2026, 12, 10, 8, 15, tzinfo=timezone.utc)},
        ]
        with patch("portal.ledger.snapshot", return_value=state):
            response = self.client.get(reverse("account_state", args=[self.child.pk]))
            self.assertIn("Unused time restored: +18 min 36 s", response.json()["html"])
            self.assertContains(self.client.get(reverse("history")), "Unused time restored")
        self.assertContains(self.client.get(reverse("dashboard")), 'data-usage-note role="status" aria-live="polite" hidden')

    def test_open_leases_are_not_revoked_or_released_by_demo_controls(self):
        from screentime.clock import sample
        from .ledger import OpenReservations, adjust
        self.client.force_login(self.parent)
        self.action("+30")
        now = sample().boottime
        with Store(str(self.path)) as store:
            store.add_device("d1", "laptop", "My laptop")
            store.authorise("a1", "laptop", "one")
            store.grant_lease("l1", "lease1", "one", "laptop", "session",
                              900, now + 900, "2026-12-09T10:00:00Z",
                              opened_boottime=now)
        for action in ("-5", "reset", "pause", "resume"):
            with self.assertRaises(OpenReservations):
                adjust("one", str(uuid.uuid4()), action,
                       expected=1800 if action == "reset" else None)
        with Store(str(self.path)) as store:
            self.assertEqual(store.balance("one").balance, 1800)
            self.assertEqual(store.balance("one").reserved, 900)
            self.assertFalse(store.is_blocked("one"))
            self.assertEqual(len(store.open_leases("one")), 1)
        self.action("+5")
        with Store(str(self.path)) as store:
            self.assertEqual(store.balance("one").balance, 2100)
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "An open reservation prevents deductions")

    def test_pause_retry_cannot_reapply_after_resume(self):
        self.client.force_login(self.parent)
        op = uuid.uuid4()
        self.action("pause", op)
        self.action("resume")
        self.action("pause", op)
        self.assertFalse(self.state()["blocked"])

    def test_new_actions_are_scoped_and_post_only(self):
        self.client.force_login(self.parent)
        for action in ("+5", "-30", "reset", "pause", "resume"):
            self.assertEqual(self.action(action, child=self.other, expected=0).status_code, 404)
        self.assertEqual(self.client.get(reverse("confirm_reset", args=[self.other.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("adjust", args=[self.child.pk])).status_code, 405)

    def test_csrf_required(self):
        from django.test import Client
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.parent)
        response = client.post(reverse("credit", args=[self.child.pk]),
                               {"operation": uuid.uuid4(), "minutes": 15})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.balance(), 0)
        self.assertEqual(client.post(reverse("adjust", args=[self.child.pk]),
                                     {"action": "pause", "operation": uuid.uuid4()}).status_code, 403)

    def test_fragment_booking_returns_only_updated_account(self):
        self.client.force_login(self.parent)
        url = reverse("adjust", args=[self.child.pk])
        data = {"action": "+5", "operation": uuid.uuid4()}
        response = self.client.post(url, data, HTTP_X_ZEITFARM_FRAGMENT="1")
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertTrue(result["ok"])
        self.assertIn("5 min", result["html"])
        self.assertNotIn("<html", result["html"])
        self.assertNotIn("Other child", result["html"])
        self.assertNotIn(str(data["operation"]), result["html"])
        self.client.post(url, data, HTTP_X_ZEITFARM_FRAGMENT="1")
        self.assertEqual(self.state()["left_seconds"], 300)

    def test_fragment_rejection_is_explicit(self):
        self.client.force_login(self.parent)
        url = reverse("adjust", args=[self.child.pk])
        response = self.client.post(url, {"action": "reset", "operation": uuid.uuid4()},
                                    HTTP_X_ZEITFARM_FRAGMENT="1")
        self.assertFalse(response.json()["ok"])
        self.assertEqual(self.state()["left_seconds"], 0)

    def test_language_is_saved_per_account(self):
        from .models import ParentPreference
        self.client.force_login(self.parent)
        self.assertContains(self.client.get(reverse("dashboard")), "Choose your language")
        response = self.client.post(reverse("preferences"), {"language": "de"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ParentPreference.objects.get(user=self.parent).language, "de")
        response = self.client.get(reverse("dashboard"), HTTP_ACCEPT_LANGUAGE="en")
        self.assertContains(response, "Familienübersicht")
        self.assertNotContains(response, "Sprache wählen")
        self.client.post(reverse("preferences"), {"language": "en"})
        self.assertContains(self.client.get(reverse("dashboard"), HTTP_ACCEPT_LANGUAGE="de"), "Family overview")

    def test_family_add_child_provisions_zero_and_retries(self):
        self.client.force_login(self.parent)
        url = reverse("create_child", args=[self.child.family_id])
        data = {"name": "New child", "operation": uuid.uuid4()}
        self.client.post(url, data)
        self.client.post(url, data)
        child = ChildAccount.objects.get(name="New child")
        from .ledger import snapshot
        self.assertEqual(snapshot(child.ledger_child_id)["left_seconds"], 0)
        self.assertEqual(ChildAccount.objects.filter(name="New child").count(), 1)
        self.assertContains(self.client.get(reverse("families")), "New child")

    def test_missing_ledger_can_be_repaired_without_reset(self):
        from . import ledger
        child = ChildAccount.objects.create(family=self.child.family, name="Missing",
                                            ledger_child_id="missing")
        self.client.force_login(self.parent)
        url = reverse("repair_child", args=[child.pk])
        self.assertContains(self.client.get(reverse("families")), "Time account not created yet.")
        self.client.post(url)
        ledger.adjust("missing", "web/test", "+15")
        self.client.post(url)
        self.assertEqual(ledger.snapshot("missing")["left_seconds"], 900)

    def test_family_membership_required(self):
        self.client.force_login(self.parent)
        for route, pk in (("rename_family", self.other.family_id),
                          ("create_child", self.other.family_id),
                          ("rename_child", self.other.pk), ("repair_child", self.other.pk)):
            self.assertEqual(self.client.post(reverse(route, args=[pk]),
                             {"name": "Changed", "operation": uuid.uuid4()}).status_code, 404)
        self.assertNotContains(self.client.get(reverse("families")), "Other child")

    def test_new_family_created_once(self):
        user = get_user_model().objects.create_user(username="new")
        self.client.force_login(user)
        for _ in range(2):
            self.client.post(reverse("create_family"), {"name": "New family"})
        self.assertEqual(ParentMembership.objects.filter(user=user).count(), 1)

    def test_remote_timeout_preserves_operation_for_browser_retry(self):
        from unittest.mock import patch
        from .ledger import AuthorityUnavailable
        self.client.force_login(self.parent)
        with patch("portal.ledger.adjust", side_effect=AuthorityUnavailable("timeout")):
            response = self.client.post(reverse("adjust", args=[self.child.pk]),
                         {"action": "+5", "operation": uuid.uuid4()}, HTTP_X_ZEITFARM_FRAGMENT="1")
        self.assertEqual(response.status_code, 503)

    def test_mqtt_mode_never_uses_local_store(self):
        from unittest.mock import patch
        from . import ledger
        with self.settings(SCREENTIME_AUTHORITY="mqtt", SCREENTIME_WEB_BROKER={}):
            with patch("portal.ledger.open_ledger") as local:
                with patch("portal.ledger.web_rpc.call", side_effect=ledger.AuthorityUnavailable("timeout")):
                    with self.assertRaises(ledger.AuthorityUnavailable):
                        ledger.snapshot("one")
                local.assert_not_called()

    def test_german_catalog(self):
        self.client.force_login(self.parent)
        response = self.client.get(reverse("dashboard"), HTTP_ACCEPT_LANGUAGE="de")
        self.assertContains(response, "Familienübersicht")
        self.assertContains(response, "Zeit gutschreiben")
        self.assertContains(response, "Pausieren")


class ManagementHelpTests(TestCase):
    """An installed, unconfigured package must be able to explain itself."""

    def run_manage(self, *args, config=""):
        import os
        import subprocess
        import sys

        env = os.environ.copy()
        env.pop("SCREENTIME_WEB_SECRET", None)
        env.pop("DJANGO_SETTINGS_MODULE", None)
        env["SCREENTIME_WEB_CONFIG"] = config
        manage = Path(__file__).resolve().parents[1] / "manage.py"
        return subprocess.run(
            [sys.executable, str(manage), *args],
            env=env, capture_output=True, text=True, timeout=30,
        )

    def test_help_before_configuration(self):
        for args in (("--help",), ("-h",), ("help",), ("help", "seed_demo"), ("--version",)):
            with self.subTest(args=args):
                result = self.run_manage(*args)
                self.assertEqual(result.returncode, 0, result.stderr)
                if args != ("--version",):
                    self.assertIn("seed_demo", result.stdout)

    def test_help_does_not_read_config_file(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.run_manage("--help", config=directory + "/missing")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("seed_demo", result.stdout)

    def test_real_command_still_requires_secret(self):
        result = self.run_manage("check")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SCREENTIME_WEB_SECRET", result.stderr)


class ProxySettingsTests(TestCase):
    def read_settings(self, hosts, https, trust="0"):
        import os
        import subprocess
        import sys

        env = os.environ.copy()
        env.update(SCREENTIME_WEB_SECRET="test-only",
                   SCREENTIME_WEB_ALLOWED_HOSTS=hosts,
                   SCREENTIME_WEB_HTTPS=https, SCREENTIME_WEB_TRUST_PROXY=trust,
                   SCREENTIME_WEB_CONFIG="")
        return subprocess.run(
            [sys.executable, "-c",
             "from screentime_web import settings as s; "
             "print(s.ALLOWED_HOSTS); "
             "print(getattr(s, 'SECURE_PROXY_SSL_HEADER', None)); "
             "print(getattr(s, 'SESSION_COOKIE_SECURE', False)); "
             "print(getattr(s, 'CSRF_COOKIE_SECURE', False))"],
            cwd=Path(__file__).resolve().parents[1],
            env=env, capture_output=True, text=True, timeout=30,
        )

    def test_https_is_explicit(self):
        result = self.read_settings("time.example.org", "1", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), [
            "['time.example.org']", "('HTTP_X_FORWARDED_PROTO', 'https')",
            "True", "True",
        ])
        result = self.read_settings("localhost", "0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), [
            "['localhost']", "None", "False", "False",
        ])

    def test_direct_apache_tls_does_not_trust_forwarded_proto(self):
        result = self.read_settings("time.example.org", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), [
            "['time.example.org']", "None", "True", "True",
        ])

    def test_invalid_host_configuration_is_rejected(self):
        for hosts in ("*", ".example.org", ""):
            with self.subTest(hosts=hosts):
                result = self.read_settings(hosts, "1")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("SCREENTIME_WEB_ALLOWED_HOSTS", result.stderr)


class FileSettingsTests(TestCase):
    def test_toml_and_environment_override(self):
        from unittest.mock import patch
        from screentime_web.configuration import load
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.toml"
            path.write_text('SECRET = "file-secret"\nHTTPS = "1"\n')
            with patch.dict("os.environ", {"SCREENTIME_WEB_CONFIG": str(path),
                                           "SCREENTIME_WEB_SECRET": "env-secret"}, clear=True):
                values = load()
                self.assertEqual(values["SECRET"], "env-secret")
                self.assertEqual(values["HTTPS"], "1")

    def test_explicit_missing_file_fails(self):
        from unittest.mock import patch
        from screentime_web.configuration import load
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict("os.environ", {"SCREENTIME_WEB_CONFIG": directory + "/missing"}, clear=True):
                with self.assertRaises(RuntimeError):
                    load()


class DeviceEnrollmentTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username="family-parent")
        self.family = Family.objects.create(name="Our family")
        self.other_family = Family.objects.create(name="Other family")
        ParentMembership.objects.create(user=self.user, family=self.family)
        self.child = ChildAccount.objects.create(family=self.family, name="One", ledger_child_id="one")
        self.sibling = ChildAccount.objects.create(family=self.family, name="Two", ledger_child_id="two")
        self.other = ChildAccount.objects.create(family=self.other_family, name="Other", ledger_child_id="other")
        self.client.force_login(self.user)

    def test_latest_device_report_in_both_views(self):
        from unittest.mock import patch
        from .models import Device, DeviceAccess
        pc = Device.objects.create(family=self.family, name="Desktop", platform="linux")
        DeviceAccess.objects.create(device=pc, child=self.child)
        row = dict(id=pc.ledger_id, contact_day="2026-12-28", client_version="0.8.0")
        with patch("portal.devices._cards", return_value=[
                dict(child=self.child, state={"devices": [row]})]):
            for view in ("child", "device"):
                page = self.client.get(reverse("devices"), {"view": view})
                self.assertContains(page, "0.8.0", count=1)
                self.assertContains(page, "device-report")
                self.assertIsNotNone(row["report"]["day"])

    def test_device_views_distinguish_installations_and_group_siblings(self):
        from .models import Device, DeviceAccess
        pc = Device.objects.create(family=self.family, name="Desktop", platform="linux")
        win = Device.objects.create(family=self.family, name="Desktop", platform="windows")
        for device, child in [(pc, self.child), (win, self.child), (pc, self.sibling)]:
            DeviceAccess.objects.create(device=device, child=child)
        url = reverse("devices")
        page = self.client.get(url)
        self.assertNotContains(page, "<h2>Our family</h2>")
        self.assertContains(page, "Desktop · Linux", count=1)
        self.assertContains(page, "Desktop · Windows", count=1)
        page = self.client.get(url, {"view": "child"})
        self.assertContains(page, "Desktop · Linux", count=2)
        self.assertContains(page, "Desktop · Windows", count=1)
        self.assertContains(page, f"#device-{win.pk}")
        self.assertContains(page, "<h3>One</h3>")
        self.assertContains(page, "<h3>Two</h3>")
        ParentMembership.objects.create(user=self.user, family=self.other_family)
        self.assertContains(self.client.get(url), "<h2>Our family</h2>")

    def test_rename_device_preserves_pairing(self):
        from .models import Device, DeviceAccess
        device = Device.objects.create(family=self.family, name="PC")
        access = DeviceAccess.objects.create(device=device, child=self.child, code_hash="pending")
        identifier = device.ledger_id
        url = reverse("rename_device", args=[device.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        for name in ("  ", "x" * 101):
            self.client.post(url, {"name": name})
            device.refresh_from_db()
            self.assertEqual(device.name, "PC")
        response = self.client.post(url, {"name": "  Küche & Büro  ", "platform": "macos"})
        self.assertRedirects(response, reverse("devices"), fetch_redirect_response=False)
        device.refresh_from_db()
        self.assertEqual(device.name, "Küche & Büro")
        self.assertEqual(device.platform, "macos")
        self.assertEqual(device.ledger_id, identifier)
        access.refresh_from_db()
        self.assertEqual(access.code_hash, "pending")
        page = self.client.get(reverse("devices"))
        self.assertContains(page, url)
        self.assertContains(page, 'value="Küche &amp; Büro"')

    def test_rename_rejects_foreign_and_retired_devices(self):
        from .models import Device
        for family, retired in ((self.other_family, False), (self.family, True)):
            device = Device.objects.create(family=family, name="PC", retired=retired)
            url = reverse("rename_device", args=[device.pk])
            self.assertEqual(self.client.post(url, {"name": "New"}).status_code, 404)
            device.refresh_from_db()
            self.assertEqual(device.name, "PC")

    def test_delete_unclaimed_device_and_reject_cross_family(self):
        from .models import Device, DeviceAccess
        device = Device.objects.create(family=self.family, name="Unused PC")
        access = DeviceAccess.objects.create(device=device, child=self.child, code_hash="unused")
        other = Device.objects.create(family=self.other_family, name="Other PC")
        url = reverse("delete_device", args=[device.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(self.client.post(reverse("delete_device", args=[other.pk])).status_code, 404)
        self.client.post(url)
        device.refresh_from_db()
        access.refresh_from_db()
        self.assertTrue(device.retired)
        self.assertTrue(access.revoked)
        self.assertEqual(access.code_hash, "")
        self.assertEqual(self.client.post(reverse("add_device_access", args=[device.pk]), {"child": self.sibling.pk}).status_code, 404)

    def test_delete_requires_confirmed_revocation(self):
        from .models import Device, DeviceAccess
        device = Device.objects.create(family=self.family, name="Claimed PC")
        access = DeviceAccess.objects.create(device=device, child=self.child, csr_hash="claimed")
        url = reverse("delete_device", args=[device.pk])
        self.client.post(url)
        device.refresh_from_db()
        self.assertFalse(device.retired)
        access.revoked = True
        access.revocation_confirmed = True
        access.save()
        self.client.post(url)
        device.refresh_from_db()
        self.assertTrue(device.retired)

    def test_remove_child_revokes_only_its_access_and_retries_failure(self):
        from unittest.mock import patch
        from .models import Device, DeviceAccess
        from screentime.store import StoreError
        device = Device.objects.create(family=self.family, name="PC")
        access = DeviceAccess.objects.create(device=device, child=self.child, csr_hash="claimed")
        other = DeviceAccess.objects.create(device=device, child=self.sibling)
        url = reverse("delete_child", args=[self.child.pk])
        self.assertEqual(self.client.post(reverse("delete_child", args=[self.other.pk]), {"confirm": "yes"}).status_code, 404)
        with self.settings(SCREENTIME_PAIR_SOCKET="/run/test.sock"), patch("portal.families.ledger.retire_child", return_value={"retired": True}), patch("portal.devices.revoke_certificate", side_effect=StoreError("unavailable")):
            self.client.post(url, {"confirm": "yes"})
        self.child.refresh_from_db()
        access.refresh_from_db()
        self.assertTrue(self.child.retiring)
        self.assertFalse(self.child.retired)
        self.assertTrue(access.revoked)
        with self.settings(SCREENTIME_PAIR_SOCKET="/run/test.sock"), patch("portal.families.ledger.retire_child", return_value={"retired": True}), patch("portal.devices.revoke_certificate") as revoke:
            self.client.post(url, {"confirm": "yes"})
            revoke.assert_called_once()
        self.child.refresh_from_db()
        other.refresh_from_db()
        self.assertTrue(self.child.retired)
        self.assertFalse(other.revoked)
        self.assertEqual(self.client.post(reverse("add_device_access", args=[device.pk]), {"child": self.child.pk}).status_code, 404)
        self.assertEqual(self.client.get(reverse("child_history", args=[self.child.pk])).status_code, 404)

    def test_device_is_family_scoped_and_shared(self):
        from .models import Device, DeviceAccess
        url = reverse("create_device", args=[self.family.pk])
        self.client.post(url, {"name": "PC", "operation": uuid.uuid4(), "children": [self.other.pk]})
        self.assertEqual(Device.objects.count(), 0)
        data = {"name": "PC", "operation": uuid.uuid4(), "children": [self.child.pk, self.sibling.pk]}
        self.client.post(url, data)
        self.client.post(url, data)
        self.assertEqual(Device.objects.count(), 1)
        self.assertEqual(DeviceAccess.objects.count(), 2)
        self.assertEqual(self.client.post(reverse("create_device", args=[self.other_family.pk]), data).status_code, 404)

    def test_token_binds_to_one_csr_and_revocation(self):
        from unittest.mock import patch
        from .models import Device, DeviceAccess
        device = Device.objects.create(family=self.family, name="Shared PC")
        access = DeviceAccess.objects.create(device=device, child=self.child)
        with self.settings(SCREENTIME_AUTHORITY="mqtt", SCREENTIME_PAIR_SOCKET="/run/test.sock",
                           SCREENTIME_WEB_BROKER={"host": "mqtt.example.org", "port": 8883}):
            response = self.client.post(reverse("issue_pair_code", args=[access.pk]))
            self.assertEqual(response.status_code, 200)
            code = response.context["code"]
            access.refresh_from_db()
            self.assertNotEqual(access.code_hash, code)
            def redeem(csr, secure=True):
                return self.client.post(reverse("redeem_pair_code"),
                    {"code": code, "csr": csr}, content_type="application/json", secure=secure)
            with patch("portal.devices.ledger.register_device") as register, \
                 patch("portal.devices.request_certificate", return_value={"certificate": "cert", "ca": "ca"}):
                self.assertEqual(redeem("first", secure=False).status_code, 503)
                register.assert_not_called()
                self.assertEqual(redeem("first").status_code, 200)
                self.assertEqual(redeem("different").status_code, 404)
                self.assertEqual(redeem("first").status_code, 200)
                self.assertEqual(register.call_count, 2)
            with patch("portal.devices.ledger.revoke_device"), patch("portal.devices.revoke_certificate"):
                response = self.client.post(reverse("revoke_device_access", args=[access.pk]),
                                            {"credential": str(access.credential)})
                self.assertEqual(response.status_code, 302)
            access.refresh_from_db()
            self.assertTrue(access.revocation_confirmed)
            self.assertEqual(redeem("first").status_code, 404)
            old_credential = access.credential
            response = self.client.post(reverse("issue_pair_code", args=[access.pk]))
            self.assertEqual(response.status_code, 200)
            access.refresh_from_db()
            self.assertNotEqual(access.credential, old_credential)


class PortalMountTests(TestCase):
    def test_manifest_at_root_and_prefixed_mount(self):
        import json
        from django.urls import get_script_prefix, set_script_prefix
        old = get_script_prefix()
        try:
            for prefix in ("/", "/app/"):
                set_script_prefix(prefix)
                response = self.client.get("/manifest.webmanifest", SCRIPT_NAME=prefix.rstrip("/"))
                self.assertEqual(response.status_code, 200)
                manifest = json.loads(response.content)
                self.assertEqual(manifest["start_url"], prefix)
                self.assertEqual(manifest["scope"], prefix)
        finally:
            set_script_prefix(old)


class ProjectLinksTests(TestCase):
    def test_project_link_on_login(self):
        with self.settings(PROJECT_URL="https://zeitfarm.de/", IMPRINT_URL="", PRIVACY_URL=""):
            response = self.client.get(reverse("login"))
            self.assertContains(response, 'href="https://zeitfarm.de/"')
            self.assertNotContains(response, 'href="https://zeitfarm.de/de/impressum/"')
    def test_operator_legal_links(self):
        with self.settings(PROJECT_URL="https://zeitfarm.de/", IMPRINT_URL="https://example.org/imprint/", PRIVACY_URL="https://example.org/privacy/"):
            response = self.client.get(reverse("login"))
            self.assertContains(response, 'href="https://example.org/imprint/"')
            self.assertContains(response, 'href="https://example.org/privacy/"')


class DeviceInitiatedPairingTests(TestCase):
    def setUp(self):
        from django.test import Client
        from portal.devices import digest
        self.api = Client()
        self.user = get_user_model().objects.create_user(username="qr-parent")
        family = Family.objects.create(name="Our family")
        ParentMembership.objects.create(user=self.user, family=family)
        self.child = ChildAccount.objects.create(family=family, name="Child", ledger_child_id="qr-child")
        other = Family.objects.create(name="Other family")
        self.other = ChildAccount.objects.create(family=other, name="Other child", ledger_child_id="qr-other")
        self.client.force_login(self.user)
        self.token, self.csr = "t" * 43, "test CSR"
        self.data = {"token_hash": digest(self.token), "csr_hash": digest(self.csr),
                     "hostname": "linux-pc", "login": "kid"}
        self.settings_context = self.settings(SCREENTIME_DEVICE_PAIRING=True,
            SCREENTIME_AUTHORITY="mqtt", SCREENTIME_PAIR_SOCKET="/run/test.sock",
            SCREENTIME_WEB_BROKER={"host": "mqtt.example.org", "port": 8883})
        self.settings_context.enable()
        self.addCleanup(self.settings_context.disable)

    def start(self):
        response = self.api.post(reverse("device_pair_start"), self.data,
                                 content_type="application/json", secure=True)
        self.assertEqual(response.status_code, 200)
        return response.json()

    def poll(self, token=None, csr=None):
        return self.api.post(reverse("device_pair_poll"),
            {"code": self.token if token is None else token, "csr": self.csr if csr is None else csr},
            content_type="application/json", secure=True)

    def approval(self, request_id, **kwargs):
        return self.client.post(reverse("pair_approve", args=[request_id]),
            {"action": "approve", "compare": "yes", "child": self.child.pk, **kwargs},
            secure=True)

    def test_platform_mismatch_does_not_bind_existing_device(self):
        from .models import Device
        self.data["platform"] = "macos"
        pair = self.start()
        device = Device.objects.create(family=self.child.family, name="PC", platform="linux")
        page = self.client.get(reverse("pair_approve", args=[pair["id"]]), secure=True)
        self.assertContains(page, "linux-pc · macOS")
        self.approval(pair["id"], device=device.pk, platform="linux")
        self.assertFalse(device.accesses.exists())
        self.approval(pair["id"], platform="windows")
        self.assertEqual(Device.objects.exclude(pk=device.pk).get().platform, "macos")

    def test_manual_platform_for_old_client(self):
        from .models import Device
        self.approval(self.start()["id"], platform="windows")
        self.assertEqual(Device.objects.get().platform, "windows")

    def test_choose_device_name_when_pairing(self):
        from .models import Device
        pair = self.start()
        page = self.client.get(reverse("pair_approve", args=[pair["id"]]), secure=True)
        self.assertContains(page, 'name="device_name" value="linux-pc"')
        self.approval(pair["id"], device_name="x" * 101)
        self.assertFalse(Device.objects.exists())
        self.approval(pair["id"], device_name="  Küche  ")
        self.assertEqual(Device.objects.get().name, "Küche")

    def test_pairing_keeps_existing_name(self):
        from .models import Device
        device = Device.objects.create(family=self.child.family, name="Büro")
        self.approval(self.start()["id"], device=device.pk, device_name="ignored")
        self.assertEqual(Device.objects.get().name, "Büro")
        self.assertTrue(device.accesses.filter(child=self.child).exists())

    def test_feature_gate_and_https(self):
        with self.settings(SCREENTIME_DEVICE_PAIRING=False):
            self.assertEqual(self.api.post(reverse("device_pair_start"), self.data,
                            content_type="application/json", secure=True).status_code, 503)
        self.assertEqual(self.api.post(reverse("device_pair_start"), self.data,
                        content_type="application/json").status_code, 503)

    def test_approval_is_bound_to_one_token_csr_and_access(self):
        from unittest.mock import patch
        from .models import PairRequest, Device, DeviceAccess
        request = self.start()
        self.assertEqual(self.start()["id"], request["id"])
        self.assertEqual(len(request["code"]), 6)
        self.assertNotIn(self.token, str(request))
        url = reverse("pair_approve", args=[request["id"]])
        self.assertEqual(self.api.get(url, secure=True).status_code, 302)
        page = self.client.get(url, secure=True)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page["Referrer-Policy"], "same-origin")
        self.assertEqual(self.poll().status_code, 202)
        self.assertEqual(self.poll().status_code, 429)
        self.assertEqual(self.poll(token="x"*43).status_code, 404)
        self.assertEqual(self.poll(csr="different").status_code, 404)
        self.assertEqual(self.approval(request["id"], child=self.other.pk).status_code, 404)
        self.assertEqual(self.approval(request["id"], compare="").status_code, 302)
        self.assertEqual(Device.objects.count(), 0)
        self.assertEqual(self.approval(request["id"]).status_code, 302)
        self.assertEqual(self.client.get(url, secure=True).status_code, 200)
        self.assertEqual(self.approval(request["id"]).status_code, 404)
        self.assertEqual(Device.objects.count(), 1)
        access = DeviceAccess.objects.get()
        self.assertEqual(access.child, self.child)
        self.assertEqual(access.code_hash, "")
        self.assertEqual(self.api.post(reverse("redeem_pair_code"),
            {"code": self.token, "csr": self.csr}, content_type="application/json", secure=True).status_code, 400)
        with patch("portal.devices.ledger.register_device") as register, patch(
            "portal.devices.request_certificate", return_value={"certificate": "cert", "ca": "ca"}):
            PairRequest.objects.update(last_poll=None)
            first = self.poll()
            self.assertEqual(first.status_code, 200)
            self.assertEqual(first.json()["principal"], access.principal)
            PairRequest.objects.update(last_poll=None)
            second = self.poll()
            self.assertEqual(second.json(), first.json())
            self.assertEqual(register.call_count, 2)
        access.revoked = True
        access.save(update_fields=["revoked"])
        PairRequest.objects.update(last_poll=None)
        self.assertEqual(self.poll().status_code, 404)

    def test_short_code_lookup_decline_and_expiry(self):
        from datetime import timedelta
        from django.utils import timezone
        from .models import PairRequest
        request = self.start()
        find = self.client.post(reverse("pair_find"),
            {"code": request["code"][:3] + " " + request["code"][3:]}, secure=True)
        self.assertEqual(find.status_code, 302)
        self.assertEqual(find["Location"], reverse("pair_approve", args=[request["id"]]))
        self.client.post(reverse("pair_approve", args=[request["id"]]), {"action": "decline"}, secure=True)
        self.assertEqual(self.poll().status_code, 403)
        PairRequest.objects.update(expires_at=timezone.now()-timedelta(seconds=1))
        self.assertEqual(self.poll().status_code, 404)
        response = self.api.post(reverse("device_pair_start"), self.data,
                                 content_type="application/json", secure=True)
        self.assertEqual(response.status_code, 410)

    def test_approval_requires_csrf(self):
        from django.test import Client
        request = self.start()
        browser = Client(enforce_csrf_checks=True)
        browser.force_login(self.user)
        response = browser.post(reverse("pair_approve", args=[request["id"]]),
            {"action": "approve", "compare": "yes", "child": self.child.pk}, secure=True)
        self.assertEqual(response.status_code, 403)

    def test_create_child_during_pairing_keeps_request_and_requires_comparison(self):
        from unittest.mock import patch
        from .models import PairRequest, DeviceAccess
        family = self.child.family
        self.child.delete()
        pair = self.start()
        url = reverse("pair_approve", args=[pair["id"]])
        self.assertContains(self.client.get(url, secure=True), "Add child")
        data = {"action": "create_child", "family": family.pk, "name": "New child"}
        with patch("portal.device_pair.ledger.ensure_child") as ensure:
            response = self.client.post(url, data, secure=True)
            self.assertEqual(response.status_code, 302)
            child = ChildAccount.objects.get(family=family)
            self.assertEqual(child.name, "New child")
            ensure.assert_called_once_with(child.ledger_child_id, child.name)
            self.assertIn("?child=", response["Location"])
            self.client.post(url, data, secure=True)
            self.assertEqual(ChildAccount.objects.filter(family=family).count(), 1)
        self.assertIsNone(PairRequest.objects.get().access_id)
        self.assertEqual(DeviceAccess.objects.count(), 0)
        self.assertEqual(self.approval(pair["id"], child=child.pk).status_code, 302)
        self.assertEqual(DeviceAccess.objects.get().child_id, child.pk)


class ParentAppTests(TestCase):
    def test_public_help_is_available_before_login_in_both_languages(self):
        for language, heading in (("en", "1. First steps"), ("de", "1. Erste Schritte")):
            response = self.client.get(reverse("help"), HTTP_ACCEPT_LANGUAGE=language)
            self.assertContains(response, heading)
            self.assertContains(response, "--start --enforce")
            self.assertContains(response, "Face ID")
            self.assertContains(response, reverse("login"))
            self.assertNotContains(response, 'class="mobile-tabs"')
            self.assertIn("no-store", response.headers["Cache-Control"])

    def test_empty_parent_overview_offers_onboarding_and_mobile_navigation(self):
        from .models import ParentPreference
        parent = get_user_model().objects.create_user(username="new-parent")
        ParentPreference.objects.create(user=parent, language="en")
        self.client.force_login(parent)
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "Welcome to Zeitfarm")
        self.assertContains(response, "Set up my family")
        self.assertContains(response, 'class="mobile-tabs"')
        self.assertContains(response, 'href="/" aria-current="page"')
        self.assertContains(response, reverse("help") + "#install")
        self.assertContains(response, "portal/icon-180.png")

    def test_help_prefers_parent_language(self):
        from .models import ParentPreference
        parent = get_user_model().objects.create_user(username="german-parent")
        ParentPreference.objects.create(user=parent, language="de")
        self.client.force_login(parent)
        response = self.client.get(reverse("help"), HTTP_ACCEPT_LANGUAGE="en")
        self.assertContains(response, "1. Erste Schritte")
        self.assertContains(response, 'class="mobile-tabs"')
        self.assertContains(response, reverse("families"))

    def test_worker_and_manifest_respect_mount_prefix(self):
        import json
        from django.urls import get_script_prefix, set_script_prefix
        old = get_script_prefix()
        try:
            for prefix in ("/", "/app/"):
                set_script_prefix(prefix)
                worker = self.client.get("/service-worker.js", SCRIPT_NAME=prefix.rstrip("/"))
                self.assertEqual(worker.status_code, 200)
                self.assertEqual(worker.headers["Content-Type"], "application/javascript")
                self.assertIn("no-store", worker.headers["Cache-Control"])
                self.assertNotIn("Service-Worker-Allowed", worker.headers)
                self.assertContains(worker, 'href="' + prefix + '"')
                self.assertContains(worker, 'req.method !== "GET"')
                self.assertContains(worker, 'cache: "no-store"')
                self.assertNotContains(worker, "caches.open")
                help_response = self.client.get("/help/", SCRIPT_NAME=prefix.rstrip("/"))
                self.assertContains(help_response, 'data-worker-url="' + prefix + 'service-worker.js"')
                manifest = json.loads(self.client.get("/manifest.webmanifest",
                                      SCRIPT_NAME=prefix.rstrip("/")).content)
                self.assertEqual(manifest["scope"], prefix)
                self.assertEqual(manifest["start_url"], prefix)
                self.assertEqual(manifest["display"], "standalone")
                self.assertTrue(any(icon.get("purpose") == "maskable" for icon in manifest["icons"]))
        finally:
            set_script_prefix(old)

    def test_app_icons_are_valid_pngs_with_expected_dimensions(self):
        import struct
        import zlib
        from django.contrib.staticfiles import finders
        for filename, size in (("icon-180.png", 180), ("icon-192.png", 192),
                               ("icon-512.png", 512), ("icon-maskable.png", 512)):
            path = finders.find("portal/" + filename)
            self.assertIsNotNone(path, filename)
            data = Path(path).read_bytes()
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(struct.unpack(">II", data[16:24]), (size, size))
            pos = 8
            while pos < len(data):
                length = struct.unpack(">I", data[pos:pos+4])[0]
                end = pos + 8 + length
                self.assertEqual(zlib.crc32(data[pos+4:end]),
                                 struct.unpack(">I", data[end:end+4])[0])
                pos = end + 4
            self.assertEqual(pos, len(data))


class PairingDiagnosisTests(TestCase):
    def setUp(self):
        from datetime import timedelta
        from django.utils import timezone
        from .models import PairRequest
        self.parent = get_user_model().objects.create_user(username="diagnosis-parent")
        self.empty = get_user_model().objects.create_user(username="wrong-account")
        self.family = Family.objects.create(name="Private family")
        ParentMembership.objects.create(user=self.parent, family=self.family)
        self.pair = PairRequest.objects.create(hostname="private-host", login="private-login",
            token_hash="a"*64, csr_hash="b"*64, code="123456",
            expires_at=timezone.now()+timedelta(minutes=10))
        override = self.settings(SCREENTIME_DEVICE_PAIRING=True, SCREENTIME_AUTHORITY="mqtt",
                                 SCREENTIME_PAIR_SOCKET="/run/test.sock")
        override.enable()
        self.addCleanup(override.disable)

    def test_wrong_account_gets_explanation_without_request_details(self):
        self.client.force_login(self.empty)
        for url in (reverse("pair_find"), reverse("pair_approve", args=[self.pair.public_id])):
            response = self.client.get(url, secure=True)
            self.assertContains(response, "No family assigned", status_code=403)
            self.assertContains(response, self.empty.username, status_code=403)
            self.assertNotContains(response, self.pair.hostname, status_code=403)
            self.assertNotContains(response, self.pair.code, status_code=403)

    def test_expired_unknown_and_unavailable_pages(self):
        from django.utils import timezone
        self.client.force_login(self.parent)
        url = reverse("pair_approve", args=[self.pair.public_id])
        self.assertContains(self.client.get(url, secure=True), self.pair.hostname)
        self.pair.expires_at = timezone.now()
        self.pair.save(update_fields=["expires_at"])
        self.assertContains(self.client.get(url, secure=True), "Pairing request expired or closed", status_code=410)
        self.assertContains(self.client.get(reverse("pair_approve", args=[uuid.uuid4()]), secure=True),
                            "Pairing request not found", status_code=404)
        with self.settings(SCREENTIME_DEVICE_PAIRING=False):
            self.assertContains(self.client.get(reverse("pair_find"), secure=True),
                                "Computer pairing currently unavailable", status_code=503)

    def test_foreign_approved_request_not_disclosed(self):
        from .models import Device, DeviceAccess
        child = ChildAccount.objects.create(family=self.family, name="Child", ledger_child_id="private-child")
        device = Device.objects.create(family=self.family, name="Private device")
        access = DeviceAccess.objects.create(device=device, child=child)
        self.pair.access, self.pair.credential = access, access.credential
        self.pair.save(update_fields=["access", "credential"])
        other_family = Family.objects.create(name="Other family")
        ParentMembership.objects.create(user=self.empty, family=other_family)
        self.client.force_login(self.empty)
        response = self.client.get(reverse("pair_approve", args=[self.pair.public_id]), secure=True)
        self.assertContains(response, "Pairing request not found", status_code=404)
        self.assertNotContains(response, self.pair.hostname, status_code=404)

    def test_devices_offers_short_code_and_current_username(self):
        self.client.force_login(self.parent)
        page = self.client.get(reverse("devices"), secure=True)
        self.assertContains(page, 'name="code"')
        self.assertContains(page, "Six-digit comparison code")
        self.assertContains(page, self.parent.username)


class PasswordRateTests(TestCase):
    def test_password_limits_cover_both_forms_but_do_not_lock_the_account(self):
        data = {"username": "SomeOne", "password": "invalid"}
        for _ in range(6):
            self.assertEqual(self.client.post(reverse("login"), data).status_code, 200)
        data["username"] = "someone"
        for name in ("login", "admin:login"):
            response = self.client.post(reverse(name), data)
            self.assertEqual(response.status_code, 429)
            self.assertEqual(response["Retry-After"], "60")
        self.assertEqual(self.client.post(reverse("login"), data, REMOTE_ADDR="192.0.2.1").status_code, 200)
