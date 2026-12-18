# Zeitfarm parent portal

The live portal uses the trusted MQTT authority,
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

If portal.example.org is remote, use an SSH tunnel from your workstation, for example
`ssh -L 8000:127.0.0.1:8000 portal.example.org`, and open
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

Parent account writes require CSRF validation and family access. A form
operation ID is reused on retry; the Store rejects conflicting reuses.
The demo command refuses to overwrite an existing ledger. This local demo has no managed device enrollment or live enforcement.
Public signup, child web login and parent Web Push are absent in both modes.
The manifest allows standalone launch. The portal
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

## Live portal

Use [the server setup](../docs/setup.md) for the authority certificate,
broker ACLs and signer. Set AUTHORITY to mqtt and leave LEDGER unset.
The portal uses one short-lived MQTT connection per RPC. A failed request
does not switch the portal to a local balance.

Parents create families, invite members, manage child accounts and pair
devices. Membership administration is restricted to family administrators.
[Parent security](../docs/parent-security.md) covers passwords, WebAuthn,
optional session protection and invitation handling. See [device pairing](../docs/device-pair.md)
and [child retirement](../docs/child-retirement.md) for credential lifecycle.

Visible account cards refresh every ten seconds and when the page becomes
visible. The browser estimates remaining credit from paid reservations and
stops extrapolating after a failed refresh or 25 seconds without fresh data.
The server authorizes and commits each change. Book submits the net draft
in five-minute increments. Discard clears it. An explicit retry after a lost
response reuses the original operation ID. Check history before starting a
new booking. The worker serves an offline notice without queuing writes.

See [the parent guide](../docs/user-guide.md) for daily rules and history,
[the ledger](../docs/ledger.md) for settlement and migrations, and
[the protocol reference](../docs/wire.md) for the service boundary.

### Optional browser smoke test

With Playwright for Python and Chromium installed in a development environment,
run `python web/tests/browser_smoke.py`. Set CHROMIUM_EXECUTABLE for a system
Chromium. It exercises the real account.js in a browser with a mocked fetch
transport, including the named-form-control regression, without a running
Django service. It complements the server-side tests; neither Playwright nor
Chromium is required by the Debian packages.
