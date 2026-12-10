# Linux client runtime (0.6.0)

The metering daemon uses a long-lived system D-Bus connection and a
single Paho network loop. logind signals invalidate the snapshot; a
10-second reconciliation handles missed signals. Unknown session state
does not settle a running lease. The old loginctl probe is still available
but the meter does not call it periodically.

The main asyncio thread owns the lease state. MQTT replies for earlier
requests or sessions are ignored. The lease clock still uses CLOCK_BOOTTIME
and a first grant must arrive within 30 seconds; an existing grant is not
extended during an outage. Dry-run denial retries after 30 seconds without
disconnecting. The desktop notification runs in a short-lived systemd unit
under the selected UID, not by setreuid in the daemon. A failed notification
does not change the lease. Locking uses logind D-Bus methods, with loginctl only as an outage fallback;
it is not proof of tamper-resistant GNOME enforcement.

## Upgrade and verification

Install screentime and its Debian python3-dbus-next dependency, then restart
the specific enabled client instance. Existing TOML, certificates, server
protocol and ledger stay unchanged. No migration or re-pairing.

Verify idle and active CPU/threads, no recurring loginctl execve, login,
logout, lock/unlock, network loss and recovery, a restarted client in
the last third of a lease, and notification delivery both via --notify-test
and from the regular running service. Dry-run still charges time.

Remaining limitations: logind LockedHint is not proof of a real lock;
initial unreadability of logind cannot identify a session, and the offline
reservation protocol is not yet a full replay/boot-ID-safe protocol. The
first-grant grace, pause and multi-device semantics still require practical
enforcement testing. A transient notification unit may be denied by local
system-manager policy; do not weaken the daemon sandbox to work around it.

## Desktop warning presentation (0.6.0-2)

Normal status and earlier warnings use ordinary notifications. The final
minute is sent as critical with a warning icon and save-work reminder.
GNOME Shell ignores the requested expiration duration; critical banners
are intended to remain until dismissed, but presentation is controlled by
the desktop. The notification is not a live countdown or enforcement;
it may outlast the remaining time or a subsequent grant. Test via
`screentime-client --config PATH --notify-critical-test` without metering.

## Credit push (0.6.1)

The web authority sends a non-retained credit/changed hint on the existing
per-device down topic after committing a new credit or a resume operation.
Only currently authorised device pairs are addressed. The hint carries the
booked amount and account balance at booking, not a local lease. A live
client interrupts its denied-session retry or checks an existing lease;
only a correlated lease answer can authorise more use. Replayed web
operations do not announce old bookings again, and the client deduplicates
recent MQTT messages. Push is best effort; offline devices do not receive
old desktop notifications and still have the ordinary retry path. A locked
screen is not unlocked automatically. The notification may be suppressed by
the desktop or not delivered when no user bus exists. Direct CLI ledger
credits are not included in this push path.

## Returning outstanding grants (0.7.0)

Schema 5 adds a durable live-adjustment barrier. After the parent's request
commits, the server sends lease/return for each outstanding reservation.
A client invalidates the old lease and any pending reply before acknowledging
lease/returned. For suspension or reset, the real-enforcement client waits
until the monitored session is no longer chargeable; dry-run simulates this.
For a debit it attempts an uninterrupted replacement grant with at most a
three-second handoff, bounded by the previous local deadline. Without a
replacement it requests a lock. Server settlement uses its own elapsed
reservation as a floor. A lost acknowledgement is retried and an unreturned
reservation is conservatively charged at expiry, never released early.
No new lease is granted across the barrier. Once all old reservations are
settled, the requested debit or reset commits once; control/done wakes the
client. The server repeats return requests and can answer late duplicate
acknowledgements after completion. Old clients cannot acknowledge this
protocol; their outstanding grants must expire or close normally.

This confirms reservation return, not physical screen security. GNOME's
LockedHint is still not tamper-proof; dry-run does not lock at all. The
portal deliberately says requested while a barrier is pending, and suspended
means the authority refuses new grants. Existing offline grants and the
preexisting relative-deadline protocol are not proof of instant remote lock.
Direct ledger administration and legacy Home Assistant revoke semantics are
not the new web control workflow; avoid concurrent administrative changes
while a live adjustment is pending. Back up the ledger before the schema 5
migration. Server startup migrates automatically; downgrade is not automatic.

## Entry notifications (0.7.0-2)

When a chargeable graphical session begins (including an observed unlock),
show the remaining account credit reported by its first accepted lease.
Do not repeat the welcome on renewals or a live debit handoff. A top-up
notification already showing the balance takes its place during entry.
In the final minute the configured urgent warning takes precedence. The
welcome is best effort, not permission to use a device without a lease.
The snapshot is local remaining time plus unreserved account credit; other
devices' outstanding reservations are not included. Notification language
remains English until the client translation work. INFO lease logs put the
usable total first and use compact durations; IDs and protocol details are
at DEBUG level.

## Future local parent override

Keep ordinary credits on the central authority. A local privileged parent
UI could use a narrowly scoped authenticated service, with administrative
approval through polkit and a separate parent-authority credential. A device
certificate must never gain permission to issue credits. Distinguish a
normal credit from temporary adult use; the latter needs explicit expiry,
visible status, audit and automatic restoration of the child policy. Do
not cache an administrator password or silently bypass offline accounting.
No local override is implemented yet.
