# SPDX-License-Identifier: GPL-3.0-or-later
import logging
import sqlite3
import uuid
from datetime import date, time
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.template.loader import render_to_string
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST, require_http_methods
from screentime.store import StoreError
from screentime.accounts import PAUSE_DELAYS, booking_minutes, MAX_BOOKING_MINUTES, HISTORY_PAGE_SIZE, MAX_HISTORY_OFFSET
from . import ledger
from .models import Device, BookingActor, ChildAccount, ParentPreference

log = logging.getLogger(__name__)
GRANTS = (5, 15, 30)
SECTIONS = ("overview", "history", "devices")


class CreditForm(forms.Form):
    operation = forms.UUIDField()
    minutes = forms.TypedChoiceField(choices=[(m, str(m)) for m in GRANTS], coerce=int)


class DowntimeForm(forms.Form):
    operation = forms.UUIDField()
    enabled = forms.BooleanField(required=False)
    start = forms.TimeField(required=False, input_formats=["%H:%M"])
    end = forms.TimeField(required=False, input_formats=["%H:%M"])
    start_hour = forms.IntegerField(required=False, min_value=0, max_value=23)
    start_minute = forms.IntegerField(required=False, min_value=0, max_value=59)
    end_hour = forms.IntegerField(required=False, min_value=0, max_value=23)
    end_minute = forms.IntegerField(required=False, min_value=0, max_value=59)

    def clean(self):
        data = super().clean()
        for boundary in ("start", "end"):
            hour, minute = data.get(boundary + "_hour"), data.get(boundary + "_minute")
            if hour is not None or minute is not None:
                if hour is None or minute is None:
                    raise forms.ValidationError(_("Choose different start and end times."))
                data[boundary] = time(hour, minute)
        start, end = data.get("start"), data.get("end")
        if data.get("enabled") or start is not None or end is not None:
            if start is None or end is None or start == end or start.second or end.second or start.microsecond or end.microsecond:
                raise forms.ValidationError(_("Choose different start and end times."))
        return data


class AdjustmentForm(forms.Form):
    operation = forms.UUIDField()
    action = forms.CharField(max_length=9)
    minutes = forms.IntegerField(required=False, min_value=-MAX_BOOKING_MINUTES,
                                 max_value=MAX_BOOKING_MINUTES)
    expected = forms.IntegerField(required=False, min_value=0)
    confirmed_pause = forms.BooleanField(required=False)

    def clean(self):
        data = super().clean()
        action = data.get("action")
        minutes = data.pop("minutes", None)
        confirmed_pause = data.pop("confirmed_pause", False)
        if action in ("pause", *PAUSE_DELAYS) and not confirmed_pause:
            raise forms.ValidationError(_("Confirm suspension before locking usage."))
        if action == "book" and minutes is not None:
            action = f"{minutes:+d}"
            data["action"] = action
        if action not in (*PAUSE_DELAYS, "cancel", "reset", "pause", "resume", "unlimited", "limited") and booking_minutes(action) is None:
            raise forms.ValidationError(_("Invalid request. No changes were made."))
        if data.get("action") == "reset" and data.get("expected") is None:
            raise forms.ValidationError(_("Confirm the balance before resetting it."))
        return data


def accessible_children(user):
    return ChildAccount.objects.filter(family__parentmembership__user=user, retired=False, retiring=False)


PARENT_REASONS = frozenset({"parent web grant", "parent web debit", "parent web reset",
                            "pause", "resume", "unlimited", "limited"})


def _attribute_history(child, state):
    # The authority determines whether a booking actually exists. Match by
    # the exact immutable operation ID and child, never timestamp or amount.
    entries = [entry for entry in state.get("entries", [])
               if entry.get("reason") in PARENT_REASONS]
    operations = [entry["operation_id"] for entry in entries
                  if isinstance(entry.get("operation_id"), str)]
    names = dict(BookingActor.objects.filter(child=child, operation__in=operations)
                 .values_list("operation", "display_name"))
    for entry in entries:
        entry["parent_name"] = names.get(entry.get("operation_id"), "")


def _card(child, *, history_offset=None):
    try:
        state = (ledger.snapshot(child.ledger_child_id) if history_offset is None
                 else ledger.snapshot(child.ledger_child_id, history_offset=history_offset))
    except (StoreError, sqlite3.Error, OSError, ValueError):
        log.exception("Unable to read ledger account %s", child.pk)
        state = None
    if state is not None:
        _attribute_history(child, state)
    # The authority already exposes recent append-only correction entries.
    # Do not infer the reason or duration of a pause from the balance delta.
    last_correction = next((entry for entry in state.get("entries", [])
                            if entry["reason"] == "usage correction" and entry["seconds"] > 0),
                           None) if state else None
    fields = []
    if state is not None and "downtime_start" in state and "downtime_end" in state:
        for name in ("start", "end"):
            hour, minute = map(int, state["downtime_" + name].split(":"))
            # A previously configured non-grid minute must remain selectable.
            minutes = sorted(set(range(0, 60, 5)) | {minute})
            fields.append({"name": name, "hour": hour, "minute": minute,
                           "hours": [(n, f"{n:02d}") for n in range(24)],
                           "minutes": [(n, f"{n:02d}") for n in minutes]})
    return {"child": child, "state": state, "operation": uuid.uuid4(),
            "last_correction": last_correction, "downtime_fields": fields}


def _cards(user):
    return [_card(child) for child in accessible_children(user).select_related("family").order_by("family__name", "name")]


@never_cache
@require_GET
def help_page(request):
    return render(request, "portal/help.html")


@never_cache
@require_GET
def service_worker(request):
    # The worker is deliberately served under the portal mount, not /static/.
    # Its default scope is the portal; no Service-Worker-Allowed override.
    return render(request, "portal/service-worker.js",
                  content_type="application/javascript")


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def preferences(request):
    if request.method == "POST":
        language = request.POST.get("language")
        if language not in ("de", "en"):
            messages.error(request, _("Invalid language."))
            return redirect("preferences")
        ParentPreference.objects.update_or_create(user=request.user, defaults={"language": language})
        return redirect("dashboard")
    return render(request, "portal/preferences.html")


@never_cache
@login_required
@require_GET
def dashboard(request, section="overview"):
    if section not in SECTIONS:
        from django.http import Http404
        raise Http404
    return render(request, "portal/dashboard.html", {
        "cards": _cards(request.user), "grants": GRANTS, "section": section,
        "choose_language": section == "overview" and request.parent_language is None,
    })


@never_cache
@login_required
@require_GET
def child_history(request, pk):
    """Page the selected child's entries, scoped to the parent."""
    child = get_object_or_404(accessible_children(request.user).select_related("family"), pk=pk)
    from django.http import Http404
    try:
        page = int(request.GET.get("page", "1"))
        age = int(request.GET.get("day", "0"))
        if not 0 <= age < 30:
            raise Http404
    except (ValueError, TypeError):
        raise Http404
    offset = (page - 1) * HISTORY_PAGE_SIZE
    if not 0 <= offset <= MAX_HISTORY_OFFSET:
        raise Http404
    card = _card(child, history_offset=offset)
    summary = {}
    days = (card["state"] or {}).get("days", [])
    if days:
        names = {d["id"]: d["name"] for d in card["state"]["devices"]}
        for device in Device.objects.filter(family=child.family):
            names[device.ledger_id] = device.name + (" · " + device.get_platform_display() if device.platform else "")
        for i, day in enumerate(days):
            day["age"] = i
            day["date"] = date.fromisoformat(day["date"])
        selected = days[age]
        start = age // 7 * 7
        week = days[start:start+7]
        summary = dict(day=selected, week=week, week_total=sum(d["seconds"] for d in week),
                       partial_week=any(d["free"] for d in week),
                       pending_week=any(d["pending"] for d in week),
                       peak=max(1, max(d["seconds"] for d in week)),
                       older=start+7 if start+7 < len(days) else None,
                       newer=max(0, start-7) if start else None,
                       breakdown=sorted(((names.get(k, _("Unknown device")), v)
                                         for k, v in selected["devices"].items()),
                                        key=lambda item: -item[1]))
    has_more = bool(card["state"] and card["state"].get("history_has_more"))
    return render(request, "portal/dashboard.html", {
        **summary, "cards": [card], "section": "history", "history_child": child,
        "history_page": page, "history_page_size": HISTORY_PAGE_SIZE,
        "history_previous": page - 1 if page > 1 else None,
        "history_next": page + 1 if has_more and offset + HISTORY_PAGE_SIZE <= MAX_HISTORY_OFFSET else None,
    })


@never_cache
@login_required
@require_GET
def confirm_reset(request, pk):
    child = get_object_or_404(accessible_children(request.user), pk=pk)
    try:
        state = ledger.snapshot(child.ledger_child_id)
    except (StoreError, sqlite3.Error, OSError, ValueError):
        log.exception("Unable to read ledger account %s", child.pk)
        messages.error(request, _("Account unavailable. No changes were made."))
        return redirect("dashboard")
    if state.get("pending_action"):
        messages.error(request, _("A previous change is still pending."))
        return redirect("dashboard")
    if state["has_open_leases"] and not state.get("live_controls"):
        messages.error(request, _("An open reservation prevents this change in the preview."))
        return redirect("dashboard")
    return render(request, "portal/confirm_reset.html", {
        "child": child, "state": state, "operation": uuid.uuid4(),
    })


@never_cache
@login_required
@require_GET
def account_state(request, pk):
    """Read-only, family-scoped refresh; never invent a balance on failure."""
    child = get_object_or_404(accessible_children(request.user), pk=pk)
    card = _card(child)
    if card["state"] is None:
        return JsonResponse({"ok": False}, status=503)
    html = render_to_string("portal/account_card.html",
                            {"card": card, "grants": GRANTS}, request=request)
    return JsonResponse({"ok": True, "html": html})


def _respond(request, child, message, ok):
    if request.headers.get("X-Zeitfarm-Fragment") == "1":
        card = _card(child)
        if ok and message == _("Change requested.") and card["state"] and not card["state"].get("pending_action"):
            message = _("Change saved.")
        html = render_to_string("portal/account_card.html", {
            "card": card, "grants": GRANTS, "feedback": message, "feedback_error": not ok,
        }, request=request)
        return JsonResponse({"html": html, "ok": ok})
    (messages.success if ok else messages.error)(request, message)
    return redirect("dashboard")


def _apply(request, child, operation, action, expected=None):
    from .app_guard import authorize_adjustment
    denied = authorize_adjustment(request, child, action)
    if denied is not None:
        return denied
    op = f"web/{request.user.pk}/{child.pk}/{operation}"
    try:
        # Persist before RPC: a lost response may still mean a committed entry.
        # Never update an earlier name on replay, and never trust a form field.
        BookingActor.objects.get_or_create(operation=op, child=child, defaults={
            "display_name": (request.user.get_full_name() or request.user.get_username())[:300],
        })
        result = ledger.adjust(child.ledger_child_id, op, action, expected)
    except ledger.AuthorityUnavailable:
        # A lost reply is not proof the mutation failed. The JS retry retains
        # exactly the same operation ID, so a committed credit cannot double.
        if request.headers.get("X-Zeitfarm-Fragment") == "1":
            return JsonResponse({"ok": False}, status=503)
        messages.error(request, _("Change not confirmed. Check the balance before retrying."))
        return redirect("dashboard")
    except ledger.AdjustmentPending:
        return _respond(request, child, _("A previous change is still pending."), False)
    except ledger.OpenReservations:
        return _respond(request, child, _("An open reservation prevents this change in the preview."), False)
    except ledger.BalanceChanged:
        return _respond(request, child, _("The balance has changed. Please confirm the reset again."), False)
    except (StoreError, sqlite3.Error, OSError):
        log.exception("Unable to change account %s", child.pk)
        # Re-read the authority; the browser never guesses a new balance.
        return _respond(request, child, _("Change not confirmed. Check the balance before retrying."), False)
    if result.get("pending"):
        return _respond(request, child, _("Change requested."), True)
    return _respond(request, child, _("Change saved."), True)


@never_cache
@login_required
@require_POST
def adjust(request, pk):
    child = get_object_or_404(accessible_children(request.user), pk=pk)
    if request.POST.get("action") == "downtime":
        from .app_guard import authorize_adjustment
        denied = authorize_adjustment(request, child, "downtime")
        if denied is not None:
            return denied
        form = DowntimeForm(request.POST)
        if not form.is_valid():
            return _respond(request, child, _("Choose different start and end times."), False)
        data = form.cleaned_data
        op = f"web/{request.user.pk}/{child.pk}/{data['operation']}"
        def minute(value):
            return value.hour * 60 + value.minute
        start, end = (minute(data["start"]), minute(data["end"])) if data["start"] is not None else (None, None)
        try:
            ledger.set_downtime(child.ledger_child_id, op, start, end, data["enabled"])
        except (StoreError, sqlite3.Error, OSError, ValueError):
            return _respond(request, child, _("Downtime change not confirmed. End outstanding permissions and check the settings before retrying."), False)
        return _respond(request, child, _("Change saved."), True)
    if request.POST.get("action") == "refill":
        from .app_guard import authorize_adjustment
        denied = authorize_adjustment(request, child, "refill")
        if denied is not None:
            return denied
        form = forms.Form(request.POST)
        form.fields["operation"] = forms.UUIDField()
        form.fields["refill_minutes"] = forms.IntegerField(min_value=0, max_value=1440)
        if not form.is_valid():
            return _respond(request, child, _("Invalid request. No changes were made."), False)
        op = f"web/{request.user.pk}/{child.pk}/{form.cleaned_data['operation']}"
        try:
            ledger.set_daily_refill(child.ledger_child_id, op, form.cleaned_data["refill_minutes"])
        except (StoreError, sqlite3.Error, OSError):
            return _respond(request, child, _("Change not confirmed. Check the balance before retrying."), False)
        return _respond(request, child, _("Change saved."), True)
    form = AdjustmentForm(request.POST)
    if not form.is_valid():
        return _respond(request, child, _("Invalid request. No changes were made."), False)
    return _apply(request, child, **form.cleaned_data)


@never_cache
@login_required
@require_POST
def credit(request, pk):
    # Compatibility with the previous dashboard's endpoint.
    child = get_object_or_404(accessible_children(request.user), pk=pk)
    form = CreditForm(request.POST)
    if not form.is_valid():
        return _respond(request, child, _("Invalid request. No changes were made."), False)
    return _apply(request, child, form.cleaned_data["operation"],
                  f"+{form.cleaned_data['minutes']}")
