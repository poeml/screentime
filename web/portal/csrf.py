# SPDX-License-Identifier: GPL-3.0-or-later
"""Safe recovery from rejected browser writes; never replay a POST."""
import logging

from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import render
from django.urls import reverse
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

log = logging.getLogger("portal.csrf")


def session_marker(request):
    """Non-credential binding of a rendered page to its authenticated session."""
    if not request.user.is_authenticated:
        return "anonymous"
    return salted_hmac("zeitfarm.browser-session",
                       f"{request.user.pk}:{request.session.session_key}",
                       algorithm="sha256").hexdigest()


def browser_state(request):
    return {"session_marker": session_marker(request), "csrf_token": get_token(request)}


@never_cache
@require_GET
def csrf_status(request):
    return JsonResponse(browser_state(request))


def reason_category(reason):
    # The original reason can include an attacker-controlled Origin or Referer.
    # Log only fixed categories, never cookies, tokens, URLs or header values.
    reason = reason.lower()
    if reason.startswith("origin checking failed"):
        return "origin"
    if reason.startswith("referer checking failed"):
        return "referer"
    if reason.startswith("csrf cookie"):
        return "cookie"
    if reason.startswith("csrf token missing"):
        return "missing_token"
    if reason.startswith("csrf token"):
        return "invalid_token"
    return "other"


@never_cache
def csrf_failure(request, reason=""):
    match = request.resolver_match
    log.warning("CSRF rejected (%s) method=%s view=%s", reason_category(reason),
                request.method, match.view_name if match else "unknown")
    if (request.headers.get("Accept") == "application/json"
            or request.headers.get("X-Zeitfarm-Fragment") == "1"
            or request.content_type == "application/json"):
        return JsonResponse({"error": "csrf_failed", "recovery_url": reverse("csrf_recovery")},
                            status=403)
    return render(request, "portal/csrf_failure.html", status=403)


@never_cache
@require_GET
def csrf_recovery(request):
    return render(request, "portal/csrf_failure.html")
