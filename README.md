# ScreenTime

Device-spanning screen time credits for Debian and GNOME. Parents grant or
withdraw time in Home Assistant; each child has their own account; several
children can use the same machine. There is no default allowance, no daily
credit and no midnight reset — a balance stays until it is spent.

This repository is at **stage 0.3**: the ledger, the lease protocol and the
transport exist and are tested; nothing here enforces anything by default.

**Setting it up?** Start with [docs/setup.md](docs/setup.md) — the ordered
checklist, from adding the repository to the first granted minute.

## Install from the package repository

The packages are built and published by the openSUSE Build Service as
`home:poeml`.  Debian 13 (trixie):

```bash
# the repository
echo 'deb http://download.opensuse.org/repositories/home:/poeml/Debian_13/ /' \
  | sudo tee /etc/apt/sources.list.d/home:poeml.list

# its signing key
curl -fsSL https://download.opensuse.org/repositories/home:/poeml/Debian_13/Release.key \
  | gpg --dearmor | sudo tee /etc/apt/trusted.gpg.d/home_poeml.gpg > /dev/null

sudo apt update
sudo apt install screentime
```

`Debian_12` and `Debian_Unstable` are published as well; substitute the name in
**both** lines.  If they disagree, `apt` stops with `NO_PUBKEY` — the key is
then looked up in a repository that was never added.

This installs `screentime`, which carries all three programs.  Which one runs
is decided by configuration, not by package choice:

| command | runs on | configured by |
| --- | --- | --- |
| `screentime-broker-setup` | the internet-facing host | `--hostname` |
| `screentime-server` | the house server | `/etc/screentime/server.toml` |
| `screentime-admin` | the house server, by hand | `--config`, default above |
| `screentime-client` | each child's machine | `/etc/screentime/client.toml` |

Each unit carries `ConditionPathExists` for its configuration file, so a
service without one stays inactive instead of crash-looping.

The setup checklist also ships with the package, so it is on the machine being
configured: `/usr/share/doc/screentime/docs/setup.md.gz` (`zcat` it, the Debian
packaging compresses longer documents).

## Status

| Phase | What it needs | State |
|---|---|---|
| 0.1 | Locking enforced on Debian 13 / GNOME through the real authentication paths | **in progress** |
| 0.2 | SQLite invariants, idempotency, crash and migration tests | **done** |
| 0.3 | Lease handshake, MQTT transport | **done** (client, server, wire) |
| 0.4 | Home Assistant discovery and confirmed actions | not started |
| 0.5 | One Debian package for all three roles | done, published from OBS |
| 0.6 | Desktop warnings and release requests | not started |

The gate order matters. If GNOME and PAM cannot reliably refuse a locked-out
child — including on the unlock path, alternative authentication, user
switching, and with a crashed enforcement service — the rest of the
architecture is pointless. See `docs/testplan-0.1.md`.

## What is here

- `DESIGN.md` — the technical specification (German, draft 0.1).
- `docs/setup.md` — the setup checklist: repository, broker, server, accounts,
  clients, Home Assistant, and a table of what usually breaks.
- `src/screentime/` — the ledger (`store`), the lease state machine
  (`protocol`), the message format (`wire`), the server and the client, plus
  the probe and the clock and logind helpers.
- `docs/wire.md` — the message format: topics, envelopes, and why deadlines
  travel as durations.
- `docs/adr/` — the decisions, each with its rejected alternatives.
- `src/screentime/session.py` — which sessions may be charged screen time.
- `docs/probe-format.md` — the JSON Lines record schema.
- `docs/service.md` — running the probe as a systemd service.
- `docs/probe-findings.md` — what three probe runs showed.
- `docs/testplan-0.1.md` — the Gate 0.1 checklist to work through on a test VM.
- `src/screentime/store.py` — the time account: ledger, leases, idempotency.
- `docs/ledger.md` — how the account works and why, including the lease handshake.
- `docs/adr/` — decisions, with their reasons.

## The probe

`screentime-probe` records what logind reports about sessions over time:
who owns a session, which seat, whether it is active, the idle hint and the
locked hint, alongside `CLOCK_MONOTONIC`, `CLOCK_BOOTTIME` and
`CLOCK_REALTIME` and the kernel boot ID.

```bash
# one snapshot to the terminal
screentime-probe --once --stdout

# run as root on the test VM for a day
sudo screentime-probe --interval 2 --output /var/log/screentime-probe
```

On a test machine, install the package and let the service do it:

```bash
sudo apt install screentime-probe
systemctl status screentime-probe
```

It changes no PAM configuration, publishes nothing, and can be removed
without residue (the measurements in `/var/log/screentime-probe` stay). See
`docs/service.md` for rotation, retention and what the unit is allowed to do. Records land in
`/var/log/screentime-probe/probe-YYYYMMDD.jsonl`, mode 0640, one JSON object
per line.

The probe measures three things the design currently guesses at:

1. How often a real Debian/GNOME machine changes lock and idle state, and with
   what latency — the basis for choosing lease lengths.
2. Whether `LockedHint` is trustworthy enough to be worth anything, by
   comparing it against what actually happened on screen.
3. How much suspend and resume the machine sees, which decides whether the
   `CLOCK_BOOTTIME` deadline rule causes visible lockouts in practice.

## Building the package

```bash
sudo apt install devscripts debhelper dh-python python3-setuptools
dpkg-buildpackage -us -uc -b
sudo apt install ../screentime-probe_0.1.6-1_all.deb
```

Tests run without any dependency: `python3 -m unittest discover -s tests`.

## Reading the measurements

`tools/probe-summary.py` turns probe output into the figures the design needs
(H1 lock durations, H2 cycles per day, H3 suspends, H4 unclear consumption,
H5 volume):

```bash
tools/probe-summary.py /var/log/screentime-probe/probe-*.jsonl
```

## Building for the test machine (OBS)

The package is published from the openSUSE Build Service as
`home:poeml/screentime`, which is the shortest path to a test install:

```bash
sudo apt install screentime-probe   # with the home:poeml repository added
```

`packaging/obs/make-dsc.py` generates the Debian source package that OBS
builds, taking version, maintainer and build dependencies out of
`debian/control` and `debian/changelog` so the two cannot drift apart. See
`packaging/obs/README.md`.

```bash
osc checkout home:poeml && cd home:poeml/screentime
/path/to/screentime/packaging/obs/make-dsc.py --out .
osc add *.dsc *.tar.gz *.tar.xz
osc commit -m "screentime <version>"
osc results home:poeml screentime        # wait for "succeeded" on all repositories
```

A version number that stays the same while the tarball changes leaves the
mirrors serving a stale file under a matching name, which later fails as a
checksum mismatch.  Bump `debian/changelog` instead — and note that OBS expects
a Debian revision, so `0.3.0` is invalid where `0.3.0-1` is right.
