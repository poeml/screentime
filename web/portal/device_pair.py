# SPDX-License-Identifier: GPL-3.0-or-later
"""Device-initiated pairing, deliberately separate from browser sessions."""
import json
import logging
import sqlite3
import re
import secrets
import uuid
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.http import JsonResponse, Http404
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST, require_http_methods
from screentime.store import StoreError
from . import devices, ledger
from .families import own_families, NameForm
from .models import PLATFORMS, ChildAccount, Device, DeviceAccess, PairRequest, PairRate

log = logging.getLogger(__name__)
LIFETIME = timedelta(minutes=10)
RETENTION = timedelta(hours=1)
TOKEN = r"[A-Za-z0-9_-]{43}"

def limited(key, maximum, seconds=60):
    now = timezone.now()
    with transaction.atomic():
        row, _created = PairRate.objects.select_for_update().get_or_create(
            key=devices.digest(key), defaults={"window": now})
        if now - row.window >= timedelta(seconds=seconds):
            row.window, row.count = now, 0
        if row.count >= maximum:
            return True
        row.count += 1
        row.save(update_fields=["window", "count"])
        return False

def body(request):
    if (request.content_type != "application/json" or
            not 0 < int(request.META.get("CONTENT_LENGTH", "0")) <= 16384):
        raise ValueError
    data = json.loads(request.body)
    if not isinstance(data, dict):
        raise ValueError
    return data

def failure(error, status):
    return JsonResponse({"error": error}, status=status)

def secure(request):
    return request.is_secure() and devices.enabled() and settings.SCREENTIME_DEVICE_PAIRING

@never_cache
@csrf_exempt
@require_POST
def start(request):
    if not secure(request):
        return failure("pairing_unavailable", 503)
    if limited("start-ip:" + request.META.get("REMOTE_ADDR", ""), 10) or limited("start-global", 120):
        return failure("slow_down", 429)
    try:
        data = body(request)
        platform = data.get("platform", "")
        if not isinstance(platform, str) or (platform and platform not in dict(PLATFORMS)):
            raise ValueError
        token_hash, csr_hash, hostname, login = (data[k] for k in ("token_hash", "csr_hash", "hostname", "login"))
        if not all(isinstance(v, str) for v in (token_hash, csr_hash, hostname, login)):
            raise ValueError
        if not all(re.fullmatch(r"[0-9a-f]{64}", v) for v in (token_hash, csr_hash)):
            raise ValueError
        if not (1 <= len(hostname) <= 100 and hostname.isprintable()
                and re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", login)):
            raise ValueError
    except (ValueError, TypeError, KeyError):
        return failure("invalid_request", 400)
    now = timezone.now()
    PairRequest.objects.filter(expires_at__lte=now - RETENTION).delete()
    PairRate.objects.filter(window__lt=now - timedelta(days=1)).delete()
    obj = PairRequest.objects.filter(token_hash=token_hash).first()
    if obj is None:
        for _attempt in range(12):
            try:
                with transaction.atomic():
                    obj = PairRequest.objects.create(token_hash=token_hash, csr_hash=csr_hash,
                        hostname=hostname, login=login, platform=platform, code=f"{secrets.randbelow(1000000):06d}",
                        expires_at=now + LIFETIME)
                break
            except IntegrityError:
                obj = PairRequest.objects.filter(token_hash=token_hash).first()
                if obj:
                    break
        if obj is None:
            return failure("try_again", 503)
    if obj.expires_at <= now or obj.rejected:
        return failure("expired", 410)
    if (obj.csr_hash, obj.hostname, obj.login, obj.platform) != (csr_hash, hostname, login, platform):
        return failure("invalid_request", 400)
    return JsonResponse({"id": str(obj.public_id), "code": obj.code,
                         "expires_in": max(0, int((obj.expires_at-now).total_seconds())), "interval": 5})

@never_cache
@csrf_exempt
@require_POST
def poll(request):
    if not secure(request):
        return failure("pairing_unavailable", 503)
    if limited("poll-ip:" + request.META.get("REMOTE_ADDR", ""), 120):
        return failure("slow_down", 429)
    try:
        data = body(request)
        token, csr = data["code"], data["csr"]
        if not isinstance(token, str) or not re.fullmatch(TOKEN, token):
            raise ValueError
        if not isinstance(csr, str) or not 1 <= len(csr) <= 8192 or not csr.isascii():
            raise ValueError
    except (ValueError, TypeError, KeyError):
        return failure("invalid_request", 400)
    now = timezone.now()
    with transaction.atomic():
        obj = PairRequest.objects.select_for_update().filter(token_hash=devices.digest(token)).first()
        if obj is None or obj.expires_at <= now or obj.csr_hash != devices.digest(csr):
            return failure("expired", 404)
        if obj.last_poll and now - obj.last_poll < timedelta(seconds=4):
            return failure("slow_down", 429)
        obj.last_poll = now
        obj.save(update_fields=["last_poll"])
        if obj.rejected:
            return failure("declined", 403)
        if obj.access_id is None:
            return failure("pending", 202)
        # The device token is never copied into the legacy code namespace.
        access = DeviceAccess.objects.select_for_update().get(pk=obj.access_id)
        if (access.credential != obj.credential or access.revoked
                or access.child.retired or access.child.retiring
                or access.device.retired or access.device.family_id != access.child.family_id
                or access.csr_hash != obj.csr_hash or access.expires_at is None
                or access.expires_at <= now or access.code_hash):
            return failure("expired", 404)
        try:
            return devices.issue_bound_access(access, csr)
        except (StoreError, OSError, ValueError, RuntimeError):
            log.warning("Device enrollment not confirmed for access %s", access.pk)
            return failure("try_again", 503)

def page(request, template, context, status=200):
    response = render(request, template, context, status=status)
    response["Referrer-Policy"] = "same-origin"
    return response

def pair_problem(request, reason, status):
    return page(request, "portal/pair_problem.html", {"reason": reason}, status=status)

@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def find(request):
    if not secure(request):
        return pair_problem(request, "unavailable", 503)
    if not own_families(request.user).exists():
        return pair_problem(request, "no_family", 403)
    if request.method == "POST":
        if (limited("find-user:" + str(request.user.pk), 5, 600)
                or limited("find-ip:" + request.META.get("REMOTE_ADDR", ""), 10, 600)
                or limited("find-global", 30)):
            messages.error(request, _("Too many attempts. Try again later."))
        else:
            code = request.POST.get("code", "").replace(" ", "")
            obj = PairRequest.objects.filter(code=code, expires_at__gt=timezone.now(),
                                             rejected=False, access__isnull=True).first() if re.fullmatch(r"[0-9]{6}", code) else None
            if obj:
                return redirect("pair_approve", public_id=obj.public_id)
            messages.error(request, _("No active pairing request found."))
    return page(request, "portal/pair_find.html", {})

@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def approve(request, public_id):
    if not secure(request):
        return pair_problem(request, "unavailable", 503)
    families = own_families(request.user)
    if not families.exists():
        return pair_problem(request, "no_family", 403)
    children = ChildAccount.objects.filter(family__in=families, retired=False, retiring=False).select_related("family").order_by("family__name", "name")
    choices = Device.objects.filter(family__in=families, retired=False).select_related("family").order_by("family__name", "name")
    if request.method == "POST":
        if limited("approve-user:" + str(request.user.pk), 10):
            messages.error(request, _("Too many attempts. Try again later."))
            return redirect("pair_find")
        with transaction.atomic():
            obj = PairRequest.objects.select_for_update().filter(public_id=public_id).first()
            if obj is None or obj.access_id is not None:
                return pair_problem(request, "not_found", 404)
            if obj.expires_at <= timezone.now() or obj.rejected:
                return pair_problem(request, "expired", 410)
            if request.POST.get("action") == "decline":
                obj.rejected = True
                obj.save(update_fields=["rejected"])
                messages.info(request, _("Pairing request closed."))
                return redirect("devices")
            if request.POST.get("action") == "create_child":
                form = NameForm(request.POST)
                try:
                    family = get_object_or_404(families, pk=int(request.POST.get("family", "")))
                except (ValueError, TypeError):
                    messages.error(request, _("Invalid selection."))
                    return redirect("pair_approve", public_id=public_id)
                if not form.is_valid():
                    messages.error(request, _("Enter a valid name."))
                    return redirect("pair_approve", public_id=public_id)
                # Idempotent per request and family; the login is a suggestion,
                # never an implicit identity match or a ledger identifier.
                identifier = "zf-" + uuid.uuid5(uuid.NAMESPACE_URL,
                    f"zeitfarm/pair/{family.pk}/{obj.public_id}").hex
                child, created = ChildAccount.objects.get_or_create(
                    family=family, ledger_child_id=identifier, defaults={"name": form.cleaned_data["name"]})
                if child.retired or child.retiring or (not created and child.name != form.cleaned_data["name"]):
                    messages.error(request, _("This creation request was already used."))
                    return redirect("pair_approve", public_id=public_id)
                try:
                    ledger.ensure_child(child.ledger_child_id, child.name)
                except (StoreError, sqlite3.Error, OSError, ValueError):
                    log.exception("Could not provision child %s", child.pk)
                    messages.error(request, _("Child saved. Time account not confirmed; retry setup."))
                    return redirect("pair_approve", public_id=public_id)
                messages.success(request, _("Time account ready."))
                from django.urls import reverse
                return redirect(reverse("pair_approve", kwargs={"public_id": public_id}) + "?child=" + str(child.pk))
            if request.POST.get("action") != "approve" or request.POST.get("compare") != "yes":
                messages.error(request, _("Invalid selection."))
                return redirect("pair_approve", public_id=public_id)
            try:
                child = get_object_or_404(children.select_for_update(of=("self",)), pk=int(request.POST.get("child", "")))
                device_pk = request.POST.get("device", "")
                platform = obj.platform or request.POST.get("platform", "")
                if platform and platform not in dict(PLATFORMS):
                    raise ValueError
                if device_pk:
                    device = get_object_or_404(Device.objects.select_for_update().filter(
                        family=child.family, retired=False), pk=int(device_pk))
                    if platform and device.platform and platform != device.platform:
                        messages.error(request, _("This device uses a different operating system."))
                        return redirect("pair_approve", public_id=public_id)
                else:
                    name = request.POST.get("device_name", "").strip() or obj.hostname
                    form = devices.DeviceNameForm({"name": name})
                    if not form.is_valid():
                        messages.error(request, _("Enter a device name of up to 100 characters."))
                        return redirect("pair_approve", public_id=public_id)
                    device = Device.objects.create(family=child.family, platform=platform, name=form.cleaned_data["name"])
            except (ValueError, TypeError):
                messages.error(request, _("Invalid selection."))
                return redirect("pair_approve", public_id=public_id)
            access, created = DeviceAccess.objects.select_for_update().get_or_create(device=device, child=child)
            if not created and (access.csr_hash or access.issued_at or access.revoked) and not access.revocation_confirmed:
                messages.error(request, _("This device access is already in use. Revoke it first."))
                return redirect("pair_approve", public_id=public_id)
            if platform and not device.platform:
                device.platform = platform
                device.save(update_fields=["platform"])
            if access.revocation_confirmed:
                access.credential = uuid.uuid4()
                access.issued_at = None
                access.revoked = access.revocation_confirmed = False
            access.code_hash = ""
            access.csr_hash = obj.csr_hash
            access.expires_at = obj.expires_at
            access.save()
            obj.access, obj.credential = access, access.credential
            obj.save(update_fields=["access", "credential"])
        return redirect("pair_approve", public_id=public_id)
    obj = PairRequest.objects.filter(public_id=public_id).first()
    if obj is None:
        return pair_problem(request, "not_found", 404)
    if obj.access_id is not None:
        if not children.filter(pk=obj.access.child_id).exists() or obj.access.credential != obj.credential or obj.access.revoked:
            return pair_problem(request, "not_found", 404)
    if obj.expires_at <= timezone.now() or obj.rejected:
        return pair_problem(request, "expired", 410)
    if obj.access_id is not None:
        return page(request, "portal/pair_approved.html", {"pair": obj})
    selected = None
    try:
        selected = children.filter(pk=int(request.GET.get("child", ""))).first()
    except (ValueError, TypeError):
        pass
    return page(request, "portal/pair_approve.html", {"pair": obj, "children": children,
                "platforms": PLATFORMS, "devices": choices, "families": families.order_by("name"), "selected": selected})
