# 0004 — The parent sets the lease length, in blocks of five minutes

> Historical decision record; not current operating instructions. Current note: the authority policy, not the heartbeat or current parent UI, chooses block length. Paid and free grants differ; free blocks cap at 300 seconds. See ledger.md.
> [Current design](../../DESIGN.md) · [Documentation index](../README.md)

- Status: accepted
- Date: 2026-12-07
- Amends: ADR 0003 (which fixed the chunk at 15 minutes)

## Context

ADR 0003 introduced a 15-minute chunk so that a child on a train could keep
using time that had already been granted. That solved the train ride for a
quarter of an hour and not for an hour. The remaining gap was not a bug in the
lease logic but a missing decision: **who decides how much time one grant
contains?**

The answer from the parent is: *I do.* Two hours of granted time must be two
hours the child actually has, including the parts of the journey where the
network is gone. And a revocation that cannot be delivered is accepted as the
price of that.

## Decision

**A grant length is chosen by the parent**, in whole blocks of **five minutes**
(`GRANULARITY_SECONDS = 300`). Five minutes is the smallest unit the policy
can express; anything not a multiple of it is refused rather than rounded,
because a silently rounded budget is a budget that gets argued about.

**The default is 15 minutes** (`TTL_SECONDS`), used when nothing else is
chosen. It is a default, not a ceiling.

**A lease carries the length it was granted with** (`chunk_seconds` in the
lease row). Renewal continues at *that* length, not at the current default, so
a two-hour journey keeps renewing two hours and a five-minute block does not
silently become fifteen when the policy changes.

**The last grant of a budget is cut to what is left.** A parent asking for two
hours when 47 minutes remain gets 47 minutes. `chunk_seconds` records the
request, `reserved_seconds` what was actually bound, so the client can tell a
short tail from a short policy.

**The offline worst case is a block plus what was still running.** Whatever the
parent grants can be used without any network. Revocation is immediate while
the device is reachable; when it is not, the block runs out on its own and is
charged in full. A parent who wants tighter revocation grants shorter blocks —
five minutes if they want five.

One refinement, and an honest statement of it: the client renews while a third
of the block is still left, and a renewal adds a full block. So immediately
after a renewal the offline ceiling is not one block but *block + remaining*,
at most four-thirds of a block. Fifteen minutes therefore means up to twenty.
Renewing later, at zero, would remove that margin but give a jumpy experience
(the session pauses at each boundary while the round-trip completes). The
choice here is continuity over a tight bound; a parent who needs the tighter
bound grants shorter blocks, which is the knob this ADR already exposes.

## Consequences

- Revocation latency offline is now a **policy choice**, not an architectural
  constant. That is where it belongs: it depends on how the family uses the
  machines, and it can differ per child.
- The trade is explicit and stated in one place: a long grant buys offline
  usability and costs revocability.
- A long block is not a second budget. It is the same account, authorised
  earlier and charged in full on the spot — ADR 0002's single ledger stands.
- Disappearing is still never cheaper than staying: a lapsed lease is charged
  in full, whatever its length.
- The client must not treat a short lease as "less time left than you think".
  `remaining_seconds` is the truth; `chunk_seconds` explains why it is short.
- A future per-child policy (different block sizes for different children)
  needs no schema change beyond a policy lookup, because the length already
  lives on the lease.

## Alternatives rejected

**A single global block, tuned once** (ADR 0003's 15 minutes). Simplest, but
it answers a family policy question with a source constant.

**A per-request length with no minimum.** Allows "three more minutes", which
sounds kind and produces a client that cannot distinguish a grant from a
rounding artefact.

**Rounding a requested length to the nearest block.** The parent said 20
minutes; quietly granting 15 or 25 makes the number in the interface a
suggestion.
