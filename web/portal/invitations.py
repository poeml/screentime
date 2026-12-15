# SPDX-License-Identifier: GPL-3.0-or-later
"""Invite-only enrollment and family membership administration."""
import hashlib
import re
import secrets
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST, require_http_methods

from . import passkeys
from .device_pair import limited
from .models import Family, ParentInvitation, ParentMembership
from .security import set_duration

SESSION_INVITE = "zeitfarm_pending_invite"
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
LIFETIME = timedelta(hours=24)
MAX_OPEN = 5

def digest(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()

def active_invitations():
    return ParentInvitation.objects.filter(revoked=False, accepted_at__isnull=True,
                                           expires_at__gt=timezone.now())

def is_manager(family, user):
    return ParentMembership.objects.filter(family=family, user=user, manage_members=True,
                                           user__is_active=True).exists()

def valid_invitation(token_hash):
    if not isinstance(token_hash, str) or not re.fullmatch(r"[a-f0-9]{64}", token_hash):
        return None
    invite = active_invitations().select_related("family", "inviter").filter(token_hash=token_hash).first()
    if invite and is_manager(invite.family, invite.inviter):
        return invite
    return None

def manager_family(request, pk):
    return get_object_or_404(Family.objects.filter(parentmembership__user=request.user,
                                                   parentmembership__manage_members=True), pk=pk)

def permitted(request, scope):
    return (request.is_secure() and
            not limited("invitation:" + scope + ":ip:" + request.META.get("REMOTE_ADDR", ""), 30) and
            not limited("invitation:" + scope + ":global", 300))

def password_ok(request, purpose):
    return permitted(request, purpose) and passkeys.password_confirmed(request)

@never_cache
@login_required
@require_POST
def create(request, pk):
    family = manager_family(request, pk)
    if not password_ok(request, "create"):
        messages.error(request, _("Confirm your current password over HTTPS."))
        return redirect("families")
    with transaction.atomic():
        family = Family.objects.select_for_update().get(pk=family.pk)
        if not is_manager(family, request.user):
            raise Http404
        if active_invitations().filter(family=family).count() >= MAX_OPEN:
            messages.error(request, _("There are already five open invitations. Revoke one first."))
            return redirect("families")
        token = secrets.token_urlsafe(32)
        invite = ParentInvitation.objects.create(family=family, inviter=request.user,
            token_hash=digest(token), expires_at=timezone.now() + LIFETIME,
            manage_members=request.POST.get("manage_members") == "yes")
    # Fragment is not sent in HTTP requests or Referer headers. Only shown once.
    url = request.build_absolute_uri(reverse("invitation")) + "#" + token
    return render(request, "portal/invitation_created.html", {"invite":invite, "invite_url":url})

@never_cache
@login_required
@require_POST
def revoke(request, pk, invite_pk):
    family = manager_family(request, pk)
    if not password_ok(request, "revoke"):
        messages.error(request, _("Confirm your current password over HTTPS."))
        return redirect("families")
    with transaction.atomic():
        family = Family.objects.select_for_update().get(pk=family.pk)
        if not is_manager(family, request.user):
            raise Http404
        get_object_or_404(ParentInvitation, family=family, pk=invite_pk)
        active_invitations().filter(family=family, pk=invite_pk).update(revoked=True)
    return redirect("families")

class InvitationSignupForm(UserCreationForm):
    class Meta(UserCreationForm.Meta):
        fields = ("username", "first_name")

@never_cache
@require_http_methods(["GET", "POST"])
def invitation(request):
    if not request.is_secure():
        return render(request, "portal/invitation.html", {"https_required":True}, status=403)
    form = InvitationSignupForm()
    if request.method == "POST":
        action = request.POST.get("action")
        if not permitted(request, "accept"):
            return render(request, "portal/invitation.html", {"slow_down":True}, status=429)
        if action == "preview":
            token = request.POST.get("token", "")
            candidate = valid_invitation(digest(token)) if TOKEN.fullmatch(token) else None
            request.session.pop(SESSION_INVITE, None)
            if candidate is None:
                messages.error(request, _("This invitation is invalid, expired or already used."))
            else:
                request.session[SESSION_INVITE] = candidate.token_hash
            return redirect("invitation")
        if action == "forget":
            request.session.pop(SESSION_INVITE, None)
            return redirect("invitation")
        if action not in ("join", "signup"):
            return render(request, "portal/invitation.html", status=400)
        invite = valid_invitation(request.session.get(SESSION_INVITE))
        if invite is None:
            messages.error(request, _("This invitation is invalid, expired or already used."))
            return redirect("invitation")
        if action == "signup":
            if request.user.is_authenticated:
                return redirect("invitation")
            form = InvitationSignupForm(request.POST)
            if not form.is_valid():
                return render(request, "portal/invitation.html", {"invite":invite,"form":form}, status=400)
        elif not request.user.is_authenticated or not passkeys.password_confirmed(request):
            messages.error(request, _("Confirm your current password."))
            return redirect("invitation")
        try:
            with transaction.atomic():
                # All membership operations serialize on the same family row.
                family = Family.objects.select_for_update().get(pk=invite.family_id)
                invite = active_invitations().select_for_update().filter(pk=invite.pk, family=family).first()
                if invite is None or not is_manager(family, invite.inviter):
                    messages.error(request, _("This invitation is invalid, expired or already used."))
                    return redirect("invitation")
                if action == "signup":
                    user = form.save()
                else:
                    user = request.user
                if ParentMembership.objects.filter(family=family, user=user).exists():
                    messages.error(request, _("You are already a member of this family."))
                    return redirect("invitation")
                ParentMembership.objects.create(family=family, user=user, manage_members=invite.manage_members)
                invite.accepted_by = user
                invite.accepted_at = timezone.now()
                invite.save(update_fields=["accepted_by","accepted_at"])
        except IntegrityError:
            messages.error(request, _("Could not create the membership. Try again."))
            return redirect("invitation")
        request.session.pop(SESSION_INVITE, None)
        if action == "signup":
            login(request, user, backend="django.contrib.auth.backends.ModelBackend")
            set_duration(request, False)
        messages.success(request, _("You have joined the family."))
        return redirect("families")
    invite = valid_invitation(request.session.get(SESSION_INVITE))
    return render(request, "portal/invitation.html", {"invite":invite, "form":form})

@never_cache
@login_required
@require_POST
def remove_member(request, pk, membership_pk):
    family = get_object_or_404(Family.objects.filter(parentmembership__user=request.user), pk=pk)
    if not password_ok(request, "remove"):
        messages.error(request, _("Confirm your current password over HTTPS."))
        return redirect("families")
    with transaction.atomic():
        family = Family.objects.select_for_update().get(pk=family.pk)
        own = get_object_or_404(ParentMembership, family=family, user=request.user)
        member = get_object_or_404(ParentMembership, family=family, pk=membership_pk)
        if member.pk != own.pk and not own.manage_members:
            raise Http404
        if member.manage_members and not ParentMembership.objects.filter(
                family=family, manage_members=True, user__is_active=True).exclude(pk=member.pk).exists():
            messages.error(request, _("The last family administrator cannot be removed."))
            return redirect("families")
        active_invitations().filter(family=family, inviter=member.user).update(revoked=True)
        member.delete()
    messages.success(request, _("Family membership removed."))
    return redirect("families")


@never_cache
@login_required
@require_POST
def change_role(request, pk, membership_pk):
    family = manager_family(request, pk)
    role = request.POST.get("role")
    if role not in ("administrator", "parent"):
        messages.error(request, _("Invalid family role."))
        return redirect("families")
    if not password_ok(request, "role"):
        messages.error(request, _("Confirm your current password over HTTPS."))
        return redirect("families")
    with transaction.atomic():
        family = Family.objects.select_for_update().get(pk=family.pk)
        if not is_manager(family, request.user):
            raise Http404
        member = get_object_or_404(ParentMembership, family=family, pk=membership_pk)
        manage = role == "administrator"
        if manage == member.manage_members:
            return redirect("families")
        if not manage and not ParentMembership.objects.filter(
                family=family, manage_members=True, user__is_active=True).exclude(pk=member.pk).exists():
            messages.error(request, _("The last family administrator must keep administrator rights."))
            return redirect("families")
        if manage and not member.user.is_active:
            messages.error(request, _("An inactive account cannot become a family administrator."))
            return redirect("families")
        member.manage_members = manage
        member.save(update_fields=["manage_members"])
        if not manage:
            # Previously issued bearer links cannot retain delegated powers.
            active_invitations().filter(family=family, inviter=member.user).update(revoked=True)
    messages.success(request, _("Family role changed."))
    return redirect("families")
