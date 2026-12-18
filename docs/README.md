# Zeitfarm documentation

These guides describe the code in this checkout. For deployed systems compare the installed package version with the [Debian changelog](../debian/changelog).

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
- [Ledger schema 12 and accounting](ledger.md)
- [MQTT v1 device protocol and trusted web RPC](wire.md)
- [Client runtime](client-runtime.md), [desktop localization](desktop-i18n.md)
- [Probe service](service.md), [record schema](probe-format.md)
