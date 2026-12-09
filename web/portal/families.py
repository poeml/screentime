# SPDX-License-Identifier: GPL-3.0-or-later
import logging
import sqlite3
import uuid

from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from screentime.store import StoreError, NotFound
from . import ledger
from .models import Family, ParentMembership, ChildAccount

log = logging.getLogger(__name__)


class NameForm(forms.Form):
    name = forms.CharField(max_length=100)


class ChildForm(NameForm):
    operation = forms.UUIDField()


def own_families(user):
    return Family.objects.filter(parentmembership__user=user)


def _provision(request, child):
    try:
        ledger.ensure_child(child.ledger_child_id, child.name)
    except (StoreError, sqlite3.Error, OSError):
        log.exception("Could not provision child %s", child.pk)
        messages.error(request, _("Child saved. Time account not confirmed; retry setup."))
    else:
        messages.success(request, _("Time account ready."))


@never_cache
@login_required
@require_GET
def overview(request):
    families = []
    for family in own_families(request.user).order_by("name"):
        children = []
        for child in family.childaccount_set.order_by("name"):
            try:
                ledger.snapshot(child.ledger_child_id)
                status = "ready"
            except NotFound:
                status = "missing"
            except (StoreError, sqlite3.Error, OSError, ValueError):
                status = "unavailable"
            children.append({"child": child, "status": status})
        families.append({"family": family, "children": children, "operation": uuid.uuid4(),
                         "parents": family.parentmembership_set.select_related("user").all()})
    return render(request, "portal/families.html", {"families": families})


@never_cache
@login_required
@require_POST
def create_family(request):
    form = NameForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("Enter a valid name."))
        return redirect("families")
    # Serialize double submissions of the initial setup for the same user.
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=request.user.pk)
        if not own_families(request.user).exists():
            family = Family.objects.create(name=form.cleaned_data["name"])
            ParentMembership.objects.create(family=family, user=request.user)
    return redirect("families")


@never_cache
@login_required
@require_POST
def rename_family(request, pk):
    family = get_object_or_404(own_families(request.user), pk=pk)
    form = NameForm(request.POST)
    if form.is_valid():
        family.name = form.cleaned_data["name"]
        family.save(update_fields=["name"])
    else:
        messages.error(request, _("Enter a valid name."))
    return redirect("families")


@never_cache
@login_required
@require_POST
def create_child(request, pk):
    family = get_object_or_404(own_families(request.user), pk=pk)
    form = ChildForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("Enter a valid name."))
        return redirect("families")
    # Never accept a raw ledger ID from a parent. The operation token
    # yields a repeatable, family-scoped ID even if the HTTP response is lost.
    child_id = "zf-" + uuid.uuid5(uuid.NAMESPACE_URL,
                                f"zeitfarm/{family.pk}/{form.cleaned_data['operation']}").hex
    child, created = ChildAccount.objects.get_or_create(
        family=family, ledger_child_id=child_id, defaults={"name": form.cleaned_data["name"]})
    if not created and child.name != form.cleaned_data["name"]:
        messages.error(request, _("This creation request was already used."))
        return redirect("families")
    _provision(request, child)
    return redirect("families")


@never_cache
@login_required
@require_POST
def rename_child(request, pk):
    child = get_object_or_404(ChildAccount.objects.filter(family__in=own_families(request.user)), pk=pk)
    form = NameForm(request.POST)
    if form.is_valid():
        # The portal owns the display name; the stable authority ID is unchanged.
        child.name = form.cleaned_data["name"]
        child.save(update_fields=["name"])
    else:
        messages.error(request, _("Enter a valid name."))
    return redirect("families")


@never_cache
@login_required
@require_POST
def repair_child(request, pk):
    child = get_object_or_404(ChildAccount.objects.filter(family__in=own_families(request.user)), pk=pk)
    _provision(request, child)
    return redirect("families")
