# Access-restricted HTTPS preview on Debian

This is a manual, opt-in deployment of the **demo ledger** only. The package
does not create accounts, enable a service, change Apache or grant access to
a running ScreenTime ledger. Do not expose this preview to arbitrary internet
users. Use a trusted VPN / administrator IP allowlist. Apache, PostgreSQL and
the application are assumed to run on the same host. Use a dedicated hostname
rather than a URL subpath. No pip or virtualenv is required.

## Prepare the host

As root, install the packages. Apache/mod_wsgi is the preferred deployment.
Reuse an existing PostgreSQL cluster and Apache instance; don't start a second cluster.

```sh
apt install screentime-web libapache2-mod-wsgi-py3
id screentimeapp >/dev/null 2>&1 || \
  adduser --system --group --home /var/lib/screentime-web screentimeapp
install -d -o screentimeapp -g screentimeapp -m 0700 /var/lib/screentime-web
install -d -o root -g screentimeapp -m 0750 /etc/screentime-web
install -d -o root -g root -m 0755 /srv/django/screentime
install -d -o screentimeapp -g screentimeapp -m 0755 /srv/django/screentime/static
```

Create a dedicated database and unprivileged PostgreSQL login once:

```sh
sudo -u postgres createuser --no-superuser --no-createdb --no-createrole screentimeapp
sudo -u postgres createdb --owner=screentimeapp screentime_web_dev
```

The example uses a Unix socket and PostgreSQL peer authentication. Verify
that local peer authentication is actually enabled for this role:

```sh
runuser -u screentimeapp -- psql -d screentime_web_dev -c 'SELECT current_user;'
```

If peer authentication is not available, use an explicitly configured
password-authenticated database connection instead. Do not loosen an existing
cluster's authentication globally.

Existing installations may retain their current user and paths. These are
examples, not an automatic migration. Set TIME_ZONE (an IANA timezone, e.g.
Europe/Berlin, the preview default) for local date/time display.

## Configure and initialize

Copy the TOML example only on initial setup (do not overwrite existing
settings). Both mod_wsgi and management commands read the same file.
No shell sourcing or Apache SetEnv is required.

```sh
test -e /etc/screentime-web/settings.toml || \
  install -o root -g screentimeapp -m 0640 \
    /usr/share/doc/screentime-web/examples/settings.toml.example \
    /etc/screentime-web/settings.toml
python3 -c 'import secrets; print(secrets.token_urlsafe(48))'
```

Edit /etc/screentime-web/settings.toml: insert the generated secret and
actual hostname. Leave HTTPS="1" and TRUST_PROXY="0" for direct TLS at
Apache. The default database connection uses peer authentication. If
necessary set DB_PASSWORD in the protected TOML file. All values are strings.
Keep the secret stable on upgrades.

```sh
runuser -u screentimeapp -- screentime-web check
runuser -u screentimeapp -- screentime-web migrate
runuser -u screentimeapp -- screentime-web createsuperuser
runuser -u screentimeapp -- screentime-web seed_demo
runuser -u screentimeapp -- screentime-web collectstatic --noinput
```

The seed refuses to overwrite an existing ledger. On upgrades run migrate
and collectstatic again, but not seed_demo or createsuperuser. The collected
static assets (not the database or credentials) must be readable by Apache.

## Apache/mod_wsgi (preferred)

Use the apache-mod-wsgi.conf.example fragment in your dedicated TLS
VirtualHost. Set ServerName and certificate as appropriate to your host.
Replace 192.0.2.0/24 with your trusted admin/VPN network. The daemon process
has its own OS user and Python interpreter group. No separate Gunicorn
process, systemd service or TCP listener is needed. Do not mount the WSGI
application in an embedded process or share its daemon group with another
Django app. Apache reports HTTPS directly to WSGI.

```sh
a2enmod wsgi
apache2ctl configtest && systemctl reload apache2
```

Visit the actual HTTPS hostname and follow the admin setup in README.md:
create a family, ordinary parent account, ParentMembership and ChildAccount
mapping demo-child to that family. Sign in as the ordinary parent and
test a grant. Confirm a disallowed source cannot reach the vhost, and
verify the CSS, login, credit POST and logout in a browser.

After a package update, perform migrations and collectstatic as the same
service user and reload Apache after a configtest. Check the vhost error
log for startup or application errors; do not paste secret values.

## Optional Gunicorn / reverse proxy deployment

The 0.5.2 example unit and reverse-proxy fragment are still shipped. Install
gunicorn only if using that topology. Its EnvironmentFile
/etc/screentime-web/preview.env must be configured using preview.env.example;
set SCREENTIME_WEB_TRUST_PROXY=1 explicitly (new since 0.5.3).
Environment variables override TOML. For this variant keep Gunicorn on
127.0.0.1:8765, accessible only to trusted local processes, and have Apache
overwrite X-Forwarded-Proto. Use apache-vhost.conf.example inside the
restricted TLS vhost instead of the mod_wsgi fragment. Install the example
unit manually, daemon-reload, start it, and reload Apache after configtest.
After package upgrades restart the manually installed unit explicitly.
Do not enable both deployment variants at once.

Production ledger integration, full security review and a public rollout
remain separate milestones.
