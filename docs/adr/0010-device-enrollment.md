# 0010 — Managed devices and enrollment

> Historical decision record; not current operating instructions. Current note: current default portal is https://zeitfarm.de/app; QR pairing, rate limits, child creation/retirement and --enforce exist. Use current setup.md and device-pair.md instead of these original instructions.
> [Current design](../../DESIGN.md) · [Documentation index](../README.md)

Experimental private deployment, not a public enrollment service.

A family owns a physical Device. DeviceAccess binds it to a child; v1 uses a
distinct certificate per pair. Shared Linux PCs have one existing local
Linux login and one systemd client instance per child. A parent creates a
device, selects children, and issues a separate 192-bit enrollment code for
each association. Only its SHA-256 digest is stored; the code expires after
15 minutes and is bound to the exact first CSR. Identical retries are safe;
a different CSR is rejected. An expired claimed code can be recovered by
revoking the access and creating a fresh code/credential.

HTTPS redemption is deliberately independent of parent cookies. A scoped
parent action creates a code; the code is the capability on the unauthenticated
POST endpoint. The device generates and retains its own private key.
No child can request a chosen certificate identity or MQTT topic. The signer
forces CN, ignores all CSR extensions, and creates a non-CA TLS client cert.
The web process has a privileged local Unix socket, never the CA signing key.
Its peer can issue restricted device identities only; protect that socket
and the entire web process as a trusted service. No sudo access from Apache.

The signing socket is opt-in and defaults to group screentimeapp. On the
existing doozer installation:

    apt update
    apt install screentime-web
    runuser -u screentimeapp -- screentime-web migrate
    runuser -u screentimeapp -- screentime-web collectstatic --noinput
    systemctl daemon-reload
    systemctl enable --now screentime-pair-sign.socket

Check the installed server version and restart it at a safe time if not
already restarted on upgrade (web_commands=true remains required).
Add to /etc/screentime-web/settings.toml, leaving the MQTT configuration intact:

    PAIR_SOCKET = "/run/screentime-pair-sign.sock"

Then check Django and reload Apache. The signer assumes the same host as
the dedicated screentime-broker with CA and ACL at /etc/mosquitto/screentime.
Other service group names require a SocketGroup override. No CA regeneration
or broker restart is required. The signer atomically updates only its managed
ACL block and requests reload; broker-setup preserves managed credentials
on future regeneration and reserves their identity prefix. The web service
ACL introduced in ADR 0009 is now included in generated ACLs.

For a fresh Linux test PC, install the current screentime package. Ensure
port 8883 is reachable, TLS hostname verification works, and the HTTPS
portal is trusted. Open Devices in the portal, add a PC, choose a child,
generate a code. On the PC run as root:

    screentime-pair --user CHILD_LINUX_LOGIN

Code is prompted without echo. The default HTTPS URL is app.zeitfarm.de;
self-hosted sites can pass --url. Pending key and CSR survive a lost reply.
The command writes a root-only config and prints the command to enable
the per-credential systemd instance. --start explicitly starts it.
Start without enforcement first; **dry-run still measures and charges
time**. Do not start on an existing legacy client without explicitly
stopping/migrating it. Repeat for each child on a shared device using a
distinct local Linux account. Do not use the same local login for two
instances. Existing bramble clients are not automatically switched.

Revocation removes the ledger authorization and writes a persistent CA
helper tombstone plus removes the topic ACL. Existing offline reservations
are NOT refunded or forcibly ended. Retrying incomplete revocation is
supported. The old certificate may still verify cryptographically, but its
topics are denied; true certificate revocation/CRL and rotation are future
work. Before replacing a local credential stop/disable the old instance,
then move its root-only config out of /etc/screentime/pairs. Do not delete a
live lease or copy private keys into the web server. Device status is
"credential issued" or "open reservation", not a claim of online presence.

Before public deployment: live TLS/ACL negative tests, enrollment endpoint
rate limiting, socket hardening review, certificate renewal/CRL, reliable
recovery and backups, WSS, PostgreSQL ledger, live presence, enforceable
locking, and tenant isolation tests. No automatic port/firewall changes.
