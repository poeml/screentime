# 0005 — The client names no length; the parent's policy does

> Historical decision record; not current operating instructions. Current note: the client now also negotiates durable_usage, never a length. Home Assistant is no longer the parent UI.
> [Current design](../../DESIGN.md) · [Documentation index](../README.md)

- Status: accepted
- Date: 2026-12-07
- Amends: ADR 0004 (which let the grant length be passed in)

## Context

ADR 0004 made a grant length a parameter of the heartbeat. That was correct
about *who decides* — the parent — and wrong about *where the number travels*.
`keep_alive(..., minutes=120)` is a call made by the process on the child's
machine. A child who can edit a number in a client can grant themselves two
hours, and the server would bill accordingly, because it was only told the
time was wanted, not how much of it was allowed.

The parent's verdict was short: *the client does not need to wish for a
length. The parents already know how much time they allow.*

## Decision

**The heartbeat carries no length.** `LeaseKeeper.keep_alive()` takes the
request id, the child, the device and the session. Nothing else. There is no
parameter a client could set to a larger number.

**The length is a per-child policy in the store** (`policy.child_id →
chunk_seconds`, schema 3), set with `Store.set_policy()` and read with
`Store.policy()`. Unset means the default of 15 minutes. It must be a whole
number of five-minute blocks; a policy that is not raises rather than rounds.

**The policy applies to new grants only.** A running lease keeps the length it
was granted with, so changing a policy mid-session neither shortens nor
extends time already given.

**The policy is per child**, not per device. One laptop per child is the normal
case, and a per-device knob would be a second axis to explain before it is
needed.

## Consequences

- The authority boundary is the same one as everywhere else: identity, budget
  and now length are server facts. The client is a reporter, not a party to
  the decision.
- There is a place to put the parent's number, and it is not a config file on
  the child's machine.
- Home Assistant needs one more command to set it (`policy/set`, to be added
  with the transport), and the interface must show the current value per child.
- A child asking for "more time" is asking for a *grant*, not a *length*. If
  the policy says 15 minutes, the answer is 15 minutes; the lever to change
  that is the parent's, not the child's.
- Tests drive the policy through the store, so no test can accidentally
  exercise a client-chosen length.

## Alternatives rejected

**Client proposes, server approves.** More flexible for a spontaneous "two
hours for the train", but it makes the client a party to the decision and adds
an approval rule that must itself be trusted. The parent can set 120 minutes
before the journey; that is one field, once.

**A length parameter with a server-side maximum.** Still lets the client pick
anything below the cap, which is the same bug with a fence around it.

**Length in a config file shipped with the client package.** On the child's
machine, editable by the child, and shared by every machine that installs it.
