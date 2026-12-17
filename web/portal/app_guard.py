# SPDX-License-Identifier: GPL-3.0-or-later
"""Optional per-session, server-enforced step-up authentication."""
import hashlib
import uuid
from datetime import timedelta
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import render, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.utils.cache import add_never_cache_headers
from django.views.decorators.http import require_GET, require_POST
from fido2.webauthn import AttestedCredentialData, AuthenticationResponse, UserVerificationRequirement
from .models import ParentAppGuard, ParentPasskey, ParentSecurity, ChildAccount
from . import passkeys
from .security import EPOCH_KEY

MINUTES = (0, 1, 5, 15, 30)
# Zero means lock on a reported background transition, with a one-minute
# server deadline even if the browser never delivers that event.
EXEMPT = {"app_unlock", "app_unlock_start", "app_unlock_finish", "app_lock",
          "app_guard_status", "csrf_recovery", "csrf_status", "logout", "help", "manifest", "service_worker",
          "device_pair_start", "device_pair_poll", "redeem_pair_code"}

def guard_for(request, lock=False):
    if not request.user.is_authenticated or not request.session.session_key:
        return None
    qs = ParentAppGuard.objects
    if lock:
        qs = qs.select_for_update()
    return qs.filter(session_id=request.session.session_key, user=request.user).first()

def unlocked(guard):
    return guard is None or (guard.deadline is not None and guard.deadline > timezone.now())

def invalidate(guard):
    guard.deadline = None
    guard.generation = uuid.uuid4()
    guard.unlimited_child = None
    guard.unlimited_until = None
    guard.save(update_fields=["deadline", "generation", "unlimited_child", "unlimited_until"])

def unlock_url(request, child=None):
    from urllib.parse import urlencode
    params = {"next": passkeys.safe_next(request.get_full_path() if request.method == "GET" else reverse("dashboard"))}
    if child is not None:
        params["child"] = child.pk
    return reverse("app_unlock") + "?" + urlencode(params)

def blocked_response(request, child=None):
    url = unlock_url(request, child)
    if request.headers.get("Accept") == "application/json" or request.headers.get("X-Zeitfarm-Fragment") == "1":
        response = JsonResponse({"error": "app_locked", "unlock_url": url}, status=423)
    elif request.method in ("GET", "HEAD"):
        response = redirect(url)
    else:
        response = render(request, "portal/app_blocked.html", {"unlock_url": url, "app_locked_page": True}, status=423)
    add_never_cache_headers(response)
    return response

class AppGuardMiddleware:
    """Default-deny authenticated portal routes, including future endpoints."""
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        guard = guard_for(request)
        request.app_guard = guard
        if guard is None:
            return None
        match = request.resolver_match
        name = match.url_name if match else None
        if match and not match.namespace and name in EXEMPT:
            return None
        if not unlocked(guard):
            return blocked_response(request)
        return None

@never_cache
@login_required
@require_POST
def configure(request):
    if not passkeys.allowed(request, "guard-config") or not passkeys.password_confirmed(request):
        messages.error(request, _("Confirm your current password."))
        return redirect("security")
    enabled = request.POST.get("enabled") == "yes"
    try:
        minutes = int(request.POST.get("minutes", "5"))
        if minutes not in MINUTES:
            raise ValueError
        if enabled and not ParentPasskey.objects.filter(user=request.user, origin=passkeys.origin(request)).exists():
            messages.error(request, _("Create a passkey on this site first."))
            return redirect("security")
    except (ValueError, TypeError):
        return redirect("security")
    with transaction.atomic():
        current = guard_for(request, lock=True)
        if current is not None and not unlocked(current):
            return blocked_response(request)
        if not enabled:
            if current is not None:
                current.delete()
        else:
            guard, _ = ParentAppGuard.objects.update_or_create(
                session_id=request.session.session_key, user=request.user, defaults={
                    "minutes": minutes, "confirm_unlimited": request.POST.get("confirm_unlimited") == "yes",
                    "deadline": None, "generation": uuid.uuid4(),
                    "unlimited_child": None, "unlimited_until": None})
    return redirect("app_unlock" if enabled else "security")

@never_cache
@login_required
@require_POST
def lock_now(request):
    with transaction.atomic():
        guard = guard_for(request, lock=True)
        if guard is not None:
            invalidate(guard)
    if request.headers.get("Accept") == "application/json":
        return JsonResponse({"ok": True})
    return redirect("app_unlock")

@never_cache
@login_required
@require_GET
def status(request):
    guard = guard_for(request)
    return JsonResponse({"enabled": guard is not None, "locked": not unlocked(guard),
                         "remaining": max(0, (guard.deadline - timezone.now()).total_seconds())
                         if guard and guard.deadline else 0})

def scoped_child(request, value):
    if value in ("", None):
        return None
    return ChildAccount.objects.filter(pk=int(value), retired=False, retiring=False,
        family__parentmembership__user=request.user).first()

@never_cache
@login_required
@require_GET
def unlock_page(request):
    guard = guard_for(request)
    if guard is None:
        return redirect("dashboard")
    try:
        child = scoped_child(request, request.GET.get("child"))
    except (TypeError, ValueError, OverflowError):
        child = None
    return render(request, "portal/app_unlock.html", {
        "unlock_child": child, "unlock_next": passkeys.safe_next(request.GET.get("next")),
        "app_locked_page": True})

@never_cache
@login_required
@require_POST
def unlock_start(request):
    if not passkeys.allowed(request, "guard-start"):
        return passkeys.fail(429)
    try:
        site, data = passkeys.origin(request), passkeys.payload(request)
        guard = guard_for(request)
        if guard is None:
            return passkeys.fail(409)
        child = scoped_child(request, data.get("child"))
        if data.get("child") and (child is None or not guard.confirm_unlimited):
            return passkeys.fail(403)
        security = ParentSecurity.objects.get(user=request.user)
        keys = ParentPasskey.objects.filter(user=request.user, origin=site)
        credentials = [AttestedCredentialData(bytes(key.credential)) for key in keys]
        if not credentials:
            return passkeys.fail(403)
        options, state = passkeys.server_for(site).authenticate_begin(credentials=credentials,
            user_verification=UserVerificationRequirement.REQUIRED)
        state["guard_generation"] = str(guard.generation)
        state["guard_child"] = child.pk if child else None
        return passkeys.new_challenge(request, "guard", site, options, state, security)
    except (ValueError, TypeError, KeyError, AttributeError, ParentSecurity.DoesNotExist):
        return passkeys.fail()

@never_cache
@login_required
@require_POST
def unlock_finish(request):
    if not passkeys.allowed(request, "guard-finish"):
        return passkeys.fail(429)
    try:
        site, data = passkeys.origin(request), passkeys.payload(request)
        item = passkeys.consume(request, data, "guard", site)
        if item.user_id != request.user.pk:
            return passkeys.fail(403)
        response, raw_id = passkeys.response_object(data, AuthenticationResponse)
        with transaction.atomic():
            key = ParentPasskey.objects.select_for_update().get(user=request.user,
                credential_hash=hashlib.sha256(raw_id).hexdigest(), origin=site)
            security = ParentSecurity.objects.select_for_update().get(user=request.user)
            guard = guard_for(request, lock=True)
            if (guard is None or str(guard.generation) != item.state["guard_generation"]
                    or security.session_epoch != item.epoch or request.session.get(EPOCH_KEY, 0) != item.epoch):
                return passkeys.fail(403)
            handle = response.response.user_handle
            if handle is not None and handle != security.handle.bytes:
                return passkeys.fail(403)
            passkeys.server_for(site).authenticate_complete(item.state,
                [AttestedCredentialData(bytes(key.credential))], response)
            count = response.response.authenticator_data.counter
            if key.counter and count and count <= key.counter:
                return passkeys.fail(403)
            key.counter = max(key.counter, count)
            key.last_used = timezone.now()
            key.save(update_fields=["counter", "last_used"])
            child = scoped_child(request, item.state.get("guard_child"))
            if item.state.get("guard_child") and (child is None or not guard.confirm_unlimited):
                return passkeys.fail(403)
            now = timezone.now()
            guard.deadline = now + timedelta(minutes=guard.minutes or 1)
            guard.generation = uuid.uuid4()
            guard.unlimited_child = child
            guard.unlimited_until = now + timedelta(seconds=60) if child else None
            guard.save(update_fields=["deadline", "generation", "unlimited_child", "unlimited_until"])
        return JsonResponse({"ok": True, "redirect": passkeys.safe_next(data.get("next"))})
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, AssertionError,
            ParentPasskey.DoesNotExist, ParentSecurity.DoesNotExist):
        return passkeys.fail()

def authorize_adjustment(request, child, action):
    """Recheck under row lock and consume one child-specific confirmation."""
    with transaction.atomic():
        guard = guard_for(request, lock=True)
        if not unlocked(guard):
            return blocked_response(request)
        if guard and guard.confirm_unlimited and action == "unlimited":
            if guard.unlimited_child_id != child.pk or not guard.unlimited_until or guard.unlimited_until <= timezone.now():
                return blocked_response(request, child)
            guard.unlimited_child = None
            guard.unlimited_until = None
            guard.save(update_fields=["unlimited_child", "unlimited_until"])
    return None
