# 0002 — One global budget, no work/play modes

> Historical decision record; not current operating instructions. Current note: no work/play classification. Unlimited is now an independent usage permission preserving the single paid balance (not a second currency).
> [Current design](../../DESIGN.md) · [Documentation index](../README.md)

- Status: accepted
- Date: 2026-12-06
- Supersedes: nothing. Closes an option opened in conversation.

## Context

A useful extension looked like this: give time in two currencies, one for
play and one for work, where the work session only allows a list of
applications (Anki, a drawing program). The motivation is real — a parent
would rather see an hour spent on vocabulary than an hour in a game.

Two questions were examined:

1. Can the machine tell play from work by looking at processes? Partly.
   Native games are recognisable (a launcher, a CPU-hungry process, a full
   screen). A browser is not: Teams, YouTube, a browser game and AnkiWeb are
   the same process. Since a browser is where most of a child's screen time
   happens, a classifier covers the easy half and misses the important half.

2. Can a work session be enforced as a whitelist? Yes, up to a point, and the
   point is low. A full-screen launcher in its own account is solid. But any
   allowed application that can start other processes is a way out, and a
   browser is unbounded by nature. Restricting a browser needs DNS or proxy
   filtering, which is a second project with its own failure modes and its own
   maintenance burden whenever a school adopts a new platform.

The decisive observation came from the household itself: the machine is used
almost exclusively for playing. Playing is the normal case. A second currency
would be spent solving a problem that does not arise, and it would add a mode
switch, a second ledger row, a second login path and a policy for every
allowed application — all to distinguish two things that are the same thing
in practice.

## Decision

Screen time is one global budget per child, as in DESIGN §3 and §4. There is no
`mode` field, no second account, no application allowlist, and no process
classification that feeds into accounting.

The child's machine is a play machine. When its budget is spent, it locks. What
happens inside the unlocked session is the child's own business.

Consequences worth stating plainly:

- A browser game and a vocabulary exercise cost the same. That is accepted. The
  parent's lever is the total, plus the judgement to grant more when it is
  earned.
- Granting extra time stays a ledger credit with a reason, which §4 already
  models. "Homework done, +30 minutes" needs no new mechanism. This is cheaper
  and more honest than a mode, because it is a decision by a person rather than
  a classification by a machine.
- The application census sketched during the discussion is dropped from the
  design. It had no consumer once accounting stopped caring about application
  names, and it would have accumulated a behavioural profile in exchange for
  nothing (see the privacy note in 0003, if written).

## What remains open

Gate 0.1 stands unchanged and remains the critical path: whether a session can
be locked reliably and whether that lock holds. Everything above is cheap to
say and worth nothing until that gate passes.

Should a parent later want to know *what* the time was spent on rather than
merely *how much*, that is a reporting feature. It would be a separate,
opt-in measurement with its own retention rules, and it must not influence the
budget.
