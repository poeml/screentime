# Zeitfarm documentation

Current baseline: 0.7.2-15 (13 December 2026). Check the installed version
and the [changelog](../debian/changelog). Implementation and tests, not old
design proposals, are the final reference for behaviour.

## Parents and desktop administrators

- [Erste Schritte und Alltag (Deutsch)](user-guide.de.md)
- [Getting started (English)](user-guide.md)
- [Parent authentication and passkeys](parent-security.md)
- [Graphical setup, editing and removal](graphical-setup.md)
- [Device-initiated pairing](device-pair.md)
- [GNOME lock-screen information](gnome-lock-display.md)
- [Unlimited use](unlimited.md) and [removing a child](child-retirement.md)

## Server operators

- [Package installation and self-hosted setup](setup.md)
- [Deployment architecture and trust boundaries](deployment.md)
- [Django portal](../web/README.md) and [HTTPS deployment](../web/deployment.md)
- [URL prefix deployment](portal-mount.md)
- [AppArmor](server-apparmor.md), [profiling](server-profiling.md)
- [OBS release process](../packaging/obs/README.md) (repository)

## Implementation and development

- [Current design (German)](../DESIGN.md)
- [Ledger schema 8 and accounting](ledger.md)
- [MQTT v1 device protocol and trusted web RPC](wire.md)
- [Client runtime](client-runtime.md), [desktop localization](desktop-i18n.md)
- [Probe service](service.md), [record schema](probe-format.md)
- [Architecture decision records](adr/) — dated decisions, not deployment instructions.
- [Early probe findings](probe-findings.md) and [original enforcement test plan](testplan-0.1.md)
  — historical evidence and still-useful test cases, not a passed acceptance gate.

Home Assistant is **not** required or supported as the parent frontend.
[Historical integration note](home-assistant.md). No public self-registration,
parent Web Push, native mobile application, application filtering or tamper-proof
pre-login enforcement is claimed by this release.
