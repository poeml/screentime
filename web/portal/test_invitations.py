# SPDX-License-Identifier: GPL-3.0-or-later
from datetime import timedelta
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from .models import Family, ParentMembership, ParentInvitation, ChildAccount

@override_settings(ALLOWED_HOSTS=["zeitfarm.example"])
class InvitationTests(TestCase):
    password = "parent-test-password-938"
    host = "zeitfarm.example"

    def setUp(self):
        User = get_user_model()
        self.owner = User.objects.create_user(username="owner", password=self.password)
        self.other = User.objects.create_user(username="other", password=self.password)
        self.family = Family.objects.create(name="Our family")
        self.foreign = Family.objects.create(name="Other family")
        self.membership = ParentMembership.objects.create(family=self.family, user=self.owner)
        ParentMembership.objects.create(family=self.foreign, user=self.other)
        self.client.force_login(self.owner)

    def send(self, browser, name, data=None, args=None, secure=True):
        return browser.post(reverse(name, args=args), data or {}, secure=secure, HTTP_HOST=self.host)

    def issue(self, manager=False):
        result = self.send(self.client, "invite_create", {"password":self.password,
            "manage_members":"yes" if manager else ""}, [self.family.pk])
        self.assertEqual(result.status_code, 200, result.content)
        link = result.context["invite_url"]
        self.assertTrue(link.startswith("https://" + self.host + reverse("invitation") + "#"))
        token = link.split("#", 1)[1]
        invite = result.context["invite"]
        self.assertNotEqual(token, invite.token_hash)
        self.assertEqual(len(token), 43)
        self.assertIn("no-store", result["Cache-Control"])
        return invite, token

    def preview(self, browser, token):
        return self.send(browser, "invitation", {"action":"preview","token":token})

    def signup(self, browser, name="newparent"):
        return self.send(browser, "invitation", {"action":"signup", "username":name,
            "first_name":"New parent", "password1":self.password, "password2":self.password})

    def test_invite_new_parent_and_share_existing_family(self):
        invite, token = self.issue()
        child = ChildAccount.objects.create(family=self.family, name="Child", ledger_child_id="child")
        browser = Client()
        self.assertEqual(self.preview(browser, token).status_code,302)
        page = browser.get(reverse("invitation"),secure=True,HTTP_HOST=self.host)
        self.assertContains(page, self.family.name)
        self.assertEqual(self.signup(browser).status_code,302)
        user = get_user_model().objects.get(username="newparent")
        member = ParentMembership.objects.get(family=self.family,user=user)
        self.assertFalse(member.manage_members)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        invite.refresh_from_db()
        self.assertEqual(invite.accepted_by, user)
        self.assertIsNotNone(invite.accepted_at)
        self.assertEqual(browser.session["_auth_user_id"],str(user.pk))
        from .views import accessible_children
        self.assertEqual(list(accessible_children(user)),[child])
        self.assertEqual(Family.objects.count(),2)
        replay = Client()
        self.preview(replay,token)
        self.signup(replay,"replay")
        self.assertFalse(get_user_model().objects.filter(username="replay").exists())

    def test_existing_account_login_preserves_preview_and_can_join(self):
        invite, token = self.issue(manager=True)
        browser = Client()
        self.preview(browser,token)
        result = self.send(browser,"login",{"username":"other","password":self.password,"next":reverse("invitation")})
        self.assertEqual(result.status_code,302)
        self.assertEqual(self.send(browser,"invitation",{"action":"join","password":self.password}).status_code,302)
        self.assertTrue(ParentMembership.objects.get(user=self.other,family=self.family).manage_members)
        self.assertTrue(ParentMembership.objects.filter(user=self.other,family=self.foreign).exists())

    def test_no_signup_without_invitation_and_invalid_tokens(self):
        browser = Client()
        self.preview(browser,"x"*43)
        self.signup(browser)
        self.assertFalse(get_user_model().objects.filter(username="newparent").exists())

    def test_expired_or_revoked_after_preview_cannot_be_used(self):
        for state in ("expired","revoked"):
            invite, token = self.issue()
            browser = Client()
            self.preview(browser,token)
            if state == "expired":
                ParentInvitation.objects.filter(pk=invite.pk).update(expires_at=timezone.now()-timedelta(seconds=1))
            else:
                self.send(self.client,"invite_revoke",{"password":self.password},[self.family.pk,invite.pk])
            self.signup(browser)
            self.assertFalse(get_user_model().objects.filter(username="newparent").exists())

    def test_invite_scope_password_https_and_csrf(self):
        for data, secure in (({"password":"wrong"},True),({"password":self.password},False)):
            self.send(self.client,"invite_create",data,[self.family.pk],secure=secure)
        self.assertFalse(ParentInvitation.objects.exists())
        self.assertEqual(self.send(self.client,"invite_create",{"password":self.password},[self.foreign.pk]).status_code,404)
        browser = Client(enforce_csrf_checks=True)
        browser.force_login(self.owner)
        self.assertEqual(self.send(browser,"invite_create",{"password":self.password},[self.family.pk]).status_code,403)
        self.assertEqual(self.send(browser,"invitation",{"action":"preview","token":"x"*43}).status_code,403)

    def test_member_removal_and_last_admin(self):
        member = ParentMembership.objects.create(family=self.family,user=self.other,manage_members=False)
        browser = Client()
        browser.force_login(self.other)
        self.assertEqual(self.send(browser,"invite_create",{"password":self.password},[self.family.pk]).status_code,404)
        self.assertEqual(self.send(browser,"member_remove",{"password":self.password},[self.family.pk,self.membership.pk]).status_code,404)
        self.send(self.client,"member_remove",{"password":self.password},[self.family.pk,self.membership.pk])
        self.assertTrue(ParentMembership.objects.filter(pk=self.membership.pk).exists())
        self.send(self.client,"member_remove",{"password":self.password},[self.family.pk,member.pk])
        self.assertFalse(ParentMembership.objects.filter(pk=member.pk).exists())
        self.assertTrue(get_user_model().objects.filter(pk=self.other.pk).exists())
        self.assertTrue(ParentMembership.objects.filter(family=self.foreign,user=self.other).exists())

    def test_inviter_removal_invalidates_open_invitation(self):
        invite,token = self.issue()
        member = ParentMembership.objects.create(family=self.family,user=self.other,manage_members=True)
        browser = Client()
        self.preview(browser,token)
        self.send(self.client,"member_remove",{"password":self.password},[self.family.pk,self.membership.pk])
        self.signup(browser)
        invite.refresh_from_db()
        self.assertTrue(invite.revoked)
        self.assertFalse(get_user_model().objects.filter(username="newparent").exists())


    def test_role_changes_are_family_scoped_and_require_confirmation(self):
        member = ParentMembership.objects.create(family=self.family, user=self.other, manage_members=False)
        foreign = ParentMembership.objects.get(family=self.foreign, user=self.other)
        data = {"password": self.password, "role": "administrator"}
        args = [self.family.pk, member.pk]
        self.assertEqual(self.send(self.client, "member_role", data, [self.family.pk, foreign.pk]).status_code, 404)
        browser = Client()
        browser.force_login(self.other)
        self.assertEqual(self.send(browser, "member_role", data, args).status_code, 404)
        for wrong, secure in ((dict(data, password="wrong"), True), (data, False),
                              (dict(data, role="superuser"), True)):
            self.send(self.client, "member_role", wrong, args, secure=secure)
            member.refresh_from_db()
            self.assertFalse(member.manage_members)
        csrf_browser = Client(enforce_csrf_checks=True)
        csrf_browser.force_login(self.owner)
        self.assertEqual(self.send(csrf_browser, "member_role", data, args).status_code, 403)
        self.assertEqual(self.client.get(reverse("member_role", args=args), secure=True,
                                        HTTP_HOST=self.host).status_code, 405)
        self.assertEqual(self.send(self.client, "member_role", data, args).status_code, 302)
        member.refresh_from_db()
        self.assertTrue(member.manage_members)
        self.other.refresh_from_db()
        self.assertFalse(self.other.is_staff)
        self.assertFalse(self.other.is_superuser)
        self.assertTrue(self.send(browser, "invite_create", {"password":self.password},
                                  [self.family.pk]).status_code == 200)

    def test_demote_revokes_invites_and_protects_last_active_admin(self):
        invite, token = self.issue()
        args = [self.family.pk, self.membership.pk]
        data = {"password": self.password, "role": "parent"}
        self.send(self.client, "member_role", data, args)
        self.membership.refresh_from_db()
        self.assertTrue(self.membership.manage_members)
        member = ParentMembership.objects.create(family=self.family, user=self.other, manage_members=True)
        self.other.is_active = False
        self.other.save(update_fields=["is_active"])
        self.send(self.client, "member_role", data, args)
        self.membership.refresh_from_db()
        self.assertTrue(self.membership.manage_members)
        self.other.is_active = True
        self.other.save(update_fields=["is_active"])
        self.send(self.client, "member_role", data, args)
        self.membership.refresh_from_db()
        self.assertFalse(self.membership.manage_members)
        invite.refresh_from_db()
        self.assertTrue(invite.revoked)
        self.assertEqual(self.send(self.client, "member_role", {"password":self.password, "role":"administrator"},
                                   args).status_code, 404)
        self.assertTrue(ParentMembership.objects.filter(pk=member.pk, manage_members=True).exists())
        self.assertEqual(ParentMembership.objects.filter(family=self.family).count(), 2)
