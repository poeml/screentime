# Access-restricted HTTPS portal on Debian

Current baseline 0.7.2-13. The packaged Apache and optional Gunicorn examples
are operator-configured. Choose a live MQTT authority or a disposable local
demo; do not expose the demo or an unreviewed deployment publicly. A root
mount or /app/ prefix is supported. See [portal mount](../docs/portal-mount.md).
No pip or virtualenv is required. Keep the web service unprivileged.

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
runuser -u screentimeapp -- screentime-web collectstatic --noinput
```

Only for an isolated local demo, run seed_demo once; never seed the live
authority. On upgrades postinst attempts migrate and collectstatic as
screentimeapp and reloads a running Apache (best effort). Verify migration
0006 and static collection; run the commands manually if needed. Do not
repeat createsuperuser or seed_demo. The collected
static assets (not the database or credentials) must be readable by Apache.

## Live authority and managed enrollment

For actual child devices, configure the separate authority and broker first
(see [setup](../docs/setup.md)). Do not share the real ledger file with Django.
Add these values to the protected TOML, replacing example paths/host:

    AUTHORITY = "mqtt"
    LEDGER = ""
    MQTT_HOST = "broker.example.org"
    MQTT_PORT = "8883"
    MQTT_CA = "/etc/screentime-web/mqtt/ca.crt"
    MQTT_CERT = "/etc/screentime-web/mqtt/web.crt"
    MQTT_KEY = "/etc/screentime-web/mqtt/web.key"
    PAIR_SOCKET = "/run/screentime-pair-sign.sock"
    DEVICE_PAIRING = "1"

The dedicated certificate identity is zeitfarm-web-authority; the CA key
remains on the broker. The signer socket must be on the local broker/CA host
and accessible only to the trusted web service group. Enable it explicitly
with systemctl enable --now screentime-pair-sign.socket after checking
the prerequisites. Keep web_commands=true on the authority.
Test an existing authorized child with screentime-web check_authority CHILD_ID
as screentimeapp; for a fresh account provision through My family.
Configure operator-specific privacy/legal links, HTTPS, request limits
and review enrollment abuse prevention. This remains family testing.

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

Visit the actual HTTPS hostname. Create an ordinary Django parent user
in admin, then use My family for a first family/child. In local demo only,
follow README.md for demo-child mapping. For an existing family grant
membership explicitly; never map another family's ledger ID. Confirm a disallowed source cannot reach the vhost, and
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

Live ledger integration exists. Full security review, real-world lock
validation and public signup/rollout remain separate milestones.
