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

Unlimited was introduced by ledger migration 7; current schema is 8.
Upgrade the authority, web portal and clients before
using this feature. Old clients can understand the finite lease but may show
ordinary countdown messages and do not understand the new return actions;
an outstanding old lease then has to expire. Older authorities cannot read
the new ledger schema. Back up the ledger before upgrading.
