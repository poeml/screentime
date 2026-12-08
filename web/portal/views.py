# SPDX-License-Identifier: GPL-3.0-or-later
import logging
import sqlite3
import uuid
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST
from screentime.store import StoreError
from . import ledger
from .models import ChildAccount

log = logging.getLogger(__name__)
GRANTS = (15, 30, 60, 120)


class CreditForm(forms.Form):
    operation = forms.UUIDField()
    minutes = forms.TypedChoiceField(choices=[(m, str(m)) for m in GRANTS], coerce=int)


def accessible_children(user):
    return ChildAccount.objects.filter(family__parentmembership__user=user)


@never_cache
@login_required
@require_GET
def dashboard(request):
    cards = []
    for child in accessible_children(request.user).select_related("family").order_by("family__name", "name"):
        try:
            state = ledger.snapshot(child.ledger_child_id)
        except (StoreError, sqlite3.Error, OSError):
            log.exception("Unable to read ledger account %s", child.pk)
            state = None
        cards.append({"child": child, "state": state, "operation": uuid.uuid4()})
    return render(request, "portal/dashboard.html", {"cards": cards, "grants": GRANTS})


@never_cache
@login_required
@require_POST
def credit(request, pk):
    child = get_object_or_404(accessible_children(request.user), pk=pk)
    form = CreditForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("Invalid credit request. No time was added."))
        return redirect("dashboard")
    data = form.cleaned_data
    # Scope the stable browser form ID to the authorized actor and account.
    op = f"web/{request.user.pk}/{child.pk}/{data['operation']}"
    try:
        ledger.grant(child.ledger_child_id, op, data["minutes"])
    except (StoreError, sqlite3.Error, OSError):
        log.exception("Unable to book credit for account %s", child.pk)
        messages.error(request, _("Credit not confirmed. Check the balance before retrying."))
    else:
        messages.success(request, _("Credit confirmed."))
    return redirect("dashboard")
