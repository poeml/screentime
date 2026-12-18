# Unlimited usage

Unlimited is an explicit per-child authority mode, not a balance or sentinel.
Existing paid time is preserved. Pausing remains an independent higher
priority restriction. Grants and deductions still edit the saved balance.
New free leases carry an immutable accounting flag and never debit or
reserve paid seconds, including timeout, renewal and late final reports.

Mode changes use the durable withdrawal barrier when a lease is outstanding.
An online client can return its old permission and obtain a new one in the
existing bounded handoff; otherwise the old permission must expire. Free
grants renew in blocks no longer than five minutes (plus the remaining
renewal overlap), so unlimited usage is not an unlimited offline entitlement.
An unreachable authority still causes fail-closed behaviour at expiry.
No automatic unlock is attempted.

Scheduled downtime applies to free grants too. The authority caps the grant at the next cutoff. Daily refill can still increase the saved balance.
