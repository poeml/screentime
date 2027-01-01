# MQTT protocol v1 and trusted web RPC

Contract: wire.py, server.py, client.py, client_runtime.py,
protocol.py, accounts.py and web_rpc.py in src/screentime. Version is still
1; optional fields and additional types were introduced incrementally.
Upgrade the authority first, then web and clients. Old clients do not
understand every new control or denial message.

## Topics and trust

```
screentime/v1/<child>/<device>/up     device -> authority
screentime/v1/<child>/<device>/down   authority -> device
screentime/v1/<child>/state           retained legacy/admin state
screentime/v1/<child>/cmd             privileged legacy commands
screentime/v1/<child>/ack             privileged legacy results
screentime/web/v1/request/<hex32>      Django service -> authority
screentime/web/v1/reply/<hex32>        authority -> Django service
```

Mutual TLS and broker ACLs bind a certificate principal to its exact
device/child pair. Devices cannot read siblings or write commands, retained
state or web RPC. The parent browser communicates only via HTTPS with Django.
The transport uses MQTT 5 with QoS 1 for device traffic. Duplicate delivery is possible.
No MQTT secret is sent to the browser.

## Envelope and timing

Every device/legacy message has v=1, type and nonempty string id.
The topic identifies child/device. Correlation IDs bind replies to requests;
idempotent mutations persist operation fingerprints/results. Not every
read-only message or heartbeat is a stored mutation. Validation includes
type/allowed direction and type-specific checks in handlers.

```json
{"v":1,"type":"hello","id":"pc/hello/run-1","session":"4","lease":null,"durable_usage":true}
```

Durations cross the wire; the client computes its own CLOCK_BOOTTIME deadline
from the received remaining_s. Continued/time-up replies must not extend
an existing deadline. Do not equate this with a fully replay-/boot-epoch-safe
fencing protocol. Wall timestamps such as updated_at are display/history only.

## Device messages

All fields below are in addition to the envelope. Optional fields are
marked with ?; the code handles legacy variants.

| Up type | Fields | Meaning |
| --- | --- | --- |
| hello | session?, lease?, durable_usage? | request new grant |
| beat | session?, lease, durable_usage? | renew/check existing grant |
| bye | session?, lease, used_s | legacy clean close |
| usage/final | lease, used_s | irrevocably finalized durable consumption, retry until ACK |
| lease/returned | operation, lease, used_s | return in response to a withdrawal barrier |
| access/check | none | read-only eligibility check; never a grant |
| hello/abandon | hello | retire a never-applied HELLO by its original operation ID |

| Down type | Fields | Meaning |
| --- | --- | --- |
| lease | action, lease, granted_s, remaining_s, chunk_s, available_s, metered?, unlimited?, reason? | lease reply or refusal |
| usage/ack | lease, used_s | committed final report, including retry |
| lease/return | operation, lease, session?, action | withdraw old grant for parent adjustment |
| control/done | operation, blocked, left_s | adjustment completed |
| credit/changed | credited_s, left_s, blocked, resumed, unlimited, mode_changed? | advisory change; wake/recheck only |
| access/status | possible, reason | correlated read-only eligibility reply |
| hello/abandon/ack | hello | authority committed retirement and any final usage correction |

The server chooses grant length and amount. granted_s is cumulative
reservation for the lease, not an extra increment on each reply;
remaining_s is the relative remaining window. chunk_s is the lease's policy
block. In lease replies available_s is credit beyond this device's own
deadline, including coverage by longer parallel grants. Retained state
still reports unreserved credit. Lease actions: granted, renewed,
continued, lock. A lock with an existing valid remainder and reason time_up
can mean no further renewal; it does not mint time or necessarily end the
remaining grant early. An unconditional lock has null lease and zero duration.
Unsolicited lock is used by legacy revoke. Denial reasons: no_credit, time_up,
paused, pending, not_authorised, no_grant, downtime.

A grant capped by the next daily downtime can carry reason=downtime before
the actual cutoff. The client uses this for warnings. At the cutoff, a lock
with this reason distinguishes downtime from an empty balance. An access
check during downtime also reports this reason.

Device messages are limited to 16 KiB UTF-8 and 16 levels of nesting.
Child and device topic components use 1–128 ASCII letters, digits or ._-.
The broker template applies a separate global 1 MiB payload ceiling to
accommodate web history replies. Existing installations must update the
broker configuration separately.

durable_usage=true requests a metered lease only on trusted bindings; metered=true
confirms support. usage/final is persisted before send and retried until
usage/ack. An old lease cannot become metered retroactively. A free lease
is signalled with unlimited=true; the accounting flag is immutable for that
lease. Free grants remain finite (see ledger). Positive access/status and
credit/changed never unlock or grant permission.

Return actions are pause, reset, signed negative minutes, unlimited, limited.
The barrier refuses new grants until previous permissions settle or expire.
A metered grant is settled with usage/final rather than trusting a legacy
return as a final report. Control messages and credit hints are non-retained.
On reconnect a positive eligibility answer allows a short fresh HELLO
attempt; an actual grant is still required. A recoverable, unexpired lease on
this device is a positive hint even if all of the balance is reserved.

The root-owned meter records HELLO before publication. Acceptance replaces
the pending admission with its usage checkpoint in one durable transaction.
If the attempt expires or the session ends before acceptance, HELLO/abandon
(represented as `hello/abandon`, envelope id `<original-id>/abandon`) is retried
until the corresponding ACK; it never creates another grant. The authority
matches the original grant operation to the authenticated child/device and
negotiated meter, retires the original request against replay, and finalizes
only a newly created, never-applied lease with zero authorised usage. A
request that merely recovered an older lease cannot refund that lease.
Expiry corrections and reset protections remain those of usage/final.
Upgrade the authority before clients: older authorities do not understand
the reconciliation messages. The current authority migrates to schema 14.

## Legacy privileged commands and state

| Type | Fields |
| --- | --- |
| policy/set | chunk_s (integer multiple of 300, at least 300) |
| revoke | reason? (sticky block; conservative settlement) |
| unblock | none |
| ack | ok, error? |

Legacy revoke is not the normal balance-preserving web pause.
Retained state includes child, credited_s, reserved_s, available_s, chunk_s,
blocked, unlimited, pending_action, lease (first open lease's device,
remaining_s, reserved_s or null), updated_at. It is not a full inventory
of simultaneous devices or proof of online presence. Use a fresh web
snapshot for the parent UI.

## Trusted web RPC

Enabled by web_commands=true in server.toml; dedicated service certificate.
Each non-retained request uses a random 32-character lower-case hexadecimal
correlation topic. The service subscribes and waits for SUBACK before sending,
with message expiry and a bounded request timeout (default 5 s).

```json
{"v":1,"method":"adjust","child":"zf-example","operation":"web/1/1/request-uuid","action":"+15","expected":null}
```

| Method | Fields beyond v, method, child |
| --- | --- |
| snapshot | none, returns up to 10 history entries |
| history_snapshot | offset (integer 0–1000000), returns up to 20 entries |
| daily_refill | operation, minutes (integer 0–1440, zero disables) |
| downtime_config | operation, enabled (boolean), start, end |
| downtime | operation, start, end (compatible form, both null to disable) |
| ensure | name |
| register_device | device, name, principal |
| revoke_device | device, principal |
| retire_child | none |
| adjust | operation (web/ prefix, max 200 chars), action, expected? |

The schedule boundaries are distinct integer minutes since local midnight
(0–1439). With enabled=false, explicit times save a disabled schedule and
two nulls preserve previous times. An enabled schedule requires both times.
For example, 22:00–08:00 is encoded as follows.

```json
{"v":1,"method":"downtime_config","child":"zf-example","operation":"web/1/1/schedule-uuid","enabled":true,"start":1320,"end":480}
```

The three daily policy methods require the same web/ operation ID format as adjust.
Use a fresh operation ID for each distinct change.

adjust accepts signed minutes in multiples of five up to 1440 absolute,
reset (confirmed expected seconds), pause, resume, unlimited and limited.
Results are JSON objects wrapped in {v:1, ok:true, data:...}; errors use
{v:1, ok:false, error:...}. Errors include adjustment_pending,
open_reservations, balance_changed, not_found, refused, unavailable.
A timeout is not proof that the action failed; retry the same operation ID.

snapshot includes left_seconds, available_seconds, lease_remaining_ms
(paid only), left_minutes, hours, minutes, seconds, blocked, unlimited,
live_controls, pending_action, has_open_leases, has_provisional_usage,
devices (id/name/reserved), entries (seconds/reason/recorded_at; recent
history), history_has_more, daily_refill_minutes, downtime_enabled,
downtime_start and downtime_end (HH:MM strings), and downtime_active.
History merges ledger and permission events, newest first. Offset pagination
can shift when new bookings arrive. The web browser estimates remaining credit from these relative
durations, counting down once up to the longest remaining grant, and stops treating stale data as live.

## HTTPS enrollment

See [device-pair.md](device-pair.md). Classic POST /api/v1/pair/ carries
code and csr. QR POST /api/v1/device-pair/start/ carries token_hash, csr_hash,
hostname and login; returns id, code, expires_in, interval. Poll POST
/api/v1/device-pair/poll/ carries the device token as code and the exact csr.
The public UUID/six-digit code are not certificate bearer secrets. A successful
redeem/poll returns v, child, device, principal, host, port, certificate, ca;
the private key stays local. Paths are relative to the portal mount.
Django authenticates and scopes parent approval separately.

## Failure behaviour

Malformed messages are rejected by envelope/handler checks. No reply
does not extend a deadline. An enforcing client without a grant has a
short initial admission grace (3 s); denial persists across observed
session transitions, with read-only checks and bounded re-locking.
Idle negative eligibility checks back off to 30–35 s, while fresh hints
wake checks. Test mode does not lock. Existing offline grants end locally
at their deadline. See [client runtime](client-runtime.md) and [ledger](ledger.md)
for recovery, timing and known enforcement/fencing limitations.

## Browser and portal

The browser uses HTTPS with Django session cookies and CSRF-protected parent
forms. Paths below are relative to the portal mount, for example /app/.
GET children/<pk>/state/ returns a family-scoped account fragment. POST
children/<pk>/adjust/ submits the operation UUID and action. The portal
maps the family-scoped primary key to the ledger child and constructs the
RPC operation ID. The browser never supplies a broker principal.

The enhanced form sends X-Zeitfarm-Fragment: 1 and accepts JSON. Inspect
the ok flag as well as HTTP status. A protected action may return HTTP 423
with an unlock_url. Complete verification and submit deliberately. HTTP 403
can indicate rejection by CSRF middleware. When transport fails after a
write, the result can be unknown. Preserve the operation ID on explicit retry.

Enabling or changing an active schedule while any lease is open returns refused. Disabling it remains possible.

### Scheduled parent pauses (0.8.2)

The parent RPC accepts pause30, pause60 and pause300, cancel for a pending
countdown, and pause for immediate enforcement. The authority stores one
deadline per child. A non-retained pause/notice refers to a specific lease
and carries delay in seconds or null for cancellation. Lease responses repeat
the schedule as pause_delay and pause_id. A duplicate cannot move the local
deadline later. No notice grants time. At expiry the normal pause withdrawal
protocol settles active leases. Older clients enforce that withdrawal when
connected. A disconnected device may miss a notice or cancellation.
