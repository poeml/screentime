# Installation and self-hosted setup

Hosted-service parents need only section 1 and
the [user guide](user-guide.md) (German [here](user-guide.de.md)).
The remaining sections are for operators of a self-hosted test service.
Do not apply fresh-install commands to a configured production machine.

## 1. Package repository

Debian 13 with GNOME 48 is the primary tested desktop target. Packages
are built in OBS home:poeml/screentime (repository home:poeml). Debian 13
x86_64/aarch64 and Debian Unstable x86_64 are active; Debian 12 is disabled
in the recent OBS builds. Check the [actual OBS results](https://build.opensuse.org/package/show/home:poeml/screentime).

If not already configured, use HTTPS and a dedicated keyring. Verify
the project's signing key fingerprint through a trusted channel before
trusting it. Do not add a second conflicting source for an existing repo.

```sh
sudo install -d -m 0755 /etc/apt/keyrings
curl -fsSL https://download.opensuse.org/repositories/home:/poeml/Debian_13/Release.key \
  | gpg --dearmor | sudo tee /etc/apt/keyrings/home-poeml.gpg >/dev/null
sudo chmod 0644 /etc/apt/keyrings/home-poeml.gpg
echo 'deb [signed-by=/etc/apt/keyrings/home-poeml.gpg] https://download.opensuse.org/repositories/home:/poeml/Debian_13/ /' \
  | sudo tee /etc/apt/sources.list.d/home-poeml.list
sudo apt update
apt-cache policy screentime-client
```

Install only the role required:

```sh
# child's PC, graphical setup (includes client)
sudo apt install screentime-setup
# or headless / SSH client
sudo apt install screentime-client
# authority / broker host
sudo apt install --no-install-recommends screentime
# portal host
sudo apt install screentime-web
```

The GNOME extension is recommended by the client, not required for enforcement.
Optional probe and loadtest packages are diagnostic/development tools.

## 2. Dedicated broker and authority (new installation only)

Use a fixed reachable DNS name, TLS port 8883, and a dedicated Mosquitto
instance. Do not disable the system broker if it serves other applications.
Review the generated listener and state directory before starting anything.
On a fresh broker/authority host:

```sh
sudo apt install mosquitto
sudo screentime-broker-setup init --host broker.example.org --install
sudo screentime-broker-setup check
sudo systemctl daemon-reload
sudo systemctl enable --now screentime-broker
```

The command creates CA, broker/server credentials and configuration where
absent; preserve existing CA and ACLs. It generates an independent unit
and writes /etc/screentime/server.toml if absent. The CA private key must
remain at /etc/mosquitto/screentime/private/ca.key. Review the ACL before
reload; do not regenerate or delete existing credentials casually.
Verify listener and service logs:

```sh
sudo ss -tlnp | grep 8883
sudo systemctl status screentime-broker
sudo journalctl -u screentime-broker -n 30
```

If separating authority and broker, issue the server identity with
screentime-broker-setup client server only if not already present.
Transfer its certificate, key and CA certificate securely; never the CA
private key. The server unit uses LoadCredential for the default paths.
The server configuration has these sections (merge into existing config):

```toml
[screentime]
database = "/var/lib/screentime/ledger.db"
chunk_seconds = 900
web_commands = true
metrics_interval = 60

[broker]
host = "broker.example.org"
port = 8883
ca_file = "/etc/screentime/ca.crt"
cert_file = "/etc/screentime/server.crt"
key_file = "/etc/screentime/server.key"
```

Use the hostname in the broker's certificate, not an IP or localhost alias.
Open only required firewall ports. Set web_commands=true on the authority
before connecting Django; restart at a suitable maintenance point.
The systemd DynamicUser/StateDirectory manages ledger permissions.

```sh
sudo systemctl enable --now screentime-server
sudo journalctl -u screentime-server -n 30
sudo screentime-admin --help
```

The authority creates and migrates the ledger automatically. Schema 11 is described in [ledger.md](ledger.md). The default path is
/var/lib/screentime/ledger.db (systemd may place the data below
/var/lib/private/); do not manually create a permissive state directory.

## 3. Portal and signer

Follow [web deployment](../web/deployment.md) for PostgreSQL, protected
settings.toml and Apache. Select AUTHORITY="mqtt", never share the real
SQLite DB with the web process. Provision a separate web-service certificate
with CN zeitfarm-web-authority via the operator's CA procedure (the broker
script reserves this identity; do not try its ordinary client command).
Prefer generating its private key on the web host. See the credential
procedure and ACL boundaries in [Web authority access](#web-authority-access);
the current broker generator already includes those ACL blocks.

For managed devices the signer requires the local broker/CA on the same
host as its Unix socket. Enable only on a properly configured host:

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now screentime-pair-sign.socket
```

Set PAIR_SOCKET="/run/screentime-pair-sign.sock" and DEVICE_PAIRING="1"
in the protected web configuration and reload after checking. See
[device pairing](device-pair.md).
No CA key or broker-admin password is needed in Django.

Create an ordinary parent user in Django admin (not a staff/superuser
account for daily use). That parent can create the first family and children
through My family. Family administrators invite additional parents through My family.
Each recipient uses an individual account. The ledger mapping is provisioned
at zero by the authority. Never copy demo credits or bind an unverified
legacy child ID to a family.

## 4. Desktop setup

Follow the [parent guide](user-guide.md) or [graphical setup](graphical-setup.md).
The managed path generates opaque IDs and key material; no manual ledger
account or client certificate is required. On a headless client:

```sh
sudo screentime-pair --qr --user CHILD_LOGIN --start --enforce
```

For a self-hosted portal pass --url with the correct HTTPS mount; the GUI's
QR option is currently limited to the default hosted URL, so self-hosted
GUI installations use a classic code. Do not start a legacy standalone
client and a paired instance for the same login. Preserve existing
configuration and the durable usage journal.

## 5. Upgrade, backup and troubleshoot

Back up authority SQLite consistently via its backup API, portal PostgreSQL,
CA/ACL and protected configuration separately. Do not copy a live WAL file
alone. Upgrade authority first, then web, then clients. Check schema/migration
status, package versions, journal and Apache logs. Server startup migrates
to schema 12. Web postinst attempts Django migrations through 0010 and collectstatic
as screentimeapp, with a best-effort Apache reload. Verify success.
For manually installed Gunicorn restart its unit explicitly.

```sh
sudo systemctl status screentime-server
sudo journalctl -u screentime-server -n 50
sudo runuser -u screentimeapp -- screentime-web showmigrations portal
sudo runuser -u screentimeapp -- screentime-web check
sudo systemctl list-units 'screentime-client*' --all
sudo journalctl -u 'screentime-client*' -n 50
```

Run the commands on the appropriate hosts. A TLS error commonly means
incorrect hostname, certificate or ACL; a successful MQTT connection is
not proof that grants are authorized. Do not weaken TLS or grant wildcard
device ACLs to fix this. A functioning countdown with no screen lock usually
means enforce=false / test mode. Check actual GUI enforcement before relying
on it.

## Web authority access

Issue a dedicated client certificate with CN `zeitfarm-web-authority`.
Generate the key on the portal host and sign its CSR with the broker CA.
Keep the signing key on the signer host. Verify these rules in the generated
ACL. The first pair belongs under the server principal.

```
topic read screentime/web/v1/request/+
topic write screentime/web/v1/reply/+

user zeitfarm-web-authority
topic write screentime/web/v1/request/+
topic read screentime/web/v1/reply/+
```

Only the portal and authority need these rights. Protect the portal private
key and configure MQTT_HOST, MQTT_PORT, MQTT_CA, MQTT_CERT and MQTT_KEY as
shown in [web deployment](../web/deployment.md). Leave LEDGER unset in MQTT
mode. Test an authorized account before opening the portal to users.

```sh
sudo runuser -u screentimeapp -- screentime-web check_authority TEST_CHILD_ID
```
