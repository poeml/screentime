# The time account and persisted data

Current implementation: Store schema **14**.
Source of truth: [store.py](../src/screentime/store.py), accounts.py,
protocol.py, usage_journal.py and their regression tests. The Django
database does not contain a second credit balance.

## Schema and migrations

SQLite foreign keys, BEGIN IMMEDIATE for mutations, busy timeout and
transactional migrations controlled by PRAGMA user_version. See MIGRATIONS
in store.py for exact SQL and constraints.

| Migration | Changes |
| --- | --- |
| 1 | children, devices, device_children, ledger, leases, commands; append-only ledger triggers |
| 2 | leases.chunk_seconds (original policy block, default 900) |
| 3 | policy(child_id, chunk_seconds) |
| 4 | leases.opened_boottime, backfilled from deadline minus reservation |
| 5 | live_adjustments, unique pending action per child |
| 6 | metered_leases, durable final usage and refund eligibility |
| 7 | children.unlimited, leases.free_usage |
| 8 | children.retired, permanent authority refusal |
| 9 | daily_refill (child_id, target_seconds, timezone, last_day) |
| 10 | downtime (child_id, start_minute, end_minute, timezone) |
| 11 | downtime.enabled, existing schedules remain enabled |
| 12 | leases.settled_at, usage_carry, spent_requests, ledger_lease index |
| 13 | device_status, last contact day and client version |
| 14 | usage_windows, trusted_meters |

| Table | Persisted fields and purpose |
| --- | --- |
| children | child_id PK, display_name, blocked, rule_version (not used for fencing), unlimited, retired |
| devices | device_id PK, display_name |
| device_children | composite PK (device_id, child_id), authorization |
| ledger | entry_id PK, child_id, signed nonzero integer seconds, reason, recorded_at, optional lease_id; update/delete prohibited by triggers |
| leases | lease_id PK, child_id, device_id, session, reserved_seconds, deadline_boottime, state (open/settled), opened_at, settled_seconds, chunk_seconds, opened_boottime, free_usage, settled_at |
| commands | operation_id PK, serialized argument fingerprint and result |
| policy | child_id PK, chunk_seconds |
| live_adjustments | operation_id PK, child_id, action, requested_at, completed_at, applied_seconds |
| metered_leases | lease_id PK/FK, refund_allowed, final_used |

Budget amounts are integers; time coordinates are floating-point seconds.
There is one open grant per device within a child's account, checked by the
store/keeper; distinct devices may hold simultaneous grants against the
same balance. Session labels are not a cryptographic fencing token.

## Balance and displayed remainder

```
credited  = max(carry, 0) + sum(positive ledger seconds without lease_id)
spent     = max(-carry, 0) + sum(-seconds where seconds < 0 OR lease_id IS NOT NULL)
balance   = credited - spent
reserved  = length(union(open paid windows) minus union(booked windows))
available = balance - reserved
left      = balance - length(union(elapsed paid windows) minus union(booked windows))
```

A positive correction linked to a lease reduces spent, not parent credit.
Negative parent adjustments also contribute to spent. Free leases reserve
permission but do not reserve paid credit. Store.left truncates to integer
seconds; the parent snapshot clamps negative displayed time to zero.
The browser extrapolates only from server-provided paid lease durations.

## Concurrent use and the schema 14 upgrade

Back up the ledger before starting the new authority. Older binaries refuse
schema 14. Upgrade while there are no open grants if possible. Historical
charges and outstanding pre-upgrade grants retain their old additive rules.
Update the portal and its static assets with the authority.

Each new paid lease has a usage_windows row. Intervals are grouped by child
and authority boot ID. A device contributes the half-open interval starting
at the integer boot second of grant, with length equal to reserved seconds
(or consumed seconds on settlement). The wire protocol reports a total,
so gaps within a single grant, including suspend, cannot be placed exactly.
Per-device daily totals remain visible. Their sum can exceed the child's
total. History estimates local midnight from the original opening time.

Each settlement debits only the part outside already settled intervals.
An open peer can still return its entire grant. A late final refunds only
the removed tail outside all other settled intervals. The signed shared
column reconciles device duration with net ledger debit for each lease.
A correction can be linked to a different lease than the original debit.
Even a fully covered timeout with zero debit retains its provisional flag.
When a peer is compacted, only its covered intersection with still mutable
grants survives in those grants, without the expired device or lease ID.

Managed enrollment trusts the installed privileged meter. Existing bindings
retain their compatibility on upgrade. For a new manual binding use
`screentime-admin allow DEVICE CHILD --trusted-meter` only if the local
meter and key are protected. Without it, new manual bindings use legacy
settlement. The flag is a trust decision, not remote attestation.

## Usage retention

The first server sweep and subsequent hourly sweeps compact settled leases
30 days after settlement or final reconciliation, using the server wall clock.
Check clock synchronisation before upgrading. Schema 12 backfills settlement
from the latest linked booking or, without a booking, opening time.
The first sweep can permanently remove old history. Back up before upgrading.
Older binaries refuse schema 12.

A single transaction folds expired charges, refunds and daily refills into
one signed carry per child, removing the details, meters, settled grants and
their command payloads. Manual parent bookings and settings are separate.
After compaction, credited and spent are accounting components, not lifetime
statistics. The current balance and open reservations remain unchanged.
A digest of each grant request ID remains for replay protection.

After removal a provisional charge is final. A late report for an expired
timestamped grant receives USAGE_ACK with expired=true to clear the device
outbox without changing credit. Database deletion does not expire backups,
Apache logs, system journals or offline client queues. Reapply retention
after a restore before enabling access.

## Grants, renewal, expiry

The server chooses the length, default 900 s, per-child policy in multiples
of 300 s at the policy interface; the client cannot name a length.
A final short grant is possible. Renewal begins at one third of the original
block remaining and extends both the reservation and deadline; an offline
remaining window can therefore be up to 4/3 of the block (20 minutes for
the normal 15-minute block). Longer paid policies increase this window.
Free grants cap the block at 300 seconds, plus the same renewal overlap.

CLOCK_BOOTTIME includes suspend and bounds offline authorization.
CLOCK_MONOTONIC measures awake usage in the durable client meter.
A lease deadline and its original start are on the authority's boot clock;
Wall time drives history and calendar rules. A server process restart on the same boot
sweeps lapsed leases and keeps valid ones. The first sweep after a host
reboot settles paid schema 14 grants from the previous boot conservatively.
Free and pre-upgrade grants lack a boot ID. Do not restore live leases as
though the clocks were comparable.
A clean metered client does not reuse an old lease after restarting.

## Settlement and durable usage

Legacy goodbye/return settles an existing grant, bounded by the reservation;
expiry conservatively charges all paid seconds. A new metered lease is
negotiated through durable_usage / metered. The client checkpoints usage
about every five awake seconds and finalizes an irrevocable local report
before transmission. Its root-owned SQLite outbox is in
/var/lib/screentime-client/<sha256(child + NUL + device)>.db, mode 0600,
directory 0700, with a separate exclusive lock. Table reports: lease PK,
used, reserved, mono, boot, final. An active checkpoint is not permission.
Same-boot crash recovery includes elapsed awake time conservatively; an
unclean reboot charges the last confirmed reservation. Acknowledged final
reports are removed locally. Do not delete the outbox on upgrade.

The server checks child/device binding and metered eligibility, records
one final_used value and acknowledges after commit. A late authenticated
final report can correct a provisional charge via an append-only positive
entry; reset cancels refund rights of older leases. Free leases settle
zero paid seconds. No legacy grant acquires refund rights retroactively.

## Parent operations

Positive bookings, debits and resets are idempotent by operation ID; a
different fingerprint with the same ID is refused. Balance edits are
bounded at zero. Pause and credit are independent. In MQTT mode an
active paid debit/reset or mode change, and suspension, use a durable
live_adjustments barrier where applicable: deny new grants, ask for return,
settle or await deadlines, then finish the action. Pause blocks immediately
at the authority, not necessarily instantly on an offline screen.
A paid-balance edit during free usage need not withdraw free reservations.
An in-progress action must not be interpreted as already enforced.
Legacy privileged MQTT revoke is different: it conservatively settles
open grants and sends a lock; use the web barrier for normal management.

Unlimited is a boolean, never a negative balance or infinite lease.
Each lease's free_usage flag fixes its accounting class. Pause takes
priority. Retirement is permanent (blocked and not eligible for unlimited),
removes all device bindings, refuses new grants and new registration,
and leaves usage subject to normal retention. Existing permissions end through return or expiry.
The portal's retiring flag keeps incomplete revocations retryable.

## Daily rules

The authority checks refills on sweeps and during grant processing. It skips
retired children and defers while a live adjustment is pending. For a new
local day it credits max(0, target_seconds − left), including unspent paid
reservations in left. It records the day even if no credit is due. Changing
or disabling the target retains last_day. Missed days never accumulate.

Downtime uses a recurring half-open interval in the configured time zone
(portal default Europe/Berlin). An end earlier than the start crosses midnight.
Skipped clock times move to the first valid minute. Repeated times use the
earliest start and latest end. The authority limits grants and renewals to
the next start, including free leases. Disabling preserves saved times.

## Web identity database (through migration 0011)

Django/PostgreSQL in deployment, SQLite for isolated tests. See
[models.py](../web/portal/models.py) and portal/migrations.

| Model | Purpose |
| --- | --- |
| Family, ParentMembership | family identity and scoped Django user membership |
| ChildAccount | family, name, globally unique ledger_child_id, retiring, retired |
| ParentPreference | per-user language |
| Device | family, name, unique public_id, retired; derived zf-dev- identity |
| DeviceAccess | device/child unique pair, credential UUID (zf-pair- principal), code_hash, expires_at, csr_hash, issued_at, revoked, revocation_confirmed |
| PairRequest | public_id, token_hash, csr_hash, hostname, login, six-digit code, expires_at, last_poll, access, credential, rejected |
| ParentSecurity, ParentPasskey, PasskeyChallenge | session revocation and WebAuthn |
| ParentAppGuard | session-scoped protection and confirmation of unlimited use |
| ParentInvitation | invitation lifecycle and membership permissions |
| BookingActor | captured parent name for portal operations |
| PairRate | hashed rate-limit key, window, count |

Django users and sessions are separate from device credentials. The web
authority's trusted mTLS RPC is not accessible to ordinary clients.
Retired portal objects remain as tombstones; no personal-data erasure API.
See [wire.md](wire.md), [child retirement](child-retirement.md) and
[device pairing](device-pair.md).

## Backup and upgrade

Upgrade the authority before web and clients. Back up the SQLite database
using the SQLite backup API (not a raw copy of a live WAL database), the
PostgreSQL identity database, CA/ACL material and protected configuration.
Keep them access restricted. Test restoration with no outstanding grants
or a documented conservative recovery procedure; never run two authorities.
Server startup migrates automatically; the web package attempts migrations
as screentimeapp. Downgrades after schema 14 / portal 0011 are not automatic.
See [setup](setup.md) and [web deployment](../web/deployment.md).

