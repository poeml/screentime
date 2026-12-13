# 0009 — A single authority over MQTT

> Historical decision record; not current operating instructions. Current note: the broker generator now includes the web ACL. Live deductions, pause and mode changes use the return barrier; retirement and enrollment exist. See ledger.md, wire.md and setup.md.
> [Current design](../../DESIGN.md) · [Documentation index](../README.md)

Status: experimental, opt-in. The existing device v1 protocol is unchanged.

Django owns family membership and the stable child mapping; the ScreenTime
server alone owns the live time account. The optional trusted service RPC
uses screentime/web/v1/request/<random correlation ID> and
screentime/web/v1/reply/<same ID>. Devices and Home Assistant must have no
rights on these topics. Browser requests are checked against family membership
in Django. The dedicated web service certificate is privileged across the
installation; never distribute it to a parent or child. The broker authenticates
it, and replies are only writable by the server.

For a private integration test on bramble, first back up the ledger and
web database, verify existing mappings and ACLs, and test with an isolated
web identity database or explicitly mapped test accounts. Do NOT copy demo
credits or leases across. No production change is automatic.

## Credentials and broker

Use a separate, previously unused mTLS client certificate CN
zeitfarm-web-authority signed by the existing broker CA (do not reuse a
device or server key). Prefer generating the private key on doozer and
signing only its CSR on bramble; verify that no existing certificate uses
that CN. Add to the existing server ACL block:

    topic read screentime/web/v1/request/+
    topic write screentime/web/v1/reply/+

Add a dedicated block:

    user zeitfarm-web-authority
    topic write screentime/web/v1/request/+
    topic read screentime/web/v1/reply/+

Do not grant either topic tree to the ordinary device or Home Assistant
identities. If using broker-setup.sh to regenerate ACLs, preserve these
additions manually; the current script does not provision this service
identity. Reload the ACL only after reviewing the diff. Remove the service
ACL on credential compromise; do not reissue the same CN without actually
revoking the previous certificate.

Enable web_commands = true in the existing [screentime] section of
server.toml and restart only the server at a safe maintenance point. Never
run two servers on the same client topics. The broker endpoint and client
certificates can stay as they are.

## Django

On doozer, in a separate access-restricted test deployment, settings.toml:

    AUTHORITY = "mqtt"
    LEDGER = ""
    MQTT_HOST = "bramble.poeml.de"
    MQTT_PORT = "8883"
    MQTT_CA = "/etc/screentime-web/mqtt/ca.crt"
    MQTT_CERT = "/etc/screentime-web/mqtt/web.crt"
    MQTT_KEY = "/etc/screentime-web/mqtt/web.key"

Keep the key readable only by the web service. Do not copy the CA signing key.
MQTT mode does not fall back to the disposable ledger. Use an existing
approved test child ID to check a read-only snapshot before switching the
vhost:

    runuser -u screentimeapp -- screentime-web check_authority TEST_CHILD_ID

A separate configuration can be selected with SCREENTIME_WEB_CONFIG.
Never share the web authority's credentials with child machines.

For a fresh family, My family creates an opaque child ID in Django before
requesting zero-credit provisioning from the authority. If provisioning
fails, retry setup; the same mapping is retained. An administrator may map
an existing legacy account to an explicitly authorized family in Django
admin. Never bind a legacy child to an unverified family.

RPC requests are non-retained, have correlation IDs, short expiry and wait
for an acknowledged subscription. Adjustments use durable operation IDs.
A lost reply requires retrying the same operation, not a fresh booking.
Each request currently uses a short-lived connection; throughput and
latency under multiple families need testing.

The server supplies current state and records credits, deductions, resets and
permission changes. With open leases, deductions/reset/pause/resume are still
refused; the existing revoke is not a balance-preserving pause. This is not
a public multi-tenant deployment. Pairing, revocation, invitations, audit,
production PostgreSQL authority and real broker integration tests remain gates.
