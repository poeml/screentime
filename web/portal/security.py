# SPDX-License-Identifier: GPL-3.0-or-later
"""Parent session policy, separate from device authentication."""
from django.contrib.auth import logout
from django.contrib.auth.signals import user_logged_in
from django.contrib.auth.views import LoginView
from django.dispatch import receiver
from django.http import HttpResponse
from django.utils.deprecation import MiddlewareMixin
from django.utils.translation import gettext as _
from .models import ParentSecurity

SHORT_SESSION = 12 * 60 * 60
REMEMBER_SESSION = 30 * 24 * 60 * 60
EPOCH_KEY = "zeitfarm_session_epoch"

def epoch(user):
    value = ParentSecurity.objects.filter(user=user).values_list("session_epoch", flat=True).first()
    return value if value is not None else 0

@receiver(user_logged_in, dispatch_uid="zeitfarm_session_epoch")
def stamp_login(sender, request, user, **kwargs):
    if request is not None:
        request.session[EPOCH_KEY] = epoch(user)

def set_duration(request, remember):
    request.session.set_expiry(REMEMBER_SESSION if remember else SHORT_SESSION)

class PasswordThrottle(MiddlewareMixin):
    """Both password forms share limits across workers, after CSRF checks."""
    def process_view(self, request, view_func, view_args, view_kwargs):
        if request.method != "POST" or request.resolver_match.view_name not in ("login", "admin:login"):
            return None
        from .device_pair import limited
        ip = request.META.get("REMOTE_ADDR", "")
        user = request.POST.get("username", "").strip().casefold()
        if (limited("password:ip:" + ip, 30) or
                limited("password:pair:" + ip + "/" + user, 6)):
            return HttpResponse(_("Too many attempts. Try again later."), status=429,
                                headers={"Retry-After": "60", "Cache-Control": "no-store"})
        return None


class ParentLoginView(LoginView):
    def form_valid(self, form):
        response = super().form_valid(form)
        set_duration(self.request, self.request.POST.get("remember") == "yes")
        return response

class SessionEpochMiddleware:
    """Old sessions without an epoch remain valid until explicit global logout."""
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated and request.session.get(EPOCH_KEY, 0) != epoch(request.user):
            logout(request)
        return self.get_response(request)
