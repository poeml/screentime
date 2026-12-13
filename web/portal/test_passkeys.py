# SPDX-License-Identifier: GPL-3.0-or-later
"""Real P-256 signatures and synthetic authenticator data; no mocked verifier."""
import hashlib
import json
from datetime import timedelta
from django.contrib.auth import get_user_model
from django.test import TestCase, Client, override_settings
from django.urls import reverse
from django.utils import timezone
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fido2.cose import ES256
from fido2.utils import websafe_encode
from fido2.webauthn import AttestationObject, AttestedCredentialData, AuthenticatorData, CollectedClientData
from .models import ParentPasskey, ParentSecurity, PasskeyChallenge
from .security import SHORT_SESSION, REMEMBER_SESSION

@override_settings(ALLOWED_HOSTS=["zeitfarm.example"])
class PasskeyTests(TestCase):
    site = "https://zeitfarm.example"
    host = "zeitfarm.example"
    password = "test-parent-password"

    def setUp(self):
        self.parent = get_user_model().objects.create_user(username="parent", password=self.password)
        self.other = get_user_model().objects.create_user(username="other", password=self.password)
        self.client.force_login(self.parent)
        self.private = ec.generate_private_key(ec.SECP256R1())
        self.credential_id = b"synthetic-test-credential"
        self.data = AttestedCredentialData.create(b"\0"*16, self.credential_id,
                                                  ES256.from_cryptography_key(self.private.public_key()))
        self.rp_hash = hashlib.sha256(self.host.encode()).digest()

    def post(self, name, data, client=None, secure=True):
        return (client or self.client).post(reverse(name), json.dumps(data),
            content_type="application/json", secure=secure, HTTP_HOST=self.host)

    def start_registration(self):
        r = self.post("passkey_register_start", {"password": self.password})
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    def credential(self, challenge, kind, uv=True, origin=None, counter=1, handle=None):
        client_data = CollectedClientData.create(kind, challenge, origin or self.site)
        flags = AuthenticatorData.FLAG.UP | (AuthenticatorData.FLAG.UV if uv else 0)
        if kind == "webauthn.create":
            auth = AuthenticatorData.create(self.rp_hash, flags | AuthenticatorData.FLAG.AT,
                                            counter, self.data)
            response = {"clientDataJSON": websafe_encode(client_data),
                        "attestationObject": websafe_encode(AttestationObject.create("none", auth, {}))}
        else:
            auth = AuthenticatorData.create(self.rp_hash, flags, counter)
            signature = self.private.sign(bytes(auth) + client_data.hash, ec.ECDSA(hashes.SHA256()))
            response = {"clientDataJSON": websafe_encode(client_data),
                        "authenticatorData": websafe_encode(auth), "signature": websafe_encode(signature),
                        "userHandle": websafe_encode(handle) if handle is not None else None}
        identifier = websafe_encode(self.credential_id)
        return {"id": identifier, "rawId": identifier, "type": "public-key", "response": response}

    def finish_registration(self, start, **kwargs):
        return self.post("passkey_register_finish", {"challenge_id": start["challenge_id"], "name":"Test key",
            "credential": self.credential(start["options"]["publicKey"]["challenge"], "webauthn.create", **kwargs)})

    def enroll(self):
        result = self.finish_registration(self.start_registration())
        self.assertEqual(result.status_code, 200, result.content)
        return ParentPasskey.objects.get(user=self.parent)

    def assertion(self, browser, **kwargs):
        r = self.post("passkey_login_start", {}, client=browser)
        self.assertEqual(r.status_code, 200, r.content)
        start = r.json()
        handle = ParentSecurity.objects.get(user=self.parent).handle.bytes
        return {"challenge_id":start["challenge_id"], "credential":self.credential(
            start["options"]["publicKey"]["challenge"], "webauthn.get", handle=kwargs.pop("handle", handle), **kwargs),
            "remember":True, "next":"https://evil.example/"}

    def test_registration_login_and_replay(self):
        self.enroll()
        browser = Client()
        data = self.assertion(browser, counter=2)
        r = self.post("passkey_login_finish", data, client=browser)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["redirect"], "/")
        self.assertEqual(browser.session["_auth_user_id"], str(self.parent.pk))
        self.assertEqual(browser.session.get_expiry_age(), REMEMBER_SESSION)
        self.assertIsNotNone(ParentPasskey.objects.get().last_used)
        self.assertEqual(self.post("passkey_login_finish", data, client=browser).status_code, 409)
        self.assertFalse(PasskeyChallenge.objects.filter(pk=data["challenge_id"]).exists())

    def test_registration_requires_password_https_uv_and_exact_origin(self):
        self.assertEqual(self.post("passkey_register_start", {"password":"wrong"}).status_code, 403)
        self.assertEqual(self.post("passkey_register_start", {"password":self.password}, secure=False).status_code, 400)
        for kwargs in ({"uv":False}, {"origin":"https://other.zeitfarm.example"}):
            self.assertEqual(self.finish_registration(self.start_registration(), **kwargs).status_code, 400)
        self.assertFalse(ParentPasskey.objects.exists())

    def test_expired_and_other_session_challenges(self):
        start = self.start_registration()
        other = Client()
        other.force_login(self.parent)
        data = {"challenge_id":start["challenge_id"],"name":"test",
                "credential":self.credential(start["options"]["publicKey"]["challenge"],"webauthn.create")}
        self.assertEqual(self.post("passkey_register_finish", data, client=other).status_code,400)
        PasskeyChallenge.objects.filter(pk=start["challenge_id"]).update(expires_at=timezone.now()-timedelta(seconds=1))
        self.assertEqual(self.post("passkey_register_finish", data).status_code,400)
        self.assertFalse(ParentPasskey.objects.exists())

    def test_assertions_require_signature_uv_handle_origin_and_counter(self):
        self.enroll()
        for kwargs in ({"uv":False}, {"handle":b"wrong"}, {"origin":"https://other.zeitfarm.example"}, {"counter":1}):
            browser = Client()
            response = self.post("passkey_login_finish", self.assertion(browser, **kwargs), client=browser)
            self.assertIn(response.status_code, (400,403))
            self.assertNotIn("_auth_user_id",browser.session)
        browser = Client()
        data = self.assertion(browser, counter=2)
        data["credential"]["response"]["signature"] = websafe_encode(b"invalid")
        self.assertEqual(self.post("passkey_login_finish", data, client=browser).status_code,400)
        self.assertNotIn("_auth_user_id",browser.session)

    def test_csrf_required(self):
        browser = Client(enforce_csrf_checks=True)
        self.assertEqual(self.post("passkey_login_start", {}, client=browser).status_code,403)

    def test_remove_scoped_and_global_logout(self):
        key = self.enroll()
        other = Client()
        other.force_login(self.other)
        response = other.post(reverse("passkey_remove", args=[key.pk]), {"password":self.password}, secure=True, HTTP_HOST=self.host)
        self.assertEqual(response.status_code,404)
        second = Client()
        second.force_login(self.parent)
        self.client.post(reverse("logout_all"), {"password":self.password},secure=True,HTTP_HOST=self.host)
        r = second.get(reverse("security"), secure=True, HTTP_HOST=self.host)
        self.assertEqual(r.status_code,302)
        self.assertTrue(ParentPasskey.objects.filter(pk=key.pk).exists())
        self.assertNotIn("_auth_user_id",second.session)

    def test_password_login_still_works_and_session_choice(self):
        for remember, seconds in (("", SHORT_SESSION),("yes", REMEMBER_SESSION)):
            browser = Client()
            r = browser.post(reverse("login"), {"username":"parent","password":self.password,"remember":remember},
                             secure=True, HTTP_HOST=self.host)
            self.assertEqual(r.status_code,302)
            self.assertEqual(browser.session.get_expiry_age(),seconds)


    def enable_guard(self, minutes=5, confirm=True):
        response = self.client.post(reverse("app_guard_configure"), {
            "enabled": "yes", "minutes": str(minutes), "password": self.password,
            "confirm_unlimited": "yes" if confirm else ""},
            secure=True, HTTP_HOST=self.host)
        self.assertRedirects(response, reverse("app_unlock"), fetch_redirect_response=False)

    def guard_assertion(self, counter=2, child=None, **kwargs):
        response = self.post("app_unlock_start", {"child": child})
        self.assertEqual(response.status_code, 200, response.content)
        start = response.json()
        handle = ParentSecurity.objects.get(user=self.parent).handle.bytes
        return {"challenge_id": start["challenge_id"], "next": "/",
                "credential": self.credential(start["options"]["publicKey"]["challenge"],
                    "webauthn.get", counter=counter, handle=handle, **kwargs)}

    def test_guard_opt_in_and_session_isolation(self):
        from .models import ParentAppGuard
        second = Client()
        second.force_login(self.parent)
        self.assertFalse(ParentAppGuard.objects.exists())
        self.enroll()
        self.enable_guard()
        self.assertEqual(ParentAppGuard.objects.count(), 1)
        self.assertIsNone(ParentAppGuard.objects.get().deadline)
        locked = self.client.get(reverse("dashboard"), secure=True, HTTP_HOST=self.host)
        self.assertEqual(locked.status_code, 302)
        self.assertTrue(locked["Location"].startswith(reverse("app_unlock")))
        self.assertEqual(second.get(reverse("dashboard"), secure=True, HTTP_HOST=self.host).status_code, 200)
        # Cannot disable protection while locked, even via direct POST.
        response = self.client.post(reverse("app_guard_configure"), {"password": self.password},
                                   secure=True, HTTP_HOST=self.host)
        self.assertEqual(response.status_code, 423)
        self.assertTrue(ParentAppGuard.objects.exists())
        result = self.post("app_unlock_finish", self.guard_assertion())
        self.assertEqual(result.status_code, 200, result.content)
        self.assertEqual(self.client.get(reverse("dashboard"), secure=True, HTTP_HOST=self.host).status_code, 200)

    def test_guard_refuses_direct_mutations_and_poll_does_not_extend(self):
        from unittest.mock import patch
        from .models import ParentAppGuard, Family, ParentMembership, ChildAccount
        family = Family.objects.create(name="Family")
        ParentMembership.objects.create(family=family, user=self.parent)
        child = ChildAccount.objects.create(family=family, name="Child", ledger_child_id="child")
        self.enroll()
        self.enable_guard()
        with patch("portal.views.ledger.adjust") as adjust:
            for endpoint, data in (("credit", {"minutes": 5}), ("adjust", {"action": "unlimited"})):
                result = self.client.post(reverse(endpoint, args=[child.pk]), data, secure=True,
                                          HTTP_HOST=self.host, HTTP_ACCEPT="application/json")
                self.assertEqual(result.status_code, 423)
            adjust.assert_not_called()
        self.assertEqual(self.post("app_unlock_finish", self.guard_assertion()).status_code, 200)
        deadline = ParentAppGuard.objects.get().deadline
        for _ in range(3):
            self.assertFalse(self.client.get(reverse("app_guard_status"), secure=True,
                                            HTTP_HOST=self.host).json()["locked"])
        self.assertEqual(ParentAppGuard.objects.get().deadline, deadline)
        ParentAppGuard.objects.update(deadline=timezone.now()-timedelta(seconds=1))
        self.assertEqual(self.client.get(reverse("account_state", args=[child.pk]), secure=True,
                                        HTTP_HOST=self.host, HTTP_ACCEPT="application/json").status_code, 423)

    def test_guard_verification_replay_and_new_lock_invalidates_challenge(self):
        self.enroll()
        self.enable_guard(minutes=0)
        data = self.guard_assertion()
        self.assertEqual(self.client.post(reverse("app_lock"), secure=True, HTTP_HOST=self.host,
                                          HTTP_ACCEPT="application/json").status_code, 200)
        self.assertEqual(self.post("app_unlock_finish", data).status_code, 403)
        self.assertEqual(self.post("app_unlock_finish", self.guard_assertion(uv=False)).status_code, 400)
        data = self.guard_assertion()
        self.assertEqual(self.post("app_unlock_finish", data).status_code, 200)
        self.assertEqual(self.post("app_unlock_finish", data).status_code, 400)
        self.assertLessEqual(self.client.get(reverse("app_guard_status"), secure=True,
                            HTTP_HOST=self.host).json()["remaining"], 60)

    def test_unlimited_step_up_is_bound_to_child_and_consumed(self):
        import uuid
        from unittest.mock import patch
        from .models import Family, ParentMembership, ChildAccount, ParentAppGuard
        family = Family.objects.create(name="Family")
        ParentMembership.objects.create(family=family, user=self.parent)
        a = ChildAccount.objects.create(family=family, name="A", ledger_child_id="a")
        b = ChildAccount.objects.create(family=family, name="B", ledger_child_id="b")
        self.enroll()
        self.enable_guard()
        self.assertEqual(self.post("app_unlock_finish", self.guard_assertion()).status_code, 200)
        def unlimited(child):
            return self.client.post(reverse("adjust", args=[child.pk]),
                {"action": "unlimited", "operation": str(uuid.uuid4())},
                secure=True, HTTP_HOST=self.host, HTTP_ACCEPT="application/json")
        with patch("portal.views.ledger.adjust", return_value={"pending":False}) as adjust:
            self.assertEqual(unlimited(a).status_code, 423)
            self.assertEqual(self.post("app_unlock_finish", self.guard_assertion(counter=3, child=a.pk)).status_code, 200)
            self.assertEqual(unlimited(b).status_code, 423)
            adjust.assert_not_called()
            self.assertEqual(unlimited(a).status_code, 302)
            adjust.assert_called_once()
            self.assertIsNone(ParentAppGuard.objects.get().unlimited_child)
            self.assertEqual(unlimited(a).status_code, 423)

    def test_guard_logout_cascades_and_new_session_is_unprotected(self):
        from .models import ParentAppGuard
        self.enroll()
        self.enable_guard()
        self.client.post(reverse("logout"), secure=True, HTTP_HOST=self.host)
        self.assertFalse(ParentAppGuard.objects.exists())
        response = self.client.post(reverse("login"), {"username":"parent","password":self.password},
                                    secure=True, HTTP_HOST=self.host)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.get(reverse("dashboard"), secure=True, HTTP_HOST=self.host).status_code, 200)
