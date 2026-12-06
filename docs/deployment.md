# Deployment: a broker on the internet, a server on broker

The pieces, and where they go:

| piece | where | why there |
| --- | --- | --- |
| broker (Mosquitto) | the internet-facing host | every client connects *out* to it; a laptop at a friend's house, in a train, on a phone hotspot |
| screentime-server | broker | holds the ledger; talks to the broker as a client, so it needs no open port |
| screentime-client | each child's machine | runs as root, meters the login, ends the session |
| Home Assistant | wherever it is | publishes commands, shows retained `state` |

Nothing here needs port forwarding to the children's machines.  The client
always dials out.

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

```conf
# /etc/mosquitto/screentime/acl
# A device speaks only for itself.
pattern write screentime/v1/%u/up
pattern read  screentime/v1/%u/down

# The server reads every device and answers it.
user server
topic read  screentime/v1/+/+/up
topic write screentime/v1/+/+/down
topic write screentime/v1/+/state
topic read  screentime/v1/+/cmd
topic write screentime/v1/+/ack

# Home Assistant only commands and observes.
user homeassistant
topic write screentime/v1/+/cmd
topic read  screentime/v1/+/ack
topic read  screentime/v1/+/state
```

With that ACL a compromised child laptop can ask for time and read its own
leases.  It cannot read another child's state, cannot publish on `cmd`, and
cannot see a sibling's balance.  `policy/set` and `revoke` are `cmd`, so they
are out of its reach.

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

## The server on broker

```bash
sudo apt install screentime
sudo install -m 600 /etc/screentime/server.crt ...   # the four files from above
sudoedit /etc/screentime/server.toml
sudo systemctl enable --now screentime-server
journalctl -u screentime-server -f
```

The unit carries `ConditionPathExists=/etc/screentime/server.toml`: on a
machine without a configuration it stays inactive instead of crash-looping.
That matters because the *same package* is installed on the children's
machines, where the server is not wanted.

The unit runs under `DynamicUser=yes` with `StateDirectory=screentime`, so the
ledger lives in `/var/lib/screentime/` and nothing outside it is writable.

## A client on a child's machine

```bash
sudo apt install screentime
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
