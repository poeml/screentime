# Zeitfarm parent portal

Current baseline: 0.7.2-13. The live portal uses the trusted MQTT authority,
not a second balance. Django/PostgreSQL owns users, families, child mappings,
preferences, devices and enrollment. See [parent guide](../docs/user-guide.md),
[deployment](deployment.md), and [ledger](../docs/ledger.md).
The local mode below is deliberately separate for development only.
Do not point it at the real authority database or copy live leases across boots.

## Isolated local demo on Debian 13

Install the optional package from the same package repository as the core:

```sh
sudo apt install screentime-web
```

Run `screentime-web --help` to see the available commands, even before
configuring a secret or database.

This uses Debian's python3-django (4.2 series) and python3-psycopg2.
No pip or virtual environment is needed. On an unconfigured host the package
does not provision a web server or database. On configured hosts postinst
attempts migrate, collectstatic and reload of a running Apache as documented
in deployment.md.

If PostgreSQL is already running, an administrator can create a **new**
development role and database (once; skip if already provisioned):

```sh
sudo -u postgres createuser --pwprompt screentime_web_dev
sudo -u postgres createdb --owner=screentime_web_dev screentime_web_dev
```

Do the following as a regular, non-root development user in Bash.
Keep the preview state outside the source checkout:

```sh
umask 077
mkdir -p "$HOME/.local/state/screentime-web"
cd "$HOME/.local/state/screentime-web"
test -s secret || python3 -c 'import secrets; print(secrets.token_urlsafe(48))' > secret
export SCREENTIME_WEB_SECRET="$(cat secret)"
export SCREENTIME_WEB_DB_NAME=screentime_web_dev
export SCREENTIME_WEB_DB_USER=screentime_web_dev
read -rsp 'PostgreSQL password: ' SCREENTIME_WEB_DB_PASSWORD; echo
export SCREENTIME_WEB_DB_PASSWORD
export SCREENTIME_WEB_LEDGER="$PWD/.web-dev-ledger.db"
screentime-web migrate
screentime-web createsuperuser
screentime-web seed_demo
screentime-web runserver --insecure 127.0.0.1:8000
```

Run the database migration, superuser creation and demo seed only on initial
setup (or migrate again after an upgrade). The secret file remains stable
between restarts. On subsequent runs export the same variables, then run
the last command. The local-only `--insecure` flag serves static assets
with DEBUG disabled. Do not expose Django's development server to the
internet or run it as root.

If bramble is remote, use an SSH tunnel from your workstation, for example
`ssh -L 8000:127.0.0.1:8000 bramble`, and open
http://127.0.0.1:8000/admin/ as the superuser. Add a Family, a regular
Django user, a ParentMembership linking that user to the family, and a
ChildAccount mapping the family to the demo ledger child ID `demo-child`.
Use a separate ordinary parent user; the superuser has no automatic access
to family dashboards. Log out of admin, sign in at the root URL as the parent.

The dashboard shows available credit plus unspent reservations, and the
buttons grant or deduct 5/15/30 minutes, with a nonnegative balance. Reset
requires a fresh confirmation of the exact balance. Suspending usage is
independent of the ledger balance; crediting does not resume it. All changes
are idempotent and transactional. Permission changes appear in the command
history; deductions are compensating ledger entries. The preview rejects
reductions and permission changes whenever any lease is open. It cannot revoke
live leases or enforce a lock on a device. No live accounts are connected.

Every POST is CSRF-protected and scoped to parent membership. A form
operation ID is reused on retry; the Store rejects conflicting reuses.
The demo command refuses to overwrite an existing ledger. This local demo has no managed device enrollment or live enforcement.
Public signup, child web login and parent Web Push are absent in both modes.
The manifest allows standalone launch. Starting in 0.7.2-14 the portal
has mobile tabs, bilingual public help and a network-only service worker.
No personal data or offline writes are stored by the worker.

## Persistent HTTPS deployment

For an access-restricted Apache/mod_wsgi deployment (or optional Gunicorn), see
[deployment.md](deployment.md) (installed in /usr/share/doc/screentime-web/).
The vhost and optional unit examples are opt-in. Choose local demo or live MQTT explicitly.
The shared TOML configuration is /etc/screentime-web/settings.toml.
For an independent source/development session, set SCREENTIME_WEB_CONFIG to
an empty string to ignore that file. Explicit environment variables override it.

## Source development and tests

Use system Python on Debian 13, with python3-django and python3-psycopg2
installed. From the repository root, prefix manage commands with
`PYTHONPATH="$PWD/src" python3 web/manage.py` instead of
`screentime-web`. For other distributions the requirements file is a
development option, not part of Debian installation. Use a maintained
Django release or a distribution with security maintenance.

Run the separate web tests (no PostgreSQL required for these unit tests):

```sh
msgfmt --check -o web/portal/locale/de/LC_MESSAGES/django.mo web/portal/locale/de/LC_MESSAGES/django.po
PYTHONPATH="$PWD/src" python3 web/manage.py test portal --settings=screentime_web.test_settings
```

Or test the installed package:

```sh
screentime-web test portal --settings=screentime_web.test_settings
```

PostgreSQL integration tests and an Apache deployment with an unprivileged,
narrowly scoped command boundary are still required. See the architecture
decisions 0006 and 0007 under docs/adr in the repository or
/usr/share/doc/screentime/docs/adr/ in the installed core package.


## Parent interface

Time adjustments progressively enhance the existing CSRF-protected POST
forms with a same-origin fetch, returning a fresh server-rendered account
card. There is no client-side balance calculation or automatic retry.
A lost response locks other controls on that card until the parent retries
the identical operation or reloads. Ordinary forms work without JavaScript.
The language is a per-account preference (migration 0002), selected once
and subsequently editable in Settings. Existing accounts are unchanged
until the parent chooses a language.


### Optional browser smoke test

With Playwright for Python and Chromium installed in a development environment,
run `python web/tests/browser_smoke.py`. Set CHROMIUM_EXECUTABLE for a system
Chromium. It exercises the real account.js in a browser with a mocked fetch
transport, including the named-form-control regression, without a running
Django service. It complements the server-side tests; neither Playwright nor
Chromium is required by the Debian packages.


## Family management

Use My family to create your first family, rename children or add new
zero-credit accounts. If provisioning fails, the durable web mapping is
retained and setup can be retried without resetting an existing account.
Parent self-service invitation/removal is not implemented. Device enrollment
and child retirement are implemented in live MQTT mode; see below.


## Live MQTT authority

The default remains the disposable local ledger. Explicit MQTT mode connects
to the existing ScreenTime server using a dedicated mTLS service certificate.
The existing device protocol and client settings are unchanged. See
[the integration instructions](../docs/adr/0009-web-authority.md).
Do not switch a populated demo database to a live authority without
explicitly reviewing every child mapping. No demo credits are transferred.


## Managed devices and child retirement

See [ADR 0010](../docs/adr/0010-device-enrollment.md). Enrollment requires
HTTPS, MQTT authority and an explicitly enabled local signing socket.
Existing manual v1 clients are unchanged. Use DEVICE_PAIRING=1 for QR
approval ([device-pair.md](../docs/device-pair.md)). New children can be
created on the approval page. Retirement disables enrollment and authority
access, revokes managed credentials and retains tombstones/history. Failed
revocation is retryable; see [child retirement](../docs/child-retirement.md).

## Live credit display (0.5.9)

Visible overview cards refresh every 10 seconds, and on return to the page.
Between server replies the browser estimates remaining credit from relative
lease durations, never spending unreserved credit. It stops extrapolating
when a request fails or the snapshot is 25 seconds old. Open reservations
are not online presence; an offline lease can still be spent. All actions
remain server-authoritative. Pending writes and reset confirmations are not
replaced by polling. The current preview opens one short-lived MQTT RPC per
child per refresh; batching/persistent connections are future scaling work.

## Composed bookings (0.6.2)

The +/- buttons are local edits, not writes. The new balance is an estimate
based on the current live reading. Book applies a single signed net change
(up to 24 hours per operation in five-minute steps), and Discard clears it.
Drafts survive refreshes of the card. Only the local demo rejects a net debit with an open reservation; the
live authority uses the withdrawal barrier below.
Permission controls are separate. A failed transport retries the exact
original booking; the authority remains responsible for clamping debits to
zero and deduplicating operation IDs. Without JavaScript a signed minutes
field and Book submit the same operation.

## Live reductions and suspension (0.7.0)

In MQTT authority mode, deductions, reset and suspension are available
while devices hold grants. A pending action prevents new grants until all
old reservations have been returned or expired. The displayed credit still
reflects real reservations until the action commits; the pending notice is
not a claim that the screen is locked. Other adjustments are disabled while
one is pending. Local demo and older authorities retain their old restrictions.

## Unlimited use and portal updates

Unlimited usage is independent of saved credit; suspension still takes precedence.
Mode changes use the same return barrier when outstanding grants exist.
Current portal schema is migration 0006; upgrade the authority to ledger
schema 8 first. Use actual HTTPS and test login and all controls; automated
unit tests do not establish production-grade tenant isolation.

## Parent web app (0.7.2-14)

Help is public at the portal-relative help/ route. It does not query the
ledger. A new parent sees an onboarding entry in the empty overview. The
app manifest lists 192/512 PNG icons and a maskable icon; the 180 PNG is
used for Apple touch. Mobile tabs respect safe areas. Settings and Help
remain in the top menu. Browser install prompts are used only when the
browser supplies the event; iOS manual instructions are always available.
The worker is served from service-worker.js inside the mount with no scope
widening; it handles GET navigations only, bypasses admin and API routes,
uses no-store network requests and substitutes fixed bilingual public text
on network failure. No Cache Storage, local account data, push or queued
bookings. Existing account refreshes mark stale data and reconnect online.
A browser offline signal does not prove that the server is reachable.
Test iOS standalone, Android install, mobile navigation, redirects, logout,
network loss during a write, and both / and /app/ deployments. No biometric
app gate or Passkey implementation yet; never promise universal Face ID
support for installed web apps.

## Parent authentication (0.7.2-15)

See [parent security](../docs/parent-security.md) for WebAuthn, session expiry,
revocation and portal migration 0007. Password fallback is retained.
