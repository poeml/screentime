# Linux client runtime

The metering daemon uses a long-lived system D-Bus connection and a
single current Paho connection. logind signals invalidate the snapshot. A
10-second reconciliation handles missed signals. Unknown session state
does not settle a running lease. The optional diagnostic probe is independent of metering.

The main asyncio thread owns the lease state. MQTT replies for earlier
requests or sessions are ignored. The lease clock still uses CLOCK_BOOTTIME
and real enforcement allows only a three-second initial unanswered grant
attempt (30 seconds in test mode); an existing grant is not
extended during an outage. Dry-run denial retries after 30 seconds without
disconnecting. The desktop notification runs in a short-lived systemd unit
under the selected UID, not by setreuid in the daemon. A failed notification
does not change the lease. Locking uses logind D-Bus methods, with loginctl only as an outage fallback;
it is not proof of tamper-resistant GNOME enforcement.

## Upgrade and verification

Install/upgrade screentime-client with its matching screentime dependency.
Upgrade the authority and web first, including schema 12 / portal migration 0011.
The client package attempts to restart running instances; verify the actual
instance and logs. Existing TOML and certificates remain; no re-pairing
is needed merely for a package upgrade.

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

## Desktop warning presentation

Normal status and earlier warnings use ordinary notifications. The final
minute and the final pre-deadline warning can be critical, with save-work
reminders; denial notices are transient and normal urgency.
GNOME Shell ignores the requested expiration duration; critical banners
are intended to remain until dismissed, but presentation is controlled by
the desktop. The notification is not a live countdown or enforcement;
it may outlast the remaining time or a subsequent grant. Test via
`screentime-client --config PATH --notify-critical-test` without metering.

## Credit push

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

## Returning outstanding grants

The server persists a live-adjustment barrier. After the parent's request
commits, the server sends lease/return for each outstanding reservation.
A client invalidates the old lease and any pending reply before acknowledging
lease/returned. For suspension or reset, the real-enforcement client waits
until the monitored session is no longer chargeable; dry-run simulates this.
For a debit or a usage-mode change it attempts an uninterrupted replacement grant with at most a
three-second handoff, bounded by the previous local deadline. Without a
replacement it requests a lock. Legacy return settlement uses a conservative elapsed reservation floor;
negotiated metered leases use the durable final report described below. A lost acknowledgement is retried and an unreturned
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
Direct ledger administration and legacy privileged MQTT revoke semantics are
not the new web control workflow; avoid concurrent administrative changes
while a live adjustment is pending. Back up the ledger before migrations (current schema 12). Server startup migrates automatically; downgrade is not automatic.

## Entry notifications

When a chargeable graphical session begins (including an observed unlock),
show the remaining account credit reported by its first accepted lease.
Do not repeat the welcome on renewals or a live debit handoff. A top-up
notification already showing the balance takes its place during entry.
In the final minute the configured urgent warning takes precedence. The
welcome is best effort, not permission to use a device without a lease.
The snapshot is local remaining time plus unreserved account credit; other
devices' outstanding reservations are not included. Notification language is selected per desktop account (German/English;
see desktop-i18n.md). Unlimited grants have a separate entry message. INFO lease logs put the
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


## Durable usage accounting

The client and server negotiate durable_usage for **new** reservations.
The client records the first accepted reply and later renewals immediately,
checkpoints every five awake seconds, and persists final consumption before
sending usage/final. The root-owned state directory is
`/var/lib/screentime-client` (0700); each child/device identity has its own
0600 SQLite outbox and exclusive writer lock. The systemd units allow writes
there despite ProtectSystem=strict. Do not remove the outbox on upgrade.

The meter uses CLOCK_MONOTONIC for consumption within a chargeable session.
The existing CLOCK_BOOTTIME deadline is still a hard offline entitlement.
A detected suspend gap retires the old grant. Linux immediately starts a
fresh MQTT connection, even while the desktop is locked. The old network
loop stops in the background and queued callbacks from it are discarded.
After a successful subscription acknowledgement, pending reports, abandoned
requests and access checks are retried without waiting for the next timer.
An unanswered initial request keeps its original ID and entry deadline.
The previous final report must be acknowledged before a fresh grant.
A normal screen lock, user switch or
shutdown also closes the metering interval. No sleep delay inhibitor is
required for correctness. If offline, the report survives reboot and is
retried every two seconds when the daemon can run. A new lease is withheld
until the previous report is acknowledged. The client also records every
initial HELLO in the durable outbox before publishing. When no matching grant
is accepted before timeout, lock or session end, the pending request survives
restart. The client keeps the denial in effect and sends `hello/abandon`
until the updated authority acknowledges it, even while the screen is locked.
If that request created a new metered reservation, the authority closes it
with zero authorised consumption (including normal late refund rules); if it
only recovered an older lease, the older lease is not refunded. Accepting a
grant removes the pending request atomically with its usage checkpoint, so
an ordinary crash after acceptance still uses conservative usage recovery.
The authority must be upgraded first, as older versions cannot acknowledge
abandoned admissions. The three-second initial admission grace in real enforcement and the
three-second live debit/mode handoff are not new grants.

The authority still conservatively charges an expired unreturned grant in
full. For a negotiated metered lease, an authenticated final report can
correct that provisional charge, even if it arrives after expiry. Only the
same child/device may report. There is one immutable final report per lease;
the report and any correction commit atomically, before the ACK. Corrections
are append-only positive ledger entries linked to the original lease,
reducing reported spent time, not increasing parent-given credit. A parent
reset invalidates the refund rights of all earlier leases in its transaction,
including a zero-balance reset when provisional charges exist.

The protocol trusts the root-owned meter and device key; it does not claim
to resist a compromised root account. An unclean process restart on the
same kernel boot conservatively includes awake time since the checkpoint.
If an active checkpoint survives an abrupt reboot or unknown boot ID,
the last confirmed reservation is charged in full: the missing interval
cannot be reconstructed safely. A normal shutdown persists the final
report instead, so a normal reboot need not lose credit. A missed session
signal can still introduce up to the monitor's reconciliation interval
of uncertainty. No automatic retroactive refund of pre-0.7.1 leases occurs.
While a device is offline, the portal can temporarily show the conservative
balance; the correction appears on reconnect. A capped parent debit is not
retroactively expanded by a later correction; explicit reset does cancel
old refunds. Existing dry-run and GNOME lock limitations remain.

Keep the usage journal across updates. See [upgrade and backup](ledger.md#backup-and-upgrade).


## Identifying clients in the journal

Each paired systemd instance watches one configured Linux login. On the
usual single-seat desktop, only the foreground unlocked graphical session
is chargeable; a background logged-in user is not. The root-owned meter
logs the configured login, its own PID and the effective enforcement mode
on every record (including network and session monitor messages).
The startup message also names the actual configuration file. This is
especially useful when an old standalone configuration still exists.
Opaque child/device and lease IDs remain available in debug logs.

To see all clients: `journalctl -u 'screentime-client*' -f`.
To follow only one Linux login, add `-g 'user=ada pid='` (adjust for the
actual account name; this is a regex). The logged PID is the client
process, not the child's session leader. Lock requests log their reason;
a successful logind request is not proof of a physical screen lock.


## Denial latch and eligibility check

Real enforcement limits the first unanswered grant attempt to three seconds
(dry-run retains its diagnostic 30-second wait). The admission interval is
not restarted by a session change before a grant. After a denial the client
latches it across observed locks, unlocks, logouts and user switches. A
re-entering active session without a fresh positive eligibility answer is
locked again immediately; repeated requests while it remains active are
rate-limited to two seconds. An unknown LockedHint on an otherwise active
graphical session is not evidence that it is locked.

While denied, the client asks access/check, including while locked.
Idle negative replies back off to 30–35 seconds; active/rechecking requests
use the 5-second baseline. The server answers access/status on the
existing device down topic. This is read-only and creates no reservation.
A valid existing reservation for the same device may also be a positive
recovery hint, even if all remaining credit is currently reserved.
A correlated, fresh positive reply allows one short attempt at HELLO; only
an actual lease enables continued use. Credit pushes wake the eligibility
check, not the desktop. Old/stale replies and failed network checks do not
clear the latch. A normal valid grant clears it. No session is automatically
unlocked. Upgrade the authority first: an old server cannot answer the new
eligibility check. This particular protocol addition did not itself require
a schema migration.

The client requests a transient normal-urgency, reason-specific notification on denial,
without delaying the lock, at most once per 30 seconds. In real mode it
also warns in the final ten seconds of a confirmed local deadline, even
if it has not received a renewal answer. Notification
visibility on a GNOME lock screen depends on GNOME settings; this is not a
custom lock screen. Logind's LockSession request is not confirmation of a
physical lock, and the denial latch is process-local. A privileged
pre-login/unlock gate (including PAM/GDM paths), a verified enforcement
fallback and real-world acceptance testing remain necessary before claiming
tamper-proof enforcement. Keep independent administrator access when
testing; the existing TerminateSession fallback can lose unsaved work.

## Current modes and retirement

The setup activation mode and CLI --enforce are described in [graphical setup](graphical-setup.md). Unlimited usage uses bounded free leases; the client suppresses paid-time countdown notices. Child retirement removes authority bindings and permanently refuses new grants. Existing offline grants may survive until their deadline. See [ledger schema 12](ledger.md) and [wire](wire.md) for the current model.

## Passive locale discovery

The client loads a private per-login language cache on service startup.
The logind monitor identifies a graphical desktop independently of chargeable
sessions. One successful lookup per daemon lifetime replaces periodic polling.
A maximum of three startup attempts per new graphical login handles startup
races; lock/unlock does not reset them. A short-lived system service performs
the UID/GID transition and queries the existing user-manager socket locally,
without PAM, machine transport, or user-manager activation. Language lookup
success and failures are logged. Metering, lease handling and lock deadlines
remain independent of language discovery. See [desktop localization](desktop-i18n.md)
for real-host regression checks.

## Scheduled downtime

The server limits both paid and free leases. When a reply identifies downtime
as the expiry reason, the client can warn at five minutes and one minute
remaining. A short session, late connection or missed notification can skip
a warning. At the deadline the enforcing client requests a lock. Ending the
schedule restores eligibility subject to pause, credit and device access.
