# Deployment architecture

Current parent frontend is the Django HTTPS portal, not Home Assistant.
Keep hosted and self-hosted installations possible. For the setup commands
see [setup.md](setup.md) and [web deployment](../web/deployment.md).

| Role | Package/component | Responsibility |
| --- | --- | --- |
| Authority | screentime, SQLite, screentime-server | single authoritative ledger and lease policy |
| Broker | dedicated Mosquitto instance, TLS on 8883 | authentication, least-privilege ACLs |
| Portal | screentime-web, Django, PostgreSQL, Apache/mod_wsgi | family authorization, UI and enrollment |
| Signer | screentime-pair-sign.socket on broker host | restricted CSR signing and ACL lifecycle |
| Desktop | screentime-client, optional setup and GNOME display | per-login metering and local enforcement |

The broker must be reachable from clients even outside the home; avoid
reusing the home automation broker, and do not stop an unrelated Mosquitto
instance just to configure Zeitfarm. Use a certificate DNS name matching
the host and a separate state directory/listener. No anonymous or plain
MQTT access. Use separate server, web service and device credentials.
The CA key remains on the signer/broker host, never on a child PC or in
the Django process. The web process is unprivileged but trusted across
families by the authority; the signer socket is likewise privileged.
If portal and broker are on different machines, the packaged local signer
socket requires a deliberately designed deployment; do not expose it
over an unauthenticated network bridge.

The authoritative SQLite DB is not mounted into Apache. Django's identity
database stores mappings, not balance. MQTT RPC is non-retained and uses a
dedicated ACL. See [wire.md](wire.md). The old privileged legacy cmd/state
ACLs are not needed by parents. Do not distribute those credentials.
Existing legacy clients require explicit migration; do not run two clients
for the same login.

For failure and recovery see [ledger](ledger.md) and [client runtime](client-runtime.md).
Online parent withdrawal waits for confirmed return or expiration; an
offline device holds its existing permission until deadline. Neither
retained state nor a reservation indicates real-time presence.

Deployment remains a restricted family-testing service. Apply least
privilege, HTTPS, rate limits, secure backups, actual TLS/ACL negative tests,
PostgreSQL concurrency tests, GNOME enforcement tests and privacy review
before wider rollout. No automatic public registration or full data-erasure
workflow is implemented. No claim of production-grade isolation merely
because unit tests pass.

Historical broker-first/HA proposal: [original deployment document](https://github.com/poeml/screentime/blob/39435601de345426b9759b4db1e65471628ea8b4/docs/deployment.md).
