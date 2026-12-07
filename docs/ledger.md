# The time account

`src/screentime/store.py` implements DESIGN §4 and §5: an append-only ledger,
leases that reserve seconds before they are spent, and idempotent operations.
It contains no MQTT, no logind and no clock of its own — time, identity and the
session all arrive as arguments. That is what makes it testable, and it is why
it can be finished while Gate 0.1 is still open: whoever ends up enforcing the
lock, the arithmetic underneath does not change.

This document explains the model and the reasoning, not the API; the docstrings
have that, and `tests/test_store.py` has the behaviour in executable form.

## Balance is derived, never stored

```
credited  = sum of the ledger's positive rows          (everything ever given)
spent     = minus the sum of its negative rows         (everything ever booked)
balance   = credited - spent
available = balance - sum(leases.reserved_seconds where open)
```

A stored balance would be a second source of truth for the same number. Two
copies of a number eventually disagree, and the disagreement surfaces at the
worst moment — after a crash, during a migration, in a support question nobody
can answer. `Balance` is computed on every read and carries `credited`, `spent`,
`reserved` and `available` separately, because §4 requires parents to see the
difference.

`credited` and `spent` are **totals, not net figures.** A single net number
answers none of the questions a parent asks: it cannot say how much was given
(it shrinks with every block) and it cannot say how much was used (it is zero
whenever nothing is reserved). Both were read as if they were net, and the
result was ``show`` printing a "given" that fell by a quarter of an hour every
quarter of an hour, and a "used" that stayed at zero through a whole evening of
gaming. Totals cannot drift like that.

`available` is the reservable figure, and it moves in steps: a running block is
reserved whole, so free credit drops by a block at its start and then not at all
until the next renewal. The figure that ticks is `Store.left()`:

```
left = available + sum(remaining of every open lease)
```

Both are right, for different questions. `available` answers "may another block
start?"; `left` answers "how much time does the child have?" — and only `left`
is worth showing a parent, because a number that is constant for fifteen minutes
reads as broken.

`opened_boottime` (schema 4) is what makes the second half of that sum possible;
before it, a running block had a deadline but no start, so nothing could say how
much of it was gone. The migration backfills it as `deadline - reserved`, the
invariant every writer has kept. `Store.lease_problems()` states that invariant
as a check, because a row that breaks it consumed time it never booked, and the
resulting ledger looks entirely plausible.

## Integer seconds

`seconds` is `INTEGER NOT NULL CHECK (seconds <> 0)`. Floats are refused at the
API boundary. Rounding drift in a budget turns into an argument about a
minute, and there is no reason to accept that.

## The ledger is history

Triggers refuse `UPDATE` and `DELETE` on `ledger`. A correction is a new row
with its own reason, not an edit. This costs a little convenience in a repair
script and buys the property that any past state can be recomputed.

Spending never appears as a negative credit: `credit()` is for granting time
and for corrections; consumption is booked by settling a lease. The distinction
matters because "the parent gave 30 minutes" and "30 minutes were used" are
different events with different reasons in any later review.

## Leases

A lease reserves seconds up front and settles once.

| State | Meaning |
|---|---|
| `open` | seconds reserved, session may use them, counted as unavailable |
| `settled` | consumption booked, `settled_seconds` holds the final figure |

There is no third state, and no intermediate state a crash could leave behind:
the settlement and the balance it changes are one transaction, so either both
happened or neither did.

`settle_lease()` clamps the reported consumption to `[0, reserved]`. A client
that reports more than it reserved does not get to spend more, and a negative
figure is nonsense — both are refused by clamping rather than by trusting the
client's arithmetic.

`charge_unclear()` settles a lease by charging **all** of it. §5 is explicit:
no silent refund on a timeout. Disconnecting must never be cheaper than
staying connected, so the conservative reading is the only safe one.

## Idempotency

Every mutation takes a caller-chosen `operation_id`. The `commands` table keeps
the arguments' fingerprint and the result, all written in the same transaction
as the effect. Consequences:

- Repeating an operation returns the first result and changes nothing.
- Reusing an id with different arguments raises `ReusedOperationId` instead of
  silently overwriting — a retry and a bug look identical otherwise.
- A **refused** operation leaves no `commands` row, so its id is free. Without
  this, a lease refused for lack of funds would stay refused after the parent
  added credit, because the retry would replay the stored refusal.

## Concurrency

`BEGIN IMMEDIATE` takes the write lock at the start of the transaction, so two
writers cannot both read a balance and then both reserve against it. With
`busy_timeout` set, contention waits instead of failing. The test
`test_two_concurrent_grants_cannot_overdraw` starts four writers against a
100-second balance with 60-second requests and asserts that exactly one
succeeds.

## Prices and deadlines

`deadline_boottime` is stored as a float (`CLOCK_BOOTTIME` seconds), because it
is compared against a clock, not against a budget. The *amount* is integer
seconds; the *instant* is not.

`expired()` only reports; it never settles anything. Deciding what an expired
lease means — charge it, revoke it, write it off — belongs to the caller, and
that decision deserves to be visible in one place rather than implied by a
background sweep.

## The handshake (protocol.py)

`LeaseKeeper` is the state machine above the store: grant, renew, lapse,
settle, revoke. TTL is 60 seconds, as decided; it is a parameter, not a
constant in the logic, so replacing the guess with a measurement is a
one-line change once the probe has numbers.

**Renewing reserves.** A renewal adds 60 seconds to `reserved_seconds` *and*
moves the deadline by the same amount. Extending the deadline alone would let
a client hold one minute and consume two, and "what is allowed" would depend
on when you looked. The invariant is therefore: `reserved_seconds` equals the
width of `[opened_at, deadline_boottime]`, which is checked by
`test_the_reservation_always_covers_the_whole_window` and bounds settlement to
something a client cannot inflate.

**Deadlines use `CLOCK_BOOTTIME`.** `MONOTONIC` stops while the machine sleeps,
so a laptop suspended for an hour would come back with its deadline untouched —
an hour of screen time for free. `REALTIME` can be moved, by the user or by
NTP. `test_a_monotonic_deadline_would_have_given_the_suspend_away_for_free`
keeps the counter-example visible.

**One live lease per device.** Enforced by the store, not by convention: a
second open lease on the same device is a `LeaseConflict`. Without it, a client
that crashed could simply ask for a fresh lease and spend its old reservation
alongside the new one.

**A restart costs what it owes.** A client that comes back immediately gets
`lock`, not a new lease: its old reservation may well have been spent, and
refunding it silently is the same as granting free time. It can resume once
the old lease lapses and is swept.

**A server restart is not a session end.** `recover()` settles only what is
already past its deadline; leases still inside their window stay open and
their clients keep renewing.

**Granted time outlives the connection (ADR 0003).** A valid lease is used with
no network at all; only new chunks need the broker. The chunk is 15 minutes, so
a lost connection costs at most the remainder of one, and a child cannot obtain
a second one offline. Online revocation stays immediate, which is why the two
mechanisms can coexist: the network is not required to *enforce*, only to
*authorise*.

**The block length is the parent's (ADR 0004, ADR 0005).** A grant is a whole
number of five-minute blocks, carried on the lease itself; renewal continues
at the length the lease was granted with. The length is not a heartbeat
argument: the client asks for time, and the server reads the parent's policy
for that child (schema 3, `policy.chunk_seconds`, default 15 minutes). The default is 15 minutes, and it is a
default and not a ceiling: a parent who grants two hours for a train ride is
granting two hours the child really has, offline included.

**The last chunk is short.** `_chunk()` grants `min(ttl, available)`, so a
budget of 12 minutes buys a 12-minute lease instead of a refusal.

**Revocation is immediate.** Blocking a child settles every open lease at
once, charging in full. Refusing only new leases would leave up to a minute of
running session after the button was pressed.

## What this does not do yet

- No `commands` retention policy. Rows accumulate; a few hundred bytes per
  operation, so this is a problem in years, not weeks. It needs a rule before
  release: keep long enough to cover any plausible retry, then prune.
- No session binding enforcement. `session` is recorded, not checked; §5's
  "one active device binding per child" is a policy of the caller.
- No `rule_version` behaviour. The column exists, nothing reads it.
- No transport. `protocol.py` is a state machine with function calls; MQTT
  (§5) is a later layer that must not change its semantics.
- The module ships inside `screentime-probe` for now because the probe package
  is the only one that exists. It is inert there: nothing imports it except the
  tests. §9 splits the source into `screentime-common`, `-server` and
  `-client`; the file will move then.
