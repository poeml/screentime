# ScreenTime Web — development preview

The first parent-facing web slice. This is **not a public service or a
production installation guide**. It uses the existing ScreenTime Store,
not a second time account. The Django database contains identity and family
membership only. Use a new disposable ledger on this development machine;
do not point this at the running server's ledger. The adapter assumes the
same Linux boot clock for any open leases. Do not copy open leases from
another boot/machine.

From the repository root, with Python 3.11+ and a local PostgreSQL database
and user provisioned for this preview:

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r web/requirements.txt
export PYTHONPATH="$PWD/src"
export SCREENTIME_WEB_SECRET="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
export SCREENTIME_WEB_DB_NAME=screentime_web_dev
export SCREENTIME_WEB_DB_USER=screentime_web_dev
export SCREENTIME_WEB_DB_PASSWORD='your-local-development-password'
export SCREENTIME_WEB_LEDGER="$PWD/.web-dev-ledger.db"
python web/manage.py migrate
python web/manage.py createsuperuser
python web/manage.py seed_demo
python web/manage.py runserver --insecure 127.0.0.1:8000
```

The local-only `--insecure` option serves static assets with DEBUG disabled.
Keep the development secret stable between restarts; never reuse it in production.

Open http://127.0.0.1:8000/admin/ as the superuser. Add a Family, a regular
Django user, a ParentMembership linking that user to the family, and a
ChildAccount mapping the family to the demo ledger child ID `demo-child`.
Use a separate ordinary parent user; the superuser has no automatic access
to family dashboards. Log out of admin, sign in at the root URL as the parent.
The dashboard shows available credit plus unspent reservations, and the
buttons book 15/30/60/120 minutes in the actual disposable ledger. Use an
SSH tunnel for a remote development machine; do not bind runserver publicly.

Every POST is CSRF-protected and scoped to parent membership. A form
operation ID is reused on retry; the Store rejects conflicting reuses.
The demo command refuses to overwrite an existing ledger. There is no
production enrollment, public signup, child login, pause/revoke, live status
stream, API, or offline authorization yet. The manifest is a starting point
for PWA installation; authenticated pages are not cached for offline use.

Run the separate web tests (no PostgreSQL required for these unit tests):

```sh
PYTHONPATH="$PWD/src" python web/manage.py test portal --settings=screentime_web.test_settings
```

PostgreSQL integration tests and an Apache deployment with an unprivileged,
narrowly scoped command boundary are still required. See
[ADR 0006](../docs/adr/0006-standalone-web-service.md) and
[ADR 0007](../docs/adr/0007-family-decisions-not-task-management.md).
