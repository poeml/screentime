# Parent authentication

Password login remains available. Passkeys use python-fido2 (Debian 13
1.2; JSON mapping opted in, also supported by 2.x), with discoverable
credentials and user verification required. The exact HTTPS origin and
hostname validated by Django's ALLOWED_HOSTS determine the RP. No
wildcard or subdomain acceptance. Use a canonical hostname; alternate
hostnames require separate registration. Do not expose a trusted reverse
proxy header to untrusted clients.

Registration requires an existing parent session and the current password.
The server stores an opaque stable user handle, credential public-key
material, identifier hash, origin, counter, label and timestamps. No
biometric data or private keys leave the authenticator. Login selects
the stored credential by ID and verifies the user handle, challenge,
origin, RP hash, user presence, user verification and signature. Nonzero
counter regressions are refused; zero-counter synchronized credentials
are allowed. Challenges expire after two minutes and are consumed once
in the database, bound to the session, exact origin and purpose.
CSRF applies to all browser POSTs; per-IP and global limits apply to
passkey endpoints. Password fallback remains protected by Django's normal
authentication; deploy independent password-login rate limiting at the
reverse proxy for public operation.

New sign-ins have a 12-hour expiry, or 30 days by explicit opt-in (Django
session expiry; not an idle-screen lock). The session epoch is checked
on authenticated requests. Global logout requires the current password,
increments the epoch and invalidates earlier sessions on their next
request, without touching child devices or registered passkeys.
In-flight requests may finish; this is not a transactional cancellation
of already authorized actions. Existing sessions keep their prior expiry
until sign-in or logout. Removing a passkey prevents further login with
that key, not sessions already created. Recovery uses the existing password
or the operator's normal account reset.

Portal migration 0007 adds ParentSecurity, ParentPasskey and PasskeyChallenge.
Back up the portal database before upgrading.
Keep the password recovery path and test Safari/iOS standalone, Android,
hardware keys, account loss, multiple workers, proxy origin and PostgreSQL
concurrency before relying on passkeys. A passkey is authentication, not
an OS-level Face ID app lock; a still-authenticated browser remains usable.
No public signup, push notifications or automatic child requests added.


## Optional app protection

Settings / Sign-in & security offers an opt-in gate for the current browser
session, disabled by default. It requires a registered passkey on the
current HTTPS origin and password confirmation to enable or change. The
setting ends with the session (including sign-out); it is not an account-wide
or persistent device preference. A new login must opt in again.

A distinct server-side record references the Django session, and a default-deny
view middleware rejects protected requests before business logic. Device
enrollment endpoints use independent credentials and remain unaffected.
The configured 1/5/15/30-minute period is an absolute freshness window
after WebAuthn verification, not a sliding inactivity timer. Polling does
not extend it. The return-to-app option additionally attempts to lock on
browser visibility transitions, with a one-minute server deadline even if
events are not delivered. Mobile browsers cannot guarantee an OS-level
background transition or prevent screenshots of an already-rendered page.
Ordinary navigation may occasionally trigger a new confirmation. The UI
conceals content while checking or backgrounded, but the server is the
security boundary.

Manual locking and timeout invalidate confirmations; challenges bind the
session, origin, parent, epoch and guard generation. Optional unlimited-use
confirmation is a single-use, child-scoped authorization valid for 60 seconds
within the main deadline. It does not execute the change; the parent repeats
the action explicitly. A 423 rejection is before the mutation; no automatic
replay. Existing in-flight authorized requests may finish. Sign-out always
works, and the password login is a recovery path into a new session.

Portal migration 0008 adds ParentAppGuard (cascade with Django Session).
No authority schema change. Use Django clearsessions periodically to clean
expired sessions and their guard records. Test actual iOS/Android background
behavior; do not hand an unlocked device to children on the assumption of a
native OS app lock.

## Family invitations

Migration 0009 adds membership-administration rights and a ParentInvitation
table. Existing memberships retain administration rights. New invites grant
ordinary parent access unless explicitly marked administrator. All members
retain existing access to child management, balances and device management.
Creation, revocation and membership removal require the current password and
HTTPS; invitations are 256-bit bearer secrets, single-use, expire in 24 hours,
limited to five outstanding per family. Only SHA-256 token hashes are persisted;
the URL fragment is not transmitted as part of the HTTP URL. The recipient
submits it by CSRF-protected POST and the preview digest is stored in the server
session. Family row locks serialize creation, acceptance and removal. Removed
inviter's outstanding invitations are revoked. The last active family admin
cannot be removed through the portal; operators can still manage memberships
in Django admin and must preserve a valid administrator. Removal cuts off
future family-scoped requests, not already authorized in-flight actions.
Share invitation links privately. Family administrators can change roles
after confirming their own password. Demotion revokes outstanding invitations
issued by that administrator. At least one active administrator must remain.
Portal migration 0010 records the parent name for new supported bookings and
permission changes. Automated entries have no inferred parent.

## Recovering an old browser tab

The portal refreshes hidden CSRF fields on return to a visible page and
during account refreshes within the same session. A session change opens
the dashboard afresh. A rejected request is never replayed automatically.
The portal.csrf logger sends warning categories (cookie, missing_token,
invalid_token, origin, referer or other) to stderr with the method and
view name. Check the WSGI error log. Keep DEBUG disabled.
