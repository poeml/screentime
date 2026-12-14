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
from .models import Family, ParentMembership, ChildAccount, DeviceAccess
from django.utils import timezone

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
        for child in family.childaccount_set.filter(retired=False).order_by("name"):
            if child.retiring:
                children.append({"child": child, "status": "retiring"})
                continue
            try:
                ledger.snapshot(child.ledger_child_id)
                status = "ready"
            except NotFound:
                status = "missing"
            except (StoreError, sqlite3.Error, OSError, ValueError):
                status = "unavailable"
            children.append({"child": child, "status": status})
        membership = family.parentmembership_set.get(user=request.user)
        families.append({"family": family, "children": children, "operation": uuid.uuid4(),
                         "parents": family.parentmembership_set.select_related("user").all(),
                         "membership": membership,
                         "invites": family.parentinvitation_set.filter(revoked=False,
                            accepted_at__isnull=True, expires_at__gt=timezone.now()).select_related("inviter")
                            if membership.manage_members else []})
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
    if child.retired or child.retiring or (not created and child.name != form.cleaned_data["name"]):
        messages.error(request, _("This creation request was already used."))
        return redirect("families")
    _provision(request, child)
    return redirect("families")


@never_cache
@login_required
@require_POST
def rename_child(request, pk):
    child = get_object_or_404(ChildAccount.objects.filter(family__in=own_families(request.user), retired=False, retiring=False), pk=pk)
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
    child = get_object_or_404(ChildAccount.objects.filter(family__in=own_families(request.user), retired=False, retiring=False), pk=pk)
    _provision(request, child)
    return redirect("families")

@never_cache
@login_required
@require_POST
def delete_child(request, pk):
    from django.conf import settings
    from .devices import revoke_certificate

    # Refuse local enrollment first. Failures remain visible in family settings
    # and are retryable, not silently reported as successful removal.
    with transaction.atomic():
        child = get_object_or_404(ChildAccount.objects.select_for_update(of=("self",)).filter(
            family__in=own_families(request.user), retired=False), pk=pk)
        if request.POST.get("confirm") != "yes":
            messages.error(request, _("Confirm removal of this child."))
            return redirect("families")
        child.retiring = True
        child.save(update_fields=["retiring"])
        accesses = list(DeviceAccess.objects.select_for_update().filter(child=child))
        DeviceAccess.objects.filter(child=child).update(revoked=True, code_hash="", expires_at=None)
    try:
        result = ledger.retire_child(child.ledger_child_id)
        if result.get("retired") is not True:
            raise StoreError("Retirement not confirmed")
        for item in accesses:
            with transaction.atomic():
                access = DeviceAccess.objects.select_for_update().get(pk=item.pk)
                if access.revocation_confirmed:
                    continue
                if access.csr_hash or access.issued_at:
                    if not getattr(settings, "SCREENTIME_PAIR_SOCKET", ""):
                        raise StoreError("Certificate revocation unavailable")
                    revoke_certificate(settings.SCREENTIME_PAIR_SOCKET, access.principal,
                                       child.ledger_child_id, access.device.ledger_id)
                access.revocation_confirmed = True
                access.save(update_fields=["revocation_confirmed"])
        with transaction.atomic():
            child = ChildAccount.objects.select_for_update().get(pk=pk)
            if DeviceAccess.objects.filter(child=child, revocation_confirmed=False).exists():
                raise StoreError("Outstanding access")
            child.retired, child.retiring = True, False
            child.save(update_fields=["retired", "retiring"])
    except (StoreError, sqlite3.Error, OSError, ValueError, RuntimeError):
        log.exception("Retirement not confirmed for child %s", pk)
        messages.error(request, _("Child removal not confirmed. Retry removal in family settings."))
    else:
        messages.success(request, _("Child removed. Time history is retained; offline permissions may last until their deadline."))
    return redirect("families")
