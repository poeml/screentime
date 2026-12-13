# 0006 — A standalone web service, not a Home Assistant dependency

> Historical decision record; not current operating instructions. Current note: the portal uses PostgreSQL identities and the SQLite authority through MQTT (ADR 0009); a PostgreSQL ledger is deferred, not implemented. The hosted family-testing service exists.
> [Current design](../../DESIGN.md) · [Documentation index](../README.md)

- Status: accepted (direction); implementation in stages
- Date: 2026-12-08
- Amends: the frontend and deployment plans in DESIGN.md, not the v1 device protocol.

## Context

A household should not need to operate a broker, database, Home Assistant or
a server to use ScreenTime. The parent should be able to grant time from a
phone while the child is elsewhere. The same per-child balance should
eventually cover every supported desktop and mobile device. Switching devices
must not mint credit.

## Decision

Use Python, Django, PostgreSQL, Apache over HTTPS and a responsive, installable
web interface (PWA). Home Assistant may be an optional integration later; it
is not the primary frontend. Existing MQTT/TLS device transport and the Linux
client remain intact until there is a tested replacement. No browser receives
a broker private key or accesses the database directly.

Keep self-hosting possible. A hosted service is a future deployment option,
not a reason to require a cloud connection for self-hosted families. Windows,
macOS, iOS and Android enforcement need their own feasibility gates; an
ordinary web app cannot enforce screen time on those platforms.

## Authority and isolation

There must be exactly one authority for credit, reservations and settlement.
The current SQLite Store remains that authority for existing installations.
The first web slice is an isolated development adapter against a disposable
local ledger, not a production bridge. PostgreSQL holds the web identity
and family membership data. It does not contain a second credit balance.

Before hosted deployment, move the authoritative ledger and lease state to a
transactional PostgreSQL backend behind the existing domain interface. Test
migration, operation-id idempotency, concurrent credit/reservations, reboot
recovery and old/new device protocol compatibility. Do not silently switch a
running client to a new ledger or let two authorities accept grants.

Families, parents, children and devices are separate entities. Every read
and write is authorized against membership; knowing a child or device ID is
not authorization. A legacy child ID is globally unique during the adapter
phase. The hosted protocol/credentials need explicit tenant binding and
per-device enrollment, revocation and isolation tests. Public signup,
pairing, child sessions, abuse prevention, account deletion, backups and
recovery must be designed and tested before accepting external families.

A production web process must not be root or have access to device private
keys. Prefer a narrowly scoped internal command interface to granting Apache
direct access to the existing SQLite database. Deploy via Apache only after
that boundary, TLS, secure cookies, rate limits and secrets management have
been tested. Neither existing systemd units nor OBS dependencies change in
this first slice.

## First slice

Authenticated parents can see their family's mapped children, the remaining
balance including open reservations, and issue positive credits with stable
operation IDs using the existing Store. Use a disposable ledger; no public
registration or production deployment. PostgreSQL is the default web
database; tests can use an isolated SQLite identity database. Later add
pause/resume with explicit semantics for open leases, requests, pairing,
a real PWA installation/offline shell and a versioned API. An offline
frontend must not show stale credit as current or queue a grant invisibly.
