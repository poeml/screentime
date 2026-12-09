# Zeitfarm (ScreenTime Web) — development preview

The first parent-facing web slice. This is **not a public service or a
production installation guide**. It uses the existing ScreenTime Store,
not a second time account. The Django database contains identity and family
membership only. Use a new disposable ledger on this development machine;
do not point this at the running server's ledger. The adapter assumes the
same Linux boot clock for any open leases. Do not copy open leases from
another boot/machine.

## Debian 13 / OBS package

Install the optional package from the same package repository as the core:

```sh
sudo apt install screentime-web
```

Run `screentime-web --help` to see the available commands, even before
configuring a secret or database.

This uses Debian's python3-django (4.2 series) and python3-psycopg2.
No pip or virtual environment is needed. The web package does not start
a service, change Apache or create databases on installation. Existing
core package upgrade/restart behaviour is unchanged.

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
The demo command refuses to overwrite an existing ledger. There is no
production enrollment, public signup, child login, live revoke, live status
stream, API, or offline authorization yet. The manifest is a starting point
for PWA installation; authenticated pages are not cached for offline use.

## Persistent HTTPS preview

For an access-restricted Apache/mod_wsgi deployment (or optional Gunicorn), see
[deployment.md](deployment.md) (installed in /usr/share/doc/screentime-web/).
The vhost and optional unit examples are opt-in. The ledger remains a demo ledger.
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
Parent invitation, removal and device enrollment are not implemented yet.


## Experimental MQTT authority

The default remains the disposable local ledger. Explicit MQTT mode connects
to the existing ScreenTime server using a dedicated mTLS service certificate.
The existing device protocol and client settings are unchanged. See
[the integration instructions](../docs/adr/0009-web-authority.md).
Do not switch a populated demo database to a live authority without
explicitly reviewing every child mapping. No demo credits are transferred.


## Managed devices (0.5.8)

See [ADR 0010](../docs/adr/0010-device-enrollment.md). Enrollment requires
HTTPS, MQTT authority and an explicitly enabled local signing socket.
Existing manual v1 clients are unchanged.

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
Drafts survive refreshes of the card. The server still rejects a net debit
while a reservation is open; subtracting from a positive draft is allowed.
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
