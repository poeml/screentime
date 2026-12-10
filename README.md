# Zeitfarm (ScreenTime)

**Screen time credits, not daily limits.**

[Deutsch](README.de.md) | English

Zeitfarm helps families manage screen time across Debian/GNOME computers.
Parents manage each child's time account in a dedicated web portal; children
spend their credit across devices. No midnight reset, no automatic refill —
what is granted stays until it is used.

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
- **Safe first setup:** paired clients start with enforcement disabled.
  Measurement and accounting still take place in this mode.

## Install

Debian 13 (trixie), from the openSUSE Build Service repository `home:poeml`:

```bash
echo 'deb http://download.opensuse.org/repositories/home:/poeml/Debian_13/ /' \
  | sudo tee /etc/apt/sources.list.d/home:poeml.list

curl -fsSL https://download.opensuse.org/repositories/home:/poeml/Debian_13/Release.key \
  | gpg --dearmor | sudo tee /etc/apt/trusted.gpg.d/home_poeml.gpg > /dev/null

sudo apt update
# On a child's computer:
sudo apt install screentime-client
# On the account server / broker host:
sudo apt install --no-install-recommends screentime
# On the parent web portal host:
sudo apt install screentime-web
```

Package repositories also exist for `Debian_12` and `Debian_Unstable`;
substitute the name in both repository and key URLs. The primary desktop
test target is Debian 13 with GNOME.

| Package | Purpose |
| --- | --- |
| `screentime` | Shared library, ledger server, administration and broker setup |
| `screentime-client` | Desktop client, pairing tool and systemd units |
| `screentime-web` | Django parent portal, with optional MQTT authority |
| `screentime-probe` | Optional read-only logind diagnostics |

Installation alone does not configure the web server or connect it to a
live ledger. See the documentation below before enabling enforcement.

## Status

| Component | State on main |
| --- | --- |
| Ledger, MQTT transport and leases | Implemented; regression tests exist |
| Usage settlement and offline operation | Persistent usage reports, suspend-aware accounting and reconciliation implemented |
| Parent portal | Responsive German/English interface, family and child management, balances and history |
| Live parent controls | Credit, deduction, reset, pause/resume and lease withdrawal implemented |
| Device enrollment | HTTPS pairing, per-pair credentials, revocation and systemd instances implemented |
| GNOME desktop client | Event-driven session monitoring, lock requests and denial latch implemented; real-world enforcement validation ongoing |
| Desktop notifications | Remaining time, urgent warnings, credit and denial messages implemented; German/English localization added on main, validation pending |
| Debian packages | OBS packaging for server, client, web portal and probe |
| Authenticated local parent override and robust enforcement | Further development and testing needed |

The latest package changelog is [debian/changelog](debian/changelog).
Features on main may not yet be available in published packages. Do not
interpret implemented features as a completed security audit or successful
family acceptance test.

## Documentation

| Guide | Purpose |
| --- | --- |
| [Documentation index](docs/README.md) | Technical guides |
| [Manual setup](docs/setup.md) | Older broker/server/client checklist; some instructions predate the portal |
| [Parent portal](web/README.md) | Web setup and development preview |
| [Web deployment](web/deployment.md) | Restricted HTTPS deployment |
| [Client runtime](docs/client-runtime.md) | Linux client and rollout checks |
| [Desktop localization](docs/desktop-i18n.md) | Language selection and acceptance checks |
| [Ledger](docs/ledger.md) / [Wire protocol](docs/wire.md) | Account model and messaging |
| [Design](DESIGN.md) / [ADRs](docs/adr/) | Technical specification and decisions |

Some technical guides describe earlier development stages; consult the
changelog and current code before following them on a live installation.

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
