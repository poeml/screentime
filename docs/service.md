# Running the probe permanently

The probe is only useful if it runs for days. The package therefore ships a
service unit, not enabled or started automatically. On a test machine where
observation is wanted, explicitly enable and start it:

```bash
sudo systemctl enable --now screentime-probe
systemctl status screentime-probe
journalctl -u screentime-probe -n 20
ls -l /var/log/screentime-probe/
```

The unit runs as root (needed to see every session), restarts on failure after
30 s, and is hardened: no new privileges, no home directories, read-only system
except `/var/log/screentime-probe`, only `AF_UNIX` sockets. The probe needs no
network and the unit does not give it any.

## Rotation and retention

The probe writes one file per UTC day and starts a new one at midnight UTC.
Files older than 30 days are deleted at startup (`--keep-days`, `--no-prune`).
At roughly 15 KiB per day the whole retention period is under 500 KiB, so
logrotate is not involved and `logrotate.d` stays untouched.

Rotation happens while the probe runs: the writer reopens on the day change, so
a long-running probe needs no restart at midnight.

## Deliberate stop

`systemctl stop screentime-probe` then `systemctl disable` keeps it stopped.
The package does not automatically start the probe. After upgrades, check
its state and explicitly restart an already running probe if necessary.

Note that the data are the point of the exercise. Removing the package leaves
`/var/log/screentime-probe` in place, so an uninstall does not destroy the
measurements.

## On a machine that suspends

The unit does not take a wake lock and does not prevent suspend. During
suspend no records are written — nothing happens then. On resume the probe
writes one `clock_gap` record with the duration, which is how suspended time
is separated from screen time later.
