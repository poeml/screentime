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
available = sum(ledger.seconds for child) - sum(leases.reserved_seconds where open)
```

A stored balance would be a second source of truth for the same number. Two
copies of a number eventually disagree, and the disagreement surfaces at the
worst moment — after a crash, during a migration, in a support question nobody
can answer. `Balance` is computed on every read and carries `credited`,
`reserved` and `available` separately, because §4 requires parents to see the
difference.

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

## What this does not do yet

- No `commands` retention policy. Rows accumulate; a few hundred bytes per
  operation, so this is a problem in years, not weeks. It needs a rule before
  release: keep long enough to cover any plausible retry, then prune.
- No session binding enforcement. `session` is recorded, not checked; §5's
  "one active device binding per child" is a policy of the caller.
- No `rule_version` behaviour. The column exists, nothing reads it.
- The module ships inside `screentime-probe` for now because the probe package
  is the only one that exists. It is inert there: nothing imports it except the
  tests. §9 splits the source into `screentime-common`, `-server` and
  `-client`; the file will move then.
