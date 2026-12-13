# 0008 — Time account and permission are independent

> Historical decision record; not current operating instructions. Current note: the live withdrawal protocol is implemented (schema 5+), and unlimited usage was added in schema 7. The local demo still has different restrictions.
> [Current design](../../DESIGN.md) · [Documentation index](../README.md)

Status: accepted for Zeitfarm web preview, 2026-12-09.

Parents grant and deduct 5, 15 or 30 minutes. Deductions clamp at zero.
Reset is a confirmed compensating booking, not deletion. A permission
suspension retains credit and does not change it; new credit never resumes
usage. Reset does not change the permission flag. Commands are scoped,
transactional and idempotent; a retry cannot reapply an old reset.

The demo adapter rejects deductions and permission changes with any open
lease. A live authority must coordinate lease cancellation, acknowledgments,
offline expiry and settlement of actually used time before releasing credit.
The existing v1 revoke path is not a balance-preserving pause. Do not expose
these demo controls as real device enforcement until that protocol exists.

Absolute remaining time is the primary display: cumulative historical
credits are not a quota denominator. Zeitfarm is the user-facing brand;
ScreenTime remains the code and package name.
