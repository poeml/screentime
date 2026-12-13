# Parent authentication (0.7.2-15)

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
Ledger schema remains 8. Back up the portal database before upgrading.
Keep the password recovery path and test Safari/iOS standalone, Android,
hardware keys, account loss, multiple workers, proxy origin and PostgreSQL
concurrency before relying on passkeys. A passkey is authentication, not
an OS-level Face ID app lock; a still-authenticated browser remains usable.
No public signup, push notifications or automatic child requests added.
