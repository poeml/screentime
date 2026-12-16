# Zeitfarm (ScreenTime)

**Screen time credits, not daily limits.**

[Deutsch](README.de.md) | English

Zeitfarm helps families manage screen time across Debian/GNOME computers.
Parents manage each child's time account in a dedicated web portal; children
spend their credit across devices. There is no midnight reset: unused credit
stays available. Parents can optionally configure a daily minimum balance
and recurring downtime for each child.

> **Development status:** early family testing, not a production-ready
> parental-control product. Screen locking and accounting need further
> real-world validation.

## How it works

- **One account per child**, independent of the computer. Several children
  can share a computer, and one child can use several computers.
- **Parents decide:** grant or deduct time, reset the balance, or pause and
  resume usage independently of the remaining credit.
- **A central ledger** records credits and consumption. Clients request
  time-limited grants (leases) over MQTT; an existing grant can continue
  offline until its deadline.
- **Linux client:** observes graphical sessions, accounts for chargeable
  use, warns before time runs out and requests a screen lock when required.
- **Explicit activation:** connect only, immediately enforce screen time, or
  select test mode (accounting without locking). Unlimited use preserves paid credit.

## Install

Debian 13 (trixie), from the openSUSE Build Service repository `home:poeml`:

Follow [APT setup](docs/setup.md#1-package-repository) if the repository is not configured.

```bash
# On a child's computer (graphical setup):
sudo apt install screentime-setup
# Or command-line / SSH only:
sudo apt install screentime-client
# On the account server / broker host:
sudo apt install --no-install-recommends screentime
# On the parent web portal host:
sudo apt install screentime-web
```

The primary desktop target is Debian 13 with GNOME 48. Debian Unstable is
also built; Debian 12 is disabled in recent OBS results.

| Package | Purpose |
| --- | --- |
| `screentime` | Shared library, ledger server, administration and broker setup |
| `screentime-client` | Desktop client, pairing tool and systemd units |
| `screentime-web` | Django parent portal, with optional MQTT authority |
| `screentime-probe` | Optional read-only logind diagnostics |
| `screentime-setup` | GTK/PolicyKit graphical enrollment and local management |
| `screentime-gnome` | Optional GNOME 48 lock-screen information (recommended by client) |
| `screentime-loadtest` | Isolated synthetic authority benchmark |

Installation alone does not configure the web server or connect it to a
live ledger. See the documentation below before enabling enforcement.

## Status

| Component | State on main |
| --- | --- |
| Ledger, MQTT transport and leases | Implemented; regression tests exist |
| Usage settlement and offline operation | Persistent usage reports, suspend-aware accounting and reconciliation implemented |
| Parent portal | Responsive German/English interface, family and child management, balances and history |
| Live parent controls | Credit, deduction, reset, pause/resume, unlimited use and lease withdrawal implemented |
| Device enrollment | HTTPS classic/QR pairing, inline child creation, scoped credentials, retirement and systemd instances implemented |
| GNOME desktop client | Event-driven session monitoring, lock requests and denial latch implemented; real-world enforcement validation ongoing |
| Desktop notifications | Remaining time, urgent warnings, credit and denial messages implemented; German/English localization added on main, validation pending |
| Debian packages | Seven packages, automated test-first OBS publication |
| Authenticated local parent override and robust enforcement | Further development and testing needed |

The latest package changelog is [debian/changelog](debian/changelog).
Features on main may not yet be available in published packages. Do not
interpret implemented features as a completed security audit or successful
family acceptance test.

## Documentation

| Guide | Purpose |
| --- | --- |
| [Documentation index](docs/README.md) | Technical guides |
| [Getting started](docs/user-guide.md) / [Deutsch](docs/user-guide.de.md) | Complete parent workflow, phone web app, pairing and everyday use |
| [Installation](docs/setup.md) | Current package and self-hosted service setup |
| [Parent portal](web/README.md) | Hosted authority and separate local development mode |
| [Web deployment](web/deployment.md) | Restricted HTTPS deployment |
| [Client runtime](docs/client-runtime.md) | Linux client and rollout checks |
| [Desktop localization](docs/desktop-i18n.md) | Language selection and acceptance checks |
| [Ledger](docs/ledger.md) / [Wire protocol](docs/wire.md) | Account model and messaging |
| [Design](DESIGN.md) / [ADRs](docs/adr/) | Technical specification and decisions |

Historical ADRs and early probe/test notes are not current installation instructions.
See the [current design](DESIGN.md) and the documentation index.

## For developers

```bash
PYTHONPATH=src python3 -m pytest -q
```

The Debian build also compiles translation catalogues and runs the web and
core test suites (unless disabled via DEB_BUILD_OPTIONS). See
[debian/rules](debian/rules) and [packaging/obs/README.md](packaging/obs/README.md).
The OBS source package generator reads metadata from debian/changelog and
debian/control.

The optional probe records logind session state without changing PAM or
publishing MQTT messages. See [docs/service.md](docs/service.md).
