# Setup, step by step

This is the checklist: what to type, in which order, and what the output
should look like.  The *why* is in `docs/deployment.md`; the message format in
`docs/wire.md`; the reasons for each decision in `docs/adr/`.

The order matters in one respect: **accounts come before certificates.**
A certificate issued for an account that does not exist connects fine and then
receives `lock` forever, which looks like a broker problem and is not.

Throughout, three names appear and mean different things:

| name | meaning | free choice? |
| --- | --- | --- |
| `<id>` | certificate name and MQTT username, e.g. `ada-laptop` | yes, unique, `A-Za-z0-9._-` |
| `<child>` | the account the time is booked on | must match the ledger |
| `<device>` | which machine of that child it is | must match the ledger |

## 0. Add the package repository

On every machine — broker, server, and each child's machine — the same package
is installed; only the configuration differs.  Debian 13 (trixie):

```bash
echo 'deb http://download.opensuse.org/repositories/home:/poeml/Debian_13/ /' \
  | sudo tee /etc/apt/sources.list.d/home:poeml.list

curl -fsSL https://download.opensuse.org/repositories/home:/poeml/Debian_13/Release.key \
  | gpg --dearmor | sudo tee /etc/apt/trusted.gpg.d/home_poeml.gpg > /dev/null

sudo apt update
# on a child's machine
sudo apt install screentime-client
# on the server, which needs no client
sudo apt install --no-install-recommends screentime
```

For Debian 12 or testing, replace `Debian_13` with `Debian_12` or
`Debian_Unstable` in both lines.

Install **without** the key first and `apt` refuses with `NO_PUBKEY`; that is
the sign the two lines disagree — the `Release.key` path must contain the same
repository name as the `deb` line.

Check what arrived:

```bash
screentime-admin --help
screentime-broker-setup --help
```

## 1. The broker, on the internet-facing host

Do not reuse the Mosquitto that Home Assistant already talks to.  A broker the
internet can reach should not also be the bus for the flat.

```bash
sudo apt install mosquitto
sudo systemctl disable --now mosquitto        # if it was already running
```

The setup script creates its own CA, the broker certificate, the config, the
ACL and a separate unit:

```bash
screentime-broker-setup broker --hostname broker.example.org
```

`--hostname` becomes the certificate's DNS name and **must** be the name the
clients use in `client.toml`.  A certificate for `broker.example.org` does not
match `192.0.2.10` or `example.org`.

It writes:

```
/etc/mosquitto/screentime/ca.crt
/etc/mosquitto/screentime/private/ca.key      keep this off every other host
/etc/mosquitto/screentime/broker.crt
/etc/mosquitto/screentime/private/broker.key
/etc/mosquitto/screentime/mosquitto.conf
/etc/mosquitto/screentime/acl
/etc/systemd/system/screentime-broker.service
```

Then:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now screentime-broker
sudo systemctl status screentime-broker
```

`active (running)` is the expected state.  If it restarts in a loop, the reason
is in `journalctl -u screentime-broker -n 30` — and the most common one is a
file mode the `mosquitto` user cannot read.  `check` catches that:

```bash
screentime-broker-setup check
```

which should end with

```
  mosquitto accepted the configuration
```

`check` runs as root, so it cannot prove that the service user may read
everything.  It checks permissions explicitly for that reason; trust its
verdict only if that section is present and green.

### 1b. Certificates for the other machines

One certificate per client machine, plus one for Home Assistant:

```bash
screentime-broker-setup client homeassistant
screentime-broker-setup client <id> --child <child> --device <device>
```

The script prints what the certificate is pinned to:

```
  this certificate may only use:
    screentime/v1/ada/laptop/up
    screentime/v1/ada/laptop/down
```

Read that output.  A typo in `--child` or `--device` is only repairable by
reissuing the certificate.

The server needs a certificate too, and `--install` issues it: the listener
asks for a certificate from every connection, and the server connects to it
like any other client.  If the server runs on the same host, `install` also
writes `/etc/screentime/{ca.crt,server.crt,server.key}` and a
`server.toml` that points at the **name in the broker certificate**, not
`localhost` — a client checks that name.

If the server runs on another machine, issue one and copy the three files:

```bash
screentime-broker-setup client server
```

To reissue, delete the old pair and run the command again:

```bash
sudo rm /etc/mosquitto/screentime/private/<id>.* /etc/mosquitto/screentime/<id>.crt
```

### 1c. Firewall

Only port 8883, and only where clients connect from the internet:

```bash
sudo ss -tlnp | grep 8883          # must show mosquitto listening
```

If the host is directly reachable, forwarding is not involved — open the port
in the firewall.  From outside, check with
`nmap -p 8883 broker.example.org`.

## 2. The server

On the house server.  If it is the broker host and `--install` ran there, the
certificates and `server.toml` are already in place — check and carry on:

```bash
sudo ls -l /etc/screentime/
```

Otherwise copy the three files from the broker (`ca.crt`, `server.crt`,
`server.key`; never `ca.key`) and write the configuration:

```bash
sudo install -d -m 755 /etc/screentime
sudo install -m 644 ca.crt server.crt /etc/screentime/
sudo install -m 600 server.key /etc/screentime/
sudoedit /etc/screentime/server.toml
```

```toml
[broker]
host = "broker.example.org"
port = 8883
ca_file = "/etc/screentime/ca.crt"
cert_file = "/etc/screentime/server.crt"
key_file = "/etc/screentime/server.key"

[screentime]
# the default, shown here because everything else depends on it
database = "/var/lib/screentime/ledger.db"
```

```bash
sudo systemctl enable --now screentime-server
journalctl -u screentime-server -n 20
```

The ledger appears on first start.  It is written by a service running under a
throwaway UID, so systemd keeps the real directory in `/var/lib/private/` and
symlinks `/var/lib/screentime` to it.  **Do not create that path yourself.**
To read the database, use the private one:

```bash
sudo sqlite3 /var/lib/private/screentime/ledger.db '.tables'
```

Expected tables: `children`, `devices`, `device_children`, `ledger`, `leases`,
`commands`, `policy`.  All empty at first — that is step 3.

## 3. Accounts and time

**Every `screentime-admin` command runs on the server machine**, the one holding
the database — not on a child's laptop, and not on the broker if those are
different hosts.  It reads `/etc/screentime/server.toml` and the ledger directly;
on any other machine it has nothing to read and says so.

A fresh ledger has no accounts.  Without one, a client connects, publishes, and
receives `lock` forever.

```bash
screentime-admin child add ada "Ada"
screentime-admin device add ada-laptop "Ada's laptop"
screentime-admin allow ada-laptop ada
screentime-admin credit ada 2h --reason "initial"
screentime-admin policy ada 15m
```

Then check that it looks right:

```bash
screentime-admin show
```

```
ada  Ada
    left       2h 00m  (given 2h 00m, used 0m 01s)
    in use     0m of a 15m running block  -- 1h 45m not yet handed out
    grant      15m per block
    devices    ada-laptop (Ada's laptop)
```

`given` is everything ever credited and does not fall as time is used; `used`
is everything ever booked.  `left = given - used`, rounded to the second.

`grant` is the block length one request receives; the client renews by itself.
`left` is the number a parent watches: unreserved credit **plus** the block
now running, so it ticks down every second.  The second line says how much of
that running block is already gone and how much credit has not been handed
out yet.

`left` is not the same as what may still be *reserved*.  When a block starts,
its whole length is reserved at once, so a figure that only showed free credit
would drop by 15 minutes per block and look frozen in between — which is
exactly how a healthy ledger was mistaken for a stuck one.  If `in use` is
larger than the running block, something is wrong; see `check` below.

The IDs here are the ones the certificates must carry.

Two more commands worth knowing:

```bash
screentime-admin leases        # every block: opened, granted, used, left, state
screentime-admin check         # refuse to let a bad ledger look like a quiet one
```

`leases` prints `no leases yet` plus the two commands to fix that when no device
has ever been granted time.

`check` exits non-zero and names the row when the ledger cannot be right:

- a reservation that does not cover its own window, or a window that starts in
  the future by this boot's clock;
- a booking that no lease accounts for — time gone from the balance with
  nothing to explain it, which is the only failure mode that looks entirely
  healthy from the outside;
- a settled lease that says it used a different number of seconds than was
  booked against it.

Run it after an upgrade, after a repair, and whenever a balance surprises you.

## 4. A client on a child's machine

Copy three files from the broker: `ca.crt`, `<id>.crt` and `<id>.key`.  Never
`ca.key`.

```bash
sudo install -d -m 755 /etc/screentime
sudo install -m 644 ca.crt <id>.crt /etc/screentime/
sudo install -m 600 <id>.key /etc/screentime/
```

```bash
sudo tee /etc/screentime/client.toml >/dev/null <<'EOF'
[client]
child = "ada"
device = "ada-laptop"
user = "ada"
enforce = false

[broker]
host = "broker.example.org"
port = 8883
ca_file = "/etc/screentime/ca.crt"
cert_file = "/etc/screentime/ada-laptop.crt"
key_file = "/etc/screentime/ada-laptop.key"
EOF

sudo systemctl enable --now screentime-client
journalctl -u screentime-client -n 30
```

Start with `enforce = false`: the client meters and logs, and ends no session.
Only when `screentime-admin show` on the server agrees with reality should it
become `true` — and then `user` must be set, because that is whose session ends.

### The countdown the child sees

Optional, and off by nothing: it needs a desktop with a notification daemon
and `libnotify-bin` (`notify-send`). Without them the messages are log lines.

```toml
[client.notifications]
warn_minutes = [15, 5, 1]
status_minutes = 15
status_from_minutes = 120
title = "Screen time"
```

| setting | meaning |
| --- | --- |
| `warn_minutes` | these are announced **once each**, at that many minutes before the end |
| `status_minutes` | standing reports on this rhythm; `0` turns them off |
| `status_from_minutes` | how far ahead the standing reports begin; `0` means as early as one fits |
| `title` | the summary line of the popup |

Everything is measured against **the child's balance** — credit left plus what
the running block holds — and not against the block. That distinction is not
cosmetic: the server grants 15-minute blocks, so a countdown tied to the block
would say "only 5 minutes left" and then "only 1 minute left" every quarter of
an hour, however many hours were still there, and the 15-minute warning could
never be reached at all.

A suspended laptop that wakes up past several marks does not get a burst of
them: it gets one honest line with the time that is actually left, and the
skipped marks count as said.

**When the first one comes.** With the defaults and four hours of credit, the
first popup is at **two hours** left (`status_from_minutes`), then every
fifteen minutes, and from fifteen minutes on the warnings take over: 15, 5 and
1. Nothing appears before that, however long the child has been at the screen.
That is why "I have seen no notification" is the expected answer for the first
two hours of a fresh account.

**Test it now, not in two hours:**

```bash
sudo screentime-client --notify-test
```

```
ok  delivered as ada over unix:path=/run/user/1000/bus
```

or the reason, for example:

```
FAILED  not delivered: notify-send exited 1: Cannot autolaunch D-Bus without X11 $DISPLAY
```

The same call, with the outcome kept instead of swallowed, so a countdown that
cannot be delivered says so once instead of pretending. In the journal, a
warning that did not arrive reads `notification not delivered (…)` and one that
did reads `notification delivered to ada` — the two are distinguishable
afterwards, which they were not before 0.4.10.

The channel is looked up at every send, not once at start-up: a client that
begins before the user's session bus exists would otherwise stay silent for the
whole session.

## 5. Home Assistant

Follow **[home-assistant.md](home-assistant.md)**: one certificate, one MQTT
integration, sensors, a ready-made dashboard and automations.

The dashboard reads.  It subscribes to `screentime/v1/state/<child>`
(retained, so a restarted dashboard knows the balance at once); it has no
permission to publish to the children's topics, so granting and blocking
stay with `screentime-admin` on the server.

## How often the client talks

Less than it looks. The client wakes once a second, but it only speaks when
there is something to ask: a `hello` when it holds no lease, and a `beat` when
the lease is two thirds gone, which for the default 15-minute block is every
ten minutes. Each question is retried every 30 seconds with the *same* message
id, so a lost answer cannot be applied twice; nothing is sent in between.

That is a few hundred bytes per minute at worst, and nothing at all while a
lease is running comfortably. A suspended laptop costs one message per minute
while it asks, and none once it sleeps.

## How much it writes to the journal

A healthy client is quiet: it logs a session start, a lease, the warnings the
child asked for, and nothing else.  The one place that used to be loud was a
broken link — the transport is retried every second, and a failure reported
each time meant one line per second for the whole outage.  Since 0.4.5 a
failure is reported once, then only every minute with a count.  The unit also
carries `LogRateLimitBurst`, so a bug that logs in a loop costs the journal a
bounded amount instead of the disk.

A line per second was also what a lease renewed enough times produced: the
client took the lease's whole *reservation* (which grows with every renewal)
for the length of one *block*, and waited to renew at a third of it — a
threshold that climbs out of reach.  It asked, the server answered
`continued` without extending, and the next tick asked again.  Since 0.4.11 the
threshold is a third of the block the server names in `chunk_s`, a `continued`
that extends nothing delays the next ask by 30 seconds, and repeated
`continued` lines are written once a minute rather than once a second.

journald rotates on its own (`SystemMaxUse`, usually 10 % of `/var`).  To see
where you stand, and to cap it if you want to:

```bash
journalctl --disk-usage
sudo journalctl --vacuum-size=200M
sudo journalctl -u screentime-client -u screentime-server --since "1 hour ago" | wc -l
```

## Where it usually breaks

| symptom | cause |
| --- | --- |
| client connects, always `lock` | no account, or `--child`/`--device` do not match the ledger |
| broker restarts in a loop | a file the `mosquitto` user cannot read; run `check` |
| `NO_PUBKEY` from `apt` | `deb` line and `Release.key` name different repositories |
| certificate rejected | `--hostname` at issue time is not the name in `client.toml` |
| every upgrade warns `already exists and is not a directory` | a plain `/var/lib/screentime` was created by hand; remove it and let systemd own the path |
| `screentime-admin` says *no such account* but the client still connects | the client talks to the broker; the account lives on the server. Two different machines, two different failures |
| server says `active (running)` but answers no client; `ss` shows CLOSE-WAIT with unread bytes | before 0.4.8: a restarted client re-sent `<device>/hello/1`, the store refused the reused id, and the exception killed paho's network thread. The socket stayed open, the process looked healthy. Upgrade |
| `journalctl --since "23:20"` says *No entries* although the log has them | a bare time means today. Use a full date: `--since "2026-12-07 23:20"` |
| `cannot read logind: loginctl list-sessions was killed by SIGTERM` | the stop killed the child along with the service. Harmless when it appears at the same second as `Stopping`; before 0.4.9 it also made the client say `session ended`, which was not true |
| no notification ever, and `journalctl \| grep notification` is empty | nothing is due yet: the first popup comes at `status_from_minutes` before the end, not at start-up. Test with `screentime-client --notify-test` |
| `notification not delivered: notify-send exited 1` | no notification daemon on the session bus, or the message reached the wrong bus. `notify-send` must run as the user, with `DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/<uid>/bus` |
| `cannot read logind (attempt 31)` in a run | logind is not answering. Time keeps being charged and a lock still happens, from the last session id that was seen |
| `session ended, client stopped` while someone is logged in | only logged when logind *answered* that no session is left. If the logind read failed, the loop says so instead |
| client says *connected*, ledger stays at the credited balance | the server is not running. The broker accepts the request and nobody answers it; `screentime-admin leases` is the fastest way to see this |
| `no answer to hello after 90s - is screentime-server running?` | exactly that. `systemctl status screentime-server`, then `journalctl -u screentime-server -n 30` |
| client keeps the old version after `apt upgrade` | fixed in 0.4.2; before that, `systemctl restart` both units by hand |
| server: `broker not reachable yet ... [Errno 13] Permission denied`, forever, while `mosquitto` is up | the key is `0600 root:root` and the server runs as an unprivileged user. It never reaches the network; `LoadCredential=` in the unit is what fixes it. `check` now says `STALE` if the unit lacks it |
| server says `broker not reachable yet`, client says `no answer to hello` | the same fault seen from both ends: the broker is up, nothing is subscribed. Look at the server first, not the network |
| `certificate verify failed: Hostname mismatch, certificate is not valid for 'localhost'` | `[broker] host` is missing or still `localhost`. It must be the DNS name in the broker certificate — the name clients dial. Refused at startup since 0.4.3, so this cannot look like a network fault any more |
| a `warn_minutes` warning every quarter of an hour | a client older than 0.4.3 measured the countdown against the block instead of the balance |
| `screentime-admin: no configuration at /etc/screentime/server.toml` | run on the wrong machine. The tool reads the ledger, so it belongs where `screentime-server` runs |
| the journal grows by a line per second during an outage | fixed in 0.4.5: failing sends are reported once, then once a minute. `journalctl --disk-usage` shows the current size; `journalctl --vacuum-size=200M` caps it |
| `show` says the balance never changes | it used to print free credit only, which moves once per block. Read `left`, or `screentime-admin leases`; then `screentime-admin check` rules out a ledger that contradicts itself |
