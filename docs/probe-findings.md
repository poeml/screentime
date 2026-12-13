# What three early probe runs showed

Historical measurements, not current lock-enforcement acceptance evidence.

Three short runs in December 2026, two on a Debian 13 VM and one on a physical
machine with a different user (`ada`, uid 1001). Together they cover about
30 minutes of data: enough to prove the reporting path, not enough to measure
lock durations. This note records what the data already decides for later
stages, so the observations are not lost.

## Confirmed

**`locked_hint` is the right signal, `idle_hint` is not.** The two disagree in
both directions. In the second run, `idle_hint` fell 4 s before `locked_hint`
(the user typing their password while the screen was still locked). In the
third run, `locked_hint` turned true at 21:18:41 and `idle_hint` only followed
at 21:18:43 — and later `idle_hint` fell at 21:19:59, a full 74 s before the
unlock at 21:21:13. Idle time is neither a superset nor a subset of locked
time; deriving one from the other is wrong in both directions.

**Suspend is measured correctly.** `CLOCK_BOOTTIME` keeps running while
`CLOCK_MONOTONIC` stops, so the difference is the suspend duration. The third
run recorded one suspend: boottime advanced 274.4 s while monotonic advanced
3.1 s, giving 271.3 s suspended, with `boot_id` unchanged across it.

**Session ownership comes from logind's `User` property.** After the fix in
0.1.1, both machines report the numeric uid (1000, 1001) and the greeter's
113/114. No session is recorded with a missing uid.

## Consequences for the session filter

A plain "any session is active and unlocked" rule would over-count. The
following were all observed in real data and must be excluded:

- SSH sessions: `remote: true`, empty `seat`, service `sshd`. The root login
  over SSH was present in every run.
- The greeter: `is_greeter: true` (`Debian-gdm`, services
  `gdm-launch-environment` and `gdm-password`). It appears immediately on
  logout, so it is present exactly when the user is not.
- Sessions in `state: closing` that never disappear. One session stayed in
  that state for twelve minutes after logout, reporting `active: false` but
  `locked_hint: false`.

## Consequences for the lease

**A lock that begins during a suspend has no observable start.** The screen
locks on the way into suspend, so on resume `locked_hint` is already true; the
log shows the state, not the transition. Such an episode has a known end and an
unknown start, and must not enter the duration statistics. The summariser now
reports these separately (`lock_start_unknown`). For the lease this means
suspend has to be handled as its own case — which is what `clock_gap` is for —
rather than folded into ordinary lock handling.

**A suspend longer than the lease happens in practice.** 271 s against a 60 s
lease. On resume the deadline has long passed. Whether that should trigger a
hard lock, or whether a resume should grant a short grace period, is a design
decision for stage 2, not something the probe can answer.

## Not pursued: work/play modes

See ADR 0002. The machine is used for playing; play is the normal case. A
second currency and an application allowlist would have solved a problem the
household does not have, and the browser makes both half-effective anyway. The
probe therefore stays logind-only.
