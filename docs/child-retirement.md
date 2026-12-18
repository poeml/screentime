# Removing a child account

In family settings, confirm removal of the child. The portal first disables
all its enrollment capabilities, then requests permanent authority retirement,
and revokes the child's managed certificates. Failed revocations leave a
retryable removal entry in family settings. Other children on the same
physical device are unaffected. The authority refuses any new grant and
removes all device bindings, including manually configured bindings.
Outstanding offline grants retain their existing deadline, not a new grant.

This is retirement, not personal data erasure: the ledger and portal
tombstones remain for integrity and prevention of accidental reenrollment.
Linux accounts and local client files are not changed; remove obsolete
local pairings using Zeitfarm Setup. Back up the ledger and portal database
before upgrading to ledger schema 12 and portal migration 0010.
