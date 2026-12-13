# SPDX-License-Identifier: GPL-3.0-or-later
"""WebAuthn using Yubico's verifier; no biometric data or private keys."""
import hashlib
import json
import re
import uuid
from collections.abc import Mapping
from datetime import timedelta
from urllib.parse import urlsplit

from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from fido2.server import Fido2Server
from fido2.utils import websafe_decode
from fido2.webauthn import (AttestedCredentialData, PublicKeyCredentialRpEntity,
                            PublicKeyCredentialUserEntity, UserVerificationRequirement,
                            ResidentKeyRequirement, CollectedClientData,
                            AuthenticationResponse, RegistrationResponse)
try:
    from fido2.features import webauthn_json_mapping
except ImportError:  # fido2 >= 2: JSON mapping is standard
    pass
else:
    webauthn_json_mapping.enabled = True

from .device_pair import limited
from .models import ParentSecurity, ParentPasskey, PasskeyChallenge
from .security import EPOCH_KEY, set_duration

LIFETIME = timedelta(minutes=2)
MAX_KEYS = 20

def fail(status=400):
    return JsonResponse({"error": str(_("Passkey operation failed. Try again or use your password."))}, status=status)

def origin(request):
    if not request.is_secure():
        raise ValueError("HTTPS required")
    parsed = urlsplit("https://" + request.get_host().lower())
    host = parsed.hostname or ""
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", host) or "." not in host:
        raise ValueError("DNS hostname required")
    port = parsed.port
    return "https://" + host + (":" + str(port) if port not in (443, None) else "")

def server_for(site):
    rp = PublicKeyCredentialRpEntity(name="Zeitfarm", id=urlsplit(site).hostname)
    server = Fido2Server(rp, verify_origin=lambda value: value == site)
    server.timeout = 120000
    return server

def payload(request):
    if request.content_type != "application/json" or not 0 < int(request.META.get("CONTENT_LENGTH", "0")) <= 65536:
        raise ValueError
    data = json.loads(request.body)
    if not isinstance(data, dict):
        raise ValueError
    return data

def session_binding(request):
    if not request.session.session_key:
        request.session.create()
    return salted_hmac("zeitfarm.passkey.session", request.session.session_key).hexdigest()

def allowed(request, purpose):
    return not (limited("passkey:" + purpose + ":ip:" + request.META.get("REMOTE_ADDR", ""), 30)
                or limited("passkey:" + purpose + ":global", 300))

def json_mapping(value):
    if isinstance(value, Mapping):
        return {key: json_mapping(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [json_mapping(item) for item in value]
    return value

def new_challenge(request, purpose, site, options, state, security=None):
    binding = session_binding(request)
    now = timezone.now()
    PasskeyChallenge.objects.filter(expires_at__lte=now).delete()
    challenge = PasskeyChallenge.objects.create(
        session_hash=binding, purpose=purpose, origin=site, state=json_mapping(state),
        user=security.user if security else None, epoch=security.session_epoch if security else 0,
        expires_at=now + LIFETIME)
    return JsonResponse({"challenge_id": str(challenge.pk), "options": json_mapping(options)})

def consume(request, data, purpose, site):
    challenge_id = uuid.UUID(data["challenge_id"])
    binding = session_binding(request)
    with transaction.atomic():
        item = PasskeyChallenge.objects.select_for_update().filter(
            pk=challenge_id, session_hash=binding, purpose=purpose, origin=site).first()
        if item is None:
            raise ValueError
        item.delete()  # commit consumption before cryptographic verification
    if item.expires_at <= timezone.now():
        raise ValueError
    return item

def response_object(data, cls):
    raw = data["credential"]
    if not isinstance(raw, dict) or raw.get("type") != "public-key":
        raise ValueError
    if raw.get("id") != raw.get("rawId"):
        raise ValueError
    if not isinstance(raw["id"], str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,2048}", raw["id"]):
        raise ValueError
    client = CollectedClientData(websafe_decode(raw["response"]["clientDataJSON"]))
    if client.cross_origin:
        raise ValueError
    return cls.from_dict(raw), websafe_decode(raw["rawId"])

@never_cache
@login_required
@require_GET
def settings_page(request):
    return render(request, "portal/security.html", {
        "passkeys": ParentPasskey.objects.filter(user=request.user).order_by("created_at"),
    })

@never_cache
@login_required
@require_POST
def register_start(request):
    if not allowed(request, "register"):
        return fail(429)
    try:
        site, data = origin(request), payload(request)
        password = data["password"]
        if not isinstance(password, str) or len(password) > 1024 or not request.user.check_password(password):
            return fail(403)
        security, _created = ParentSecurity.objects.get_or_create(user=request.user)
        if request.session.get(EPOCH_KEY, 0) != security.session_epoch:
            return fail(403)
        keys = ParentPasskey.objects.filter(user=request.user)
        if keys.count() >= MAX_KEYS:
            return fail(409)
        existing = [AttestedCredentialData(bytes(k.credential)) for k in keys.filter(origin=site)]
        options, state = server_for(site).register_begin(
            PublicKeyCredentialUserEntity(name=request.user.get_username(),
                id=security.handle.bytes, display_name=request.user.get_full_name() or request.user.get_username()),
            credentials=existing, resident_key_requirement=ResidentKeyRequirement.REQUIRED,
            user_verification=UserVerificationRequirement.REQUIRED)
        return new_challenge(request, "register", site, options, state, security)
    except (ValueError, TypeError, KeyError, AttributeError):
        return fail()

@never_cache
@login_required
@require_POST
def register_finish(request):
    if not allowed(request, "register-finish"):
        return fail(429)
    try:
        site, data = origin(request), payload(request)
        item = consume(request, data, "register", site)
        if item.user_id != request.user.pk:
            return fail(403)
        name = data["name"].strip()
        if not 1 <= len(name) <= 100 or not name.isprintable():
            raise ValueError
        response, raw_id = response_object(data, RegistrationResponse)
        verified = server_for(site).register_complete(item.state, response)
        credential = verified.credential_data
        if credential is None or credential.credential_id != raw_id:
            raise ValueError
        with transaction.atomic():
            security = ParentSecurity.objects.select_for_update().get(user=request.user)
            if security.session_epoch != item.epoch or request.session.get(EPOCH_KEY, 0) != item.epoch:
                return fail(403)
            if ParentPasskey.objects.filter(user=request.user).count() >= MAX_KEYS:
                return fail(409)
            ParentPasskey.objects.create(user=request.user, origin=site, name=name,
                credential_hash=hashlib.sha256(raw_id).hexdigest(), credential=bytes(credential),
                counter=verified.counter)
        return JsonResponse({"ok": True, "redirect": reverse("security")})
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, IntegrityError, AssertionError, ParentSecurity.DoesNotExist):
        return fail()

@never_cache
@require_POST
def login_start(request):
    if request.user.is_authenticated:
        return fail(409)
    if not allowed(request, "login"):
        return fail(429)
    try:
        site = origin(request)
        payload(request)
        options, state = server_for(site).authenticate_begin(user_verification=UserVerificationRequirement.REQUIRED)
        return new_challenge(request, "login", site, options, state)
    except (ValueError, TypeError, KeyError, AttributeError):
        return fail()

def safe_next(value):
    # Only a relative URL in this installation, never an external redirect.
    prefix = reverse("dashboard")
    if isinstance(value, str) and value.startswith(prefix) and not value.startswith("//") and "\\" not in value and not any(ord(c) < 32 for c in value):
        parsed = urlsplit(value)
        if not parsed.scheme and not parsed.netloc and not any(c in parsed.path.lower() for c in ("%2f", "%5c", "%2e")) and ".." not in parsed.path.split("/"):
            return value
    return prefix

@never_cache
@require_POST
def login_finish(request):
    if request.user.is_authenticated:
        return fail(409)
    if not allowed(request, "login-finish"):
        return fail(429)
    try:
        site, data = origin(request), payload(request)
        item = consume(request, data, "login", site)
        response, raw_id = response_object(data, AuthenticationResponse)
        with transaction.atomic():
            key = ParentPasskey.objects.select_for_update().select_related("user").get(
                credential_hash=hashlib.sha256(raw_id).hexdigest(), origin=site)
            user = key.user
            if not user.is_active:
                return fail(403)
            security = ParentSecurity.objects.select_for_update().get(user=user)
            handle = response.response.user_handle
            if handle is None or not constant_time_compare(handle, security.handle.bytes):
                return fail(403)
            server_for(site).authenticate_complete(item.state, [AttestedCredentialData(bytes(key.credential))], response)
            count = response.response.authenticator_data.counter
            if key.counter and count and count <= key.counter:
                return fail(403)
            key.counter = max(key.counter, count)
            key.last_used = timezone.now()
            key.save(update_fields=["counter", "last_used"])
            login(request, user, backend="django.contrib.auth.backends.ModelBackend")
            set_duration(request, data.get("remember") is True)
        return JsonResponse({"ok": True, "redirect": safe_next(data.get("next"))})
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, AssertionError,
            ParentPasskey.DoesNotExist, ParentSecurity.DoesNotExist):
        return fail()

def password_confirmed(request):
    password = request.POST.get("password", "")
    return len(password) <= 1024 and request.user.check_password(password)

@never_cache
@login_required
@require_POST
def remove(request, pk):
    if not allowed(request, "remove") or not password_confirmed(request):
        messages.error(request, _("Confirm your current password."))
        return redirect("security")
    key = get_object_or_404(ParentPasskey, pk=pk, user=request.user)
    key.delete()
    messages.success(request, _("Passkey removed. Existing sessions remain signed in."))
    return redirect("security")

@never_cache
@login_required
@require_POST
def logout_all(request):
    if not allowed(request, "logout-all") or not password_confirmed(request):
        messages.error(request, _("Confirm your current password."))
        return redirect("security")
    with transaction.atomic():
        security, _created = ParentSecurity.objects.select_for_update().get_or_create(user=request.user)
        security.session_epoch += 1
        security.save(update_fields=["session_epoch"])
        PasskeyChallenge.objects.filter(user=request.user).delete()
    logout(request)
    messages.success(request, _("Signed out on all devices."))
    return redirect("login")
