# Deployment: a broker on the internet, a server on the house server

The pieces, and where they go:

| piece | where | why there |
| --- | --- | --- |
| broker (Mosquitto) | any internet-facing host | every client connects *out* to it; a laptop at a friend's house, in a train, on a phone hotspot |
| screentime-server | the house server | holds the ledger; talks to the broker as a client, so it needs no open port |
| screentime-client | each child's machine | runs as root, meters the login, ends the session |
| Home Assistant | wherever it is | publishes commands, shows retained `state` |

Nothing here needs port forwarding to the children's machines.  The client
always dials out.  If the broker runs on the internet-facing host, that host needs **8883**
forwarded — and only 8883; the server needs no open port at all, because it
talks to the broker as a client too.

## The broker is a separate instance

Run a Mosquitto that belongs to this project, not the one Home Assistant is
already using.  Two reasons:

* **Blast radius.**  The HA broker holds Zigbee, MQTT-discovery, whatever else.
  A broker that the internet can reach, with certificates handed out to
  children's laptops, should not also be the bus for the house.
* **ACL as the only boundary.**  The broker is the only thing that decides who
  may speak for which child.  Keep that decision in one small config instead of
  merging it with everything else.

A second instance on the same host is enough: different port (8883), different
configuration and data directory, and its own unit rather than the packaged
`mosquitto.service`:

```ini
# /etc/systemd/system/screentime-broker.service
[Unit]
Description=ScreenTime MQTT broker
After=network-online.target

[Service]
Type=simple
User=mosquitto
Group=mosquitto
ExecStart=/usr/sbin/mosquitto -c /etc/mosquitto/screentime.conf
Restart=on-failure
# Certificates and the ACL live here; the state directory is separate from
# the house broker's.
ReadWritePaths=/var/lib/mosquitto-screentime

[Install]
WantedBy=multi-user.target
```

### Listener and TLS

```conf
# /etc/mosquitto/screentime.conf
per_listener_settings true

listener 8883
allow_anonymous false
cafile   /etc/mosquitto/screentime/ca.crt
certfile /etc/mosquitto/screentime/broker.crt
keyfile  /etc/mosquitto/screentime/broker.key
require_certificate true
use_identity_as_username true
tls_version tlsv1.2

# No plain listener at all.  A client that cannot verify the broker is a
# client that can be pointed at a fake one.
```

`use_identity_as_username` takes the username from the certificate's CN, so the
ACL below names certificates, not passwords.

### ACL

The ACL is the only thing that decides who may speak for which child, so it is
worth being explicit rather than clever.  Note the topic shape first:

```
screentime/v1/<child>/<device>/up      device -> server
screentime/v1/<child>/<device>/down    server -> device
screentime/v1/<child>/cmd              Home Assistant -> server
screentime/v1/<child>/state            server -> everyone (retained)
screentime/v1/<child>/ack              server -> Home Assistant
```

Device topics carry **two** variable levels, `<child>/<device>`.  A mosquitto
`pattern` substitutes `%u` into exactly **one** level, so a certificate named
`ada-laptop` cannot be wildcarded onto `ada/laptop/up`.  The grant is
therefore spelled out per device — one block per certificate:

```conf
# The house server reads every device and answers it.  Its certificate has CN
# "server", which becomes its username.
user server
topic read  screentime/v1/+/+/up
topic write screentime/v1/+/+/down
topic write screentime/v1/+/state
topic read  screentime/v1/+/cmd
topic write screentime/v1/+/ack

# Home Assistant commands and observes, nothing else.
user homeassistant
topic write screentime/v1/+/cmd
topic read  screentime/v1/+/ack
topic read  screentime/v1/+/state

# Devices
user ada-laptop
topic write screentime/v1/ada/laptop/up
topic read  screentime/v1/ada/laptop/down

user sam-desktop
topic write screentime/v1/sam/desktop/up
topic read  screentime/v1/sam/desktop/down
```

With that, a compromised child laptop can ask for time and read its own
leases.  It cannot publish as a sibling, cannot publish on `cmd` (so
`policy/set` and `revoke` are out of its reach), and cannot forge `state`.

`chmod 0700` the ACL: mosquitto 2.0 warns about a world-readable one and later
versions refuse it.

### Do not subscribe with `#`

Home Assistant cannot subscribe to `screentime/v1/#`.  A wildcard subscription
is only accepted when the ACL covers every topic it could match, so the broker
drops it — silently, from the dashboard's point of view.  Subscribe to the
concrete topics instead:

```
screentime/v1/+/state
screentime/v1/+/ack
```

The same applies to the server: `screentime/v1/+/+/up`, not `screentime/v1/#`.

## Setting it up

`screentime-broker-setup` (installed as `/usr/sbin/screentime-broker-setup`
by the `screentime` package; the source is `tools/broker-setup.sh`) writes all
of the above.  Rehearse in a scratch directory first — `init` without
`--install` writes into the current directory and touches nothing outside it:

```bash
sudo screentime-broker-setup init --host broker.example.org --install
sudo screentime-broker-setup client server
sudo screentime-broker-setup client homeassistant
sudo screentime-broker-setup client ada-laptop --child ada --device laptop
sudo screentime-broker-setup client sam-desktop  --child sam   --device desktop
sudo screentime-broker-setup check
sudo systemctl enable --now screentime-broker
```

`init` creates a ten-year CA, a broker certificate carrying the name clients
dial (a SAN — a modern client refuses a cert without one, however correct the
CN is), the configuration and the unit.  `client` issues one certificate per
identity and adds its ACL block; it refuses a CN that is not a valid topic
component.  `revoke ada-laptop` removes the key and the ACL block.

Each device gets `ca.crt`, its own `.crt` and `.key`.  `--child`/`--device` are
what the topic will say: a mismatch here is the failure where the client
connects, publishes, and is told nothing.

## Accounts, before any certificate can be useful

A certificate proves *which device* is talking.  It says nothing about whether
that device's account exists: the server looks the child up in its database
and, if it is not there, answers with a lock.  Nothing in the daemons creates
accounts, so a fresh install needs this step:

```bash
sudo screentime-admin child add ada "Ada"
sudo screentime-admin device add ada-laptop "Ada's laptop"
sudo screentime-admin allow ada-laptop ada
sudo screentime-admin credit ada 2h --reason "starting budget"
sudo screentime-admin policy ada 15m
sudo screentime-admin show
```

The three names are not interchangeable, and only two of them are real data:

- **`ada-laptop`** — the device id.  It is also the certificate's CN and the
  MQTT username, because `use_identity_as_username` takes the CN.  It appears
  in topics and in `show`, never in the ledger, and it is the one you may
  choose freely.
- **`ada`** — the account id.  It goes literally into the topic
  `screentime/v1/ada/laptop/...` and into every ledger row.  This must match
  `--child` in the certificate exactly; a certificate for `ada` cannot bill
  `sam`.
- **`laptop`** — the device name as a child of the account: the second topic
  level and the `device` field of a lease.  It is what the parents' view will
  list, so name it the way you want to read it.

`credit` is the only way time enters the ledger; spending happens through
leases.  `policy` sets how much of that time arrives per grant (ADR 0005) --
the client never names a length.  `block` stops new leases immediately without
touching the balance.

`screentime-admin` needs root, because the database belongs to the server's
dynamic user.

## Certificates

One CA, then one certificate per identity — `ada-laptop`, `server`,
`homeassistant`.  The CN is the identity, so it must match the topic:

```
CN=ada-laptop      client on ada's laptop
CN=sam-desktop       client on sam's desktop
CN=server             the account holder
CN=homeassistant      the dashboard
```

Ten-year self-signed CA is fine here; it is a family, not a certificate
authority.  Losing a laptop means revoking one certificate — which is why each
device has its own and they are not shared.

## Upgrading a machine that already has 0.1.x

Up to 0.2.0 the probe package shipped its own copy of the Python module, so the
first machine to upgrade hit:

```
trying to overwrite '/usr/lib/python3/dist-packages/screentime/__init__.py',
which is also in package screentime-probe (0.1.6-1)
```

That is fixed from 0.2.0-4 on: the module lives in `screentime` only, and that
package declares `Replaces`/`Breaks` against `screentime-probe (<< 0.2.0)` so
dpkg hands the file over.  On a machine left half-installed by the failure:

```bash
sudo dpkg --configure -a
sudo apt update && sudo apt install --only-upgrade screentime-probe screentime
dpkg -l screentime screentime-probe | tail -2
```

Both should read `0.2.0-4`.  If `apt` still refuses, `sudo apt -f install` lets
it finish the transaction it already started; there is no need to force
anything, and `--force-overwrite` should stay unused — it hides this class of
error rather than fixing it.

## The server on the house server

```bash
sudo apt install --no-install-recommends screentime
sudo install -m 600 /etc/screentime/server.crt ...   # the four files from above
sudoedit /etc/screentime/server.toml
sudo systemctl enable --now screentime-server
journalctl -u screentime-server -f
```

The unit carries `ConditionPathExists=/etc/screentime/server.toml`: on a
machine without a configuration it stays inactive instead of crash-looping.
That matters because the *same package* is installed on the children's
machines, where the server is not wanted.

`--no-install-recommends` keeps the client off this host: since 0.6.1 the
client is its own package, and `screentime` recommends it so that an upgrade
from an older version does not silently remove a running client.  On a server
there is nothing to enforce, so the recommendation is skipped and with it
`python3-dbus-next`, which only the client needs.

The unit runs under `DynamicUser=yes` with `StateDirectory=screentime`, so the
ledger lives in `/var/lib/screentime/` and nothing outside it is writable.

That is a symlink systemd creates: `DynamicUser` puts the real directory in
`/var/lib/private/screentime/` and points `/var/lib/screentime` at it, so the
service's throwaway UID cannot reach anything next to it.  Do not create
`/var/lib/screentime` yourself with `mkdir` or a tmpfiles rule -- systemd owns
that path, and a plain directory in its place would be both a surprise and a
harmless-looking warning in `systemd-tmpfiles` every upgrade.  To read the
ledger, use the private path:

```bash
sudo sqlite3 /var/lib/private/screentime/ledger.db '.tables'
```

## A client on a child's machine

```bash
sudo apt install screentime-client
sudoedit /etc/screentime/client.toml    # child, device, user, broker, certs
sudo systemctl restart screentime-client
```

`enforce = false` first.  In that mode the client meters and logs but never
ends a session — the way to see whether it agrees with reality before it can
turn a screen off.

Then, when the numbers look right:

```toml
enforce = true
```

`user` is required in that mode: without it the client would not know whose
session to end, so the configuration is refused rather than guessed.

## Home Assistant

Point the MQTT integration at a *second* connection to the broker (same host,
port 8883, client certificate `homeassistant`).  Then:

* **Give time** — publish to `screentime/v1/ada/cmd`:

  ```json
  {"v":1,"type":"policy/set","id":"ha/1","chunk_s":7200}
  ```

  `chunk_s` is the length of one grant, a multiple of 300.  7200 is two hours,
  which is the train: the laptop gets a two-hour lease, and then it does not
  need the network for two hours.

* **Revoke** — `{"v":1,"type":"revoke","id":"ha/2","reason":"dinner"}`
  ends the session now and refuses new time until `unblock`.  It is sticky on
  purpose: settling one lease would be followed by a fresh grant a second
  later.

* **Watch** — subscribe to `screentime/v1/ada/state`.  It is retained, so a
  restarted dashboard has the balance without waiting for a heartbeat.

Every command gets an `ack` on `screentime/v1/ada/ack` with the same `id`.

## What this does not solve

The broker is reachable from the internet, and that is a real surface.  What
it buys, and what it costs:

* **Buys:** the child's machine works away from home; no inbound port on the
  family network; one revocation point.
* **Costs:** the broker is now the one thing that must stay patched, and its
  certificates are the keys to the account.  Keep `require_certificate` on, do
  not add a password listener "for testing", and keep the ACL small.
* **Does not buy:** revocation while offline.  A two-hour lease is two hours.
  That is ADR 0004, chosen deliberately.
