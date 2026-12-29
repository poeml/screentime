# SPDX-License-Identifier: GPL-3.0-or-later
"""Family-scoped device inventory and short-lived enrollment capabilities."""
import hashlib
import json
import logging
import re
import secrets
import uuid
from datetime import date, timedelta
from zoneinfo import ZoneInfo
from screentime import __version__

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Prefetch
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from screentime.store import StoreError
from screentime.pair_signer import request_certificate, revoke_certificate
from . import ledger
from .families import own_families
from .models import PLATFORMS, ChildAccount, Device, DeviceAccess
from .views import _cards

log = logging.getLogger(__name__)


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def enabled():
    return (settings.SCREENTIME_AUTHORITY == "mqtt"
            and bool(getattr(settings, "SCREENTIME_PAIR_SOCKET", "")))


class DeviceNameForm(forms.Form):
    platform = forms.ChoiceField(choices=PLATFORMS, required=False)
    name = forms.CharField(max_length=100)


class DeviceForm(DeviceNameForm):
    operation = forms.UUIDField()
    children = forms.ModelMultipleChoiceField(queryset=ChildAccount.objects.none())

    def __init__(self, family, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["children"].queryset = ChildAccount.objects.filter(family=family, retiring=False, retired=False)


def scoped_access(user):
    return DeviceAccess.objects.filter(device__retired=False, device__family__in=own_families(user),
                                       child__family__in=own_families(user), child__retiring=False, child__retired=False)


def _device_status(row, today):
    """Last device report, never a presence indicator for an individual child."""
    version = row.get("client_version")
    day = row.get("contact_day")
    try:
        day = date.fromisoformat(day) if day else None
    except (ValueError, TypeError):
        day = None
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]{1,5}(?:[.][0-9]{1,5}){2}", version):
        version = None
    older = bool(version and tuple(map(int, version.split("."))) <
                 tuple(map(int, __version__.split("."))))
    return dict(version=version, older=older, day=day, today=day == today,
                yesterday=day == today - timedelta(days=1))


@never_cache
@login_required
@require_GET
def overview(request):
    families = []
    now = timezone.now()
    for family in own_families(request.user).order_by("name"):
        devices = Device.objects.filter(family=family, retired=False).prefetch_related(
            Prefetch("accesses", queryset=DeviceAccess.objects.filter(child__family=family, child__retiring=False, child__retired=False)
                     .select_related("child").order_by("child__name", "pk"))).order_by("name", "platform", "pk")
        families.append({"family": family, "devices": devices,
                         "children": family.childaccount_set.filter(retiring=False, retired=False).order_by("name"),
                         "operation": uuid.uuid4()})
    by_child = request.GET.get("view") == "child"
    if by_child:
        for group in families:
            rows = {child: [] for child in group["children"]}
            for device in group["devices"]:
                for access in device.accesses.all():
                    if access.child in rows:
                        rows[access.child].append((device, access))
            group["by_child"] = list(rows.items())
    cards = _cards(request.user)
    registered_ids = {d.ledger_id for d in Device.objects.filter(family__in=own_families(request.user))}
    # Keep visibility of manually configured v1 devices; don't duplicate managed ones.
    legacy = []
    active_pairs = set()
    reports = {}
    today = now.astimezone(ZoneInfo("Europe/Berlin")).date()
    for card in cards:
        if card["state"]:
            for device in card["state"]["devices"]:
                status = _device_status(device, today)
                reports[(card["child"].family_id, device.get("id"))] = status
                device["report"] = status
                if device.get("reserved"):
                    active_pairs.add((card["child"].pk, device.get("id")))
                if device.get("id") not in registered_ids:
                    legacy.append({"child": card["child"], "device": device})
    for group in families:
        for device in group["devices"]:
            device.report = reports.get((device.family_id, device.ledger_id))
    active_accesses = {access.pk for group in families for device in group["devices"]
                       for access in device.accesses.all()
                       if (access.child_id, device.ledger_id) in active_pairs}
    return render(request, "portal/devices.html", {
        "by_child": by_child, "platforms": PLATFORMS,
        "families": families, "legacy": legacy, "pairing_enabled": enabled(), "now": now,
        "active_accesses": active_accesses,
        "device_pairing_enabled": enabled() and settings.SCREENTIME_DEVICE_PAIRING,
    })


@never_cache
@login_required
@require_POST
def create(request, pk):
    family = get_object_or_404(own_families(request.user), pk=pk)
    form = DeviceForm(family, request.POST)
    if not form.is_valid():
        messages.error(request, _("Enter a device name and select children from your family."))
        return redirect("devices")
    children = list(form.cleaned_data["children"])
    identifier = uuid.uuid5(uuid.NAMESPACE_URL,
                            f"zeitfarm/device/{family.pk}/{form.cleaned_data['operation']}")
    with transaction.atomic():
        locked = list(ChildAccount.objects.select_for_update().filter(pk__in=[c.pk for c in children], retired=False, retiring=False).order_by("pk"))
        if len(locked) != len(children):
            messages.error(request, _("Invalid selection."))
            return redirect("devices")
        device, created = Device.objects.get_or_create(
            family=family, public_id=identifier, defaults={"name": form.cleaned_data["name"], "platform": form.cleaned_data["platform"]})
        if device.retired:
            messages.error(request, _("This creation request was already used."))
            return redirect("devices")
        if created:
            DeviceAccess.objects.bulk_create([DeviceAccess(device=device, child=child) for child in children])
        elif (device.platform != form.cleaned_data["platform"] or device.name != form.cleaned_data["name"] or
              set(device.accesses.values_list("child_id", flat=True)) != {c.pk for c in children}):
            messages.error(request, _("This creation request was already used."))
            return redirect("devices")
    return redirect("devices")


@never_cache
@login_required
@require_POST
def rename(request, pk):
    device = get_object_or_404(Device, pk=pk, family__in=own_families(request.user), retired=False)
    form = DeviceNameForm(request.POST)
    if form.is_valid():
        device.name = form.cleaned_data["name"]
        fields = ["name"]
        if "platform" in request.POST:
            device.platform = form.cleaned_data["platform"]
            fields.append("platform")
        device.save(update_fields=fields)
    else:
        messages.error(request, _("Enter a device name of up to 100 characters."))
    return redirect("devices")


@never_cache
@login_required
@require_POST
def add_access(request, pk):
    with transaction.atomic():
        device = get_object_or_404(Device.objects.select_for_update().filter(
            family__in=own_families(request.user), retired=False), pk=pk)
        try:
            child = get_object_or_404(ChildAccount.objects.select_for_update(), pk=int(request.POST.get("child", "")), family=device.family, retired=False, retiring=False)
        except (ValueError, TypeError):
            return redirect("devices")
        DeviceAccess.objects.get_or_create(device=device, child=child)
    return redirect("devices")


@never_cache
@login_required
@require_POST
def issue_code(request, pk):
    if not enabled():
        messages.error(request, _("Device pairing is not enabled on this server."))
        return redirect("devices")
    with transaction.atomic():
        access = get_object_or_404(scoped_access(request.user).select_for_update(of=("self",)), pk=pk)
        if access.child.retired or access.child.retiring or access.device.retired or access.device.family_id != access.child.family_id or (access.revoked and not access.revocation_confirmed) or (access.csr_hash and not access.revoked):
            messages.error(request, _("This access has already been claimed."))
            return redirect("devices")
        if access.revocation_confirmed:
            access.credential = uuid.uuid4()
            access.csr_hash = ""
            access.issued_at = None
            access.revoked = access.revocation_confirmed = False
        code = secrets.token_urlsafe(24)
        access.code_hash = digest(code)
        access.expires_at = timezone.now() + timedelta(minutes=15)
        access.save(update_fields=["code_hash", "expires_at", "credential", "csr_hash",
                                   "issued_at", "revoked", "revocation_confirmed"])
    response = render(request, "portal/pair_code.html", {"access": access, "code": code})
    response["Referrer-Policy"] = "no-referrer"
    return response


@never_cache
@csrf_exempt
@require_POST
def redeem(request):
    # This is a bearer-capability endpoint, not a cookie-authenticated action.
    # Neither a URL parameter nor a session is a valid enrollment credential.
    if not enabled() or not request.is_secure():
        return JsonResponse({"error": "pairing_unavailable"}, status=503)
    try:
        size = int(request.META.get("CONTENT_LENGTH", "0"))
        if not 0 < size <= 16384 or request.content_type != "application/json":
            raise ValueError
        data = json.loads(request.body)
        code, csr = data["code"], data["csr"]
        if (not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9_-]{32}", code)
                or not isinstance(csr, str) or not 1 <= len(csr) <= 8192
                or not csr.isascii()):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"error": "invalid_request"}, status=400)
    fingerprint = digest(csr)
    # Bind the token to one exact CSR before external writes. Even on a
    # failed reply, another key must never be able to claim the same access.
    with transaction.atomic():
        access = DeviceAccess.objects.select_for_update().filter(code_hash=digest(code)).first()
        if (access is None or access.revoked or access.child.retired or access.child.retiring or access.device.retired or access.expires_at is None
                or access.expires_at <= timezone.now()
                or access.device.family_id != access.child.family_id
                or (access.csr_hash and access.csr_hash != fingerprint)):
            return JsonResponse({"error": "invalid_or_expired_code"}, status=404)
        access.csr_hash = fingerprint
        access.save(update_fields=["csr_hash"])
        pk = access.pk
    try:
        with transaction.atomic():
            access = DeviceAccess.objects.select_for_update().get(pk=pk)
            if access.revoked or access.child.retired or access.child.retiring or access.device.retired or access.expires_at <= timezone.now() or access.csr_hash != fingerprint:
                return JsonResponse({"error": "invalid_or_expired_code"}, status=404)
            return issue_bound_access(access, csr)
    except (StoreError, OSError, ValueError, RuntimeError):
        log.exception("Enrollment failed for access %s", pk)
        return JsonResponse({"error": "try_same_code_again"}, status=503)


def issue_bound_access(access, csr):
    """Issue only for an already validated, row-locked access and exact CSR.

    Both enrollment flows share this idempotent authority/CA operation.
    Callers must validate expiry, revocation, family and credential binding.
    """
    child_id, device_id = access.child.ledger_child_id, access.device.ledger_id
    ledger.register_device(child_id, device_id, access.device.name, access.principal)
    bundle = request_certificate(settings.SCREENTIME_PAIR_SOCKET,
                                 access.principal, child_id, device_id, csr)
    if access.issued_at is None:
        access.issued_at = timezone.now()
        access.save(update_fields=["issued_at"])
    broker = settings.SCREENTIME_WEB_BROKER
    return JsonResponse({"v": 1, "child": child_id, "device": device_id,
                         "principal": access.principal, "host": broker["host"], "port": broker["port"],
                         "certificate": bundle["certificate"], "ca": bundle["ca"]})


@never_cache
@login_required
@require_POST
def revoke_access(request, pk):
    if not enabled():
        messages.error(request, _("Device pairing is not enabled on this server."))
        return redirect("devices")
    # Persist the refusal before remote operations, including across failures.
    with transaction.atomic():
        access = get_object_or_404(scoped_access(request.user).select_for_update(of=("self",)), pk=pk)
        if access.device.family_id != access.child.family_id:
            return JsonResponse({"error": "invalid_access"}, status=404)
        if request.POST.get("credential") != str(access.credential):
            messages.error(request, _("This access has changed. Reload the page."))
            return redirect("devices")
        access.revoked = True
        access.code_hash = ""
        access.save(update_fields=["revoked", "code_hash"])
    try:
        with transaction.atomic():
            access = DeviceAccess.objects.select_for_update().get(pk=pk)
            if access.revocation_confirmed or not access.revoked:
                return redirect("devices")
            ledger.revoke_device(access.child.ledger_child_id, access.device.ledger_id, access.principal)
            revoke_certificate(settings.SCREENTIME_PAIR_SOCKET, access.principal,
                               access.child.ledger_child_id, access.device.ledger_id)
            access.revocation_confirmed = True
            access.save(update_fields=["revocation_confirmed"])
    except (StoreError, OSError, ValueError, RuntimeError):
        log.exception("Revocation not confirmed for access %s", pk)
        messages.error(request, _("Revocation not confirmed. Retry revocation."))
    else:
        messages.success(request, _("Access revoked. Outstanding offline time may last until its deadline."))
    return redirect("devices")


@never_cache
@login_required
@require_POST
def delete_device(request, pk):
    # Keep a tombstone: historical ledger references remain valid and retired
    # devices cannot reappear as legacy devices or via a replayed create form.
    with transaction.atomic():
        device = get_object_or_404(Device.objects.select_for_update().filter(
            family__in=own_families(request.user), retired=False), pk=pk)
        accesses = list(DeviceAccess.objects.select_for_update().filter(device=device))
        # A claimed CSR may already have registered a remote credential even
        # when the reply failed. Never hide an unconfirmed revocation.
        if any((a.csr_hash or a.issued_at or a.revoked)
               and not a.revocation_confirmed for a in accesses):
            messages.error(request, _("Revoke all claimed device accesses before deleting this device."))
            return redirect("devices")
        DeviceAccess.objects.filter(device=device).update(
            revoked=True, code_hash="", expires_at=None)
        device.retired = True
        device.save(update_fields=["retired"])
    messages.success(request, _("Device deleted. Time history is retained."))
    return redirect("devices")
