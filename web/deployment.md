# Access-restricted HTTPS preview on Debian

This is a manual, opt-in deployment of the **demo ledger** only. The package
does not create accounts, enable a service, change Apache or grant access to
a running ScreenTime ledger. Do not expose this preview to arbitrary internet
users. Use a trusted VPN / administrator IP allowlist. Apache, PostgreSQL and
the application are assumed to run on the same host. Use a dedicated hostname
rather than a URL subpath. No pip or virtualenv is required.

## Prepare the host

As root, install the packages and check that port 8765 is free. Reuse an
existing PostgreSQL cluster and Apache instance; don't start a second cluster.

```sh
apt install screentime-web gunicorn
ss -ltnp 'sport = :8765'
adduser --system --group --home /var/lib/screentime-web screentime-web
install -d -o screentime-web -g screentime-web -m 0700 /var/lib/screentime-web
install -d -o root -g screentime-web -m 0750 /etc/screentime-web
install -d -o root -g root -m 0755 /var/cache/screentime-web
install -d -o screentime-web -g screentime-web -m 0755 /var/cache/screentime-web/static
```

Create a dedicated database and unprivileged PostgreSQL login once:

```sh
sudo -u postgres createuser --no-superuser --no-createdb --no-createrole screentime-web
sudo -u postgres createdb --owner=screentime-web screentime_web_dev
```

The example uses a Unix socket and PostgreSQL peer authentication. Verify
that local peer authentication is actually enabled for this role:

```sh
runuser -u screentime-web -- psql -d screentime_web_dev -c 'SELECT current_user;'
```

If peer authentication is not available, use an explicitly configured
password-authenticated database connection instead. Do not loosen an existing
cluster's authentication globally.

## Configure and initialize

Copy the examples, without overwriting existing configuration:

```sh
install -o root -g screentime-web -m 0640 \
  /usr/share/doc/screentime-web/examples/preview.env.example \
  /etc/screentime-web/preview.env
python3 -c 'import secrets; print(secrets.token_urlsafe(48))'
```

Edit /etc/screentime-web/preview.env: set the generated secret and the actual
HTTPS hostname. Never use the example secret. Keep this file unchanged on
ordinary upgrades. The service and management commands share it.

```sh
runuser -u screentime-web -- /bin/bash
set -a
. /etc/screentime-web/preview.env
set +a
umask 022
screentime-web migrate
screentime-web createsuperuser
screentime-web seed_demo
screentime-web collectstatic --noinput
exit
```

The seed refuses to overwrite an existing ledger. On upgrades run migrate
and collectstatic again, but not seed_demo or createsuperuser. The collected
static assets (not the database or credentials) must be readable by Apache.

## Run with systemd and Apache

Install the example unit manually and start it. It is not enabled by package
installation. If the example port is occupied, edit both unit and vhost.

```sh
install -m 0644 /usr/share/doc/screentime-web/examples/screentime-web.service \
  /etc/systemd/system/screentime-web.service
systemctl daemon-reload
systemctl start screentime-web
systemctl status screentime-web --no-pager
```

Enable Apache's proxy, proxy_http and headers modules if not already enabled.
Use the apache-vhost.conf.example fragment in your own TLS vhost; it is not
a complete vhost. Replace its documentation-only network 192.0.2.0/24
with your trusted administrator/VPN addresses. Configure DNS, certificate,
ServerName and the HTTP-to-HTTPS redirect as appropriate to your host.
Apache must overwrite X-Forwarded-Proto, preserve Host, and not forward
/static/ to Gunicorn. Keep Gunicorn bound to loopback and inaccessible to
untrusted local users. If another proxy precedes Apache, verify the IP
allowlist against that topology rather than trusting client-supplied headers.

```sh
a2enmod proxy proxy_http headers
apache2ctl configtest && systemctl reload apache2
```

Visit the actual HTTPS hostname and follow the admin setup in README.md:
create a family, ordinary parent account, ParentMembership and ChildAccount
mapping demo-child to that family. Sign in as the ordinary parent and
test a grant. Confirm a disallowed source cannot reach the vhost, and
verify the CSS, login, credit POST and logout in a browser. Once satisfied:

```sh
systemctl enable screentime-web
```

After a package update, perform the migrations and collectstatic with the
same environment, then explicitly restart screentime-web. This preview
does not automatically restart the separately installed web unit.

For problems inspect `journalctl -u screentime-web -n 100 --no-pager`
and Apache's vhost error log; never paste secret values into bug reports.
Production ledger integration, full security review and a public rollout
remain separate milestones.
