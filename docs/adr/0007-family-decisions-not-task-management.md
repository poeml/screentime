# 0007 — Family decisions, not a task management system

> Historical decision record; not current operating instructions. Current note: unlimited usage preserves the account; requests and checklist features remain deferred.
> [Current design](../../DESIGN.md) · [Documentation index](../README.md)

- Status: accepted (product direction); optional features deferred
- Date: 2026-12-08

## Context

Children often exhaust separate limits on different devices. Everyday
responsibilities also vary by child, weekday, school, weekends and holidays.
A family may want to remember those responsibilities before granting access,
without making every chore a transaction. Most negotiations happen in
person or by phone; the software should not make those conversations harder.

## Decision

One child has one balance across supported devices. Time does not refill or
expire daily by default. Parents may give credit directly without a request,
choose not to give credit, or pause use independently of the balance.
No automatic reward for a completed task; no entitlement, task prices,
streaks, scores or behavioural tracking.

A future request is simply a desired duration and optional free text.
A reason may be a completed responsibility, an ongoing game, time with
friends, or anything else. Optional parent-defined text suggestions are
not proof or prerequisites. Approval, partial approval or refusal is a
parent's decision. Approval and booking must be idempotent and auditably
connected. A request itself never changes the balance.

An optional reminder checklist may later display parent-defined items by
child, weekday and time of day, with a weekend/holiday override. Daily
check marks may reset, but credit does not. This is not a task manager:
no automatic credit, overdue-task history or mandatory completion workflow.
A separate optional daily release may be considered after real-world use,
with explicit timezone and offline-lease semantics. Neither feature is a
prerequisite for the first web release.

A desktop warning may offer a request link. A locked device must not gain
unrestricted browsing merely to request time; a narrowly scoped request
surface requires a separate enforcement design. The child should be able
to see their own balance and history, but not other children's information
or parent-only credentials.

## Scope

Build reliable Linux enforcement and a standalone parent web interface first.
Defer requests and reminder lists until the core and parental UI are usable.
Do not promise a mobile enforcement capability before its platform test.
