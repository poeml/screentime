# ScreenTime

Device-spanning screen time credits for Debian and GNOME. Parents grant or
withdraw time in Home Assistant; each child has their own account; several
children can use the same machine. There is no default allowance, no daily
credit and no midnight reset — a balance stays until it is spent.

This repository is at **stage 0.1**: the feasibility probe only. Nothing here
enforces anything yet.

## Status

| Phase | What it needs | State |
|---|---|---|
| 0.1 | Locking enforced on Debian 13 / GNOME through the real authentication paths | **in progress** |
| 0.2 | SQLite invariants, idempotency, crash and migration tests | not started |
| 0.3 | MQTT lease protocol | not started |
| 0.4 | Home Assistant discovery and confirmed actions | not started |
| 0.5 | Three Debian packages, OBS builds | not started |
| 0.6 | Desktop warnings and release requests | not started |

The gate order matters. If GNOME and PAM cannot reliably refuse a locked-out
child — including on the unlock path, alternative authentication, user
switching, and with a crashed enforcement service — the rest of the
architecture is pointless. See `docs/testplan-0.1.md`.

## What is here

- `DESIGN.md` — the technical specification (German, draft 0.1).
- `src/screentime/` — `screentime-probe`, plus clock and logind helpers.
- `docs/probe-format.md` — the JSON Lines record schema.
- `docs/testplan-0.1.md` — the Gate 0.1 checklist to work through on a test VM.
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

It installs no service, changes no PAM configuration, publishes nothing, and
can be removed without residue. Records land in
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
sudo apt install ../screentime-probe_0.1.0-1_all.deb
```

Tests run without any dependency: `python3 -m unittest discover -s tests`.

## Building for the test machine (OBS)

`packaging/obs/` holds the `_service` file that lets the openSUSE Build
Service build this repository as-is: it extracts the source tree, so the
`debian/` directory is never copied and never drifts. See
`packaging/obs/README.md` for the first upload and for switching the service
to tag-following mode after a release.

## Licence

GNU General Public License, version 3 or later (GPL-3.0-or-later). See
[LICENSE](LICENSE). Every source file carries a `SPDX-License-Identifier`
line, so tooling and future contributions stay unambiguous.

The GPL is a deliberate choice for a program of this kind: this software sits
between a child and their machine, and it is meant to be auditable by the
people it constrains. Anyone who runs it should be able to read, change and
rebuild it — including the parent who administers the machine and the child
who grows up into one.
