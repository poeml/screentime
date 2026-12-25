# SPDX-License-Identifier: GPL-3.0-or-later
import uuid
from django.conf import settings
from django.db import models

class Family(models.Model):
    name = models.CharField(max_length=100)

    def __str__(self):
        return self.name


class ParentMembership(models.Model):
    family = models.ForeignKey(Family, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)

    manage_members = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["family", "user"],
                                               name="one_parent_membership")]


class ChildAccount(models.Model):
    family = models.ForeignKey(Family, on_delete=models.CASCADE)
    name = models.CharField(max_length=100)
    # The legacy v1 ledger is not tenant-aware. A mapping must be globally
    # unique until the authority moves to a tenant-aware database.
    ledger_child_id = models.CharField(max_length=128, unique=True)
    retiring = models.BooleanField(default=False)
    retired = models.BooleanField(default=False)

    def __str__(self):
        return self.name


class ParentPreference(models.Model):
    """Language belongs to the account, not to the current device."""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    language = models.CharField(max_length=2, choices=[("de", "Deutsch"), ("en", "English")])


PLATFORMS = (("linux", "Linux"), ("macos", "macOS"), ("windows", "Windows"))


class Device(models.Model):
    """One OS installation shared by children in a family."""
    platform = models.CharField(max_length=8, choices=PLATFORMS, blank=True, default="")
    family = models.ForeignKey(Family, on_delete=models.PROTECT)
    name = models.CharField(max_length=100)
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    retired = models.BooleanField(default=False)

    @property
    def ledger_id(self):
        return "zf-dev-" + self.public_id.hex


class DeviceAccess(models.Model):
    """v1 credentials are per child/device pair, not per physical machine."""
    device = models.ForeignKey(Device, related_name="accesses", on_delete=models.PROTECT)
    child = models.ForeignKey(ChildAccount, on_delete=models.PROTECT)
    credential = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    code_hash = models.CharField(max_length=64, blank=True, default="", db_index=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    csr_hash = models.CharField(max_length=64, blank=True, default="")
    issued_at = models.DateTimeField(null=True, blank=True)
    revoked = models.BooleanField(default=False)
    revocation_confirmed = models.BooleanField(default=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["device", "child"], name="one_device_child_access")]

    @property
    def principal(self):
        return "zf-pair-" + self.credential.hex


class PairRequest(models.Model):
    """Short-lived device-initiated enrollment; public handle is not a credential."""
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    token_hash = models.CharField(max_length=64, unique=True)
    csr_hash = models.CharField(max_length=64)
    code = models.CharField(max_length=6, unique=True)
    platform = models.CharField(max_length=8, choices=PLATFORMS, blank=True, default="")
    hostname = models.CharField(max_length=100)
    login = models.CharField(max_length=128)
    expires_at = models.DateTimeField(db_index=True)
    last_poll = models.DateTimeField(null=True, blank=True)
    access = models.ForeignKey(DeviceAccess, null=True, blank=True, on_delete=models.PROTECT)
    credential = models.UUIDField(null=True, blank=True)
    rejected = models.BooleanField(default=False)


class PairRate(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    window = models.DateTimeField(db_index=True)
    count = models.PositiveIntegerField(default=0)


class ParentSecurity(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    handle = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    session_epoch = models.PositiveBigIntegerField(default=0)


class ParentPasskey(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    credential_hash = models.CharField(max_length=64, unique=True)
    credential = models.BinaryField()
    origin = models.CharField(max_length=255)
    name = models.CharField(max_length=100)
    counter = models.PositiveBigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used = models.DateTimeField(null=True, blank=True)


class PasskeyChallenge(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    session_hash = models.CharField(max_length=64, db_index=True)
    purpose = models.CharField(max_length=12)
    origin = models.CharField(max_length=255)
    state = models.JSONField()
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.CASCADE)
    epoch = models.PositiveBigIntegerField(default=0)
    expires_at = models.DateTimeField(db_index=True)


class ParentAppGuard(models.Model):
    """Optional protection for a single Django database session."""
    session = models.OneToOneField("sessions.Session", primary_key=True, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    minutes = models.PositiveSmallIntegerField(default=5)
    confirm_unlimited = models.BooleanField(default=False)
    deadline = models.DateTimeField(null=True, blank=True)
    generation = models.UUIDField(default=uuid.uuid4, editable=False)
    unlimited_child = models.ForeignKey(ChildAccount, null=True, blank=True, on_delete=models.SET_NULL)
    unlimited_until = models.DateTimeField(null=True, blank=True)


class ParentInvitation(models.Model):
    """Single-use bearer invitation, never persist the raw token."""
    family = models.ForeignKey(Family, on_delete=models.CASCADE)
    inviter = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                related_name="sent_family_invitations")
    token_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)
    manage_members = models.BooleanField(default=False)
    revoked = models.BooleanField(default=False)
    accepted_at = models.DateTimeField(null=True, blank=True)
    accepted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name="accepted_family_invitations")


class BookingActor(models.Model):
    """Immutable display name captured before submitting a portal operation.

    This is attribution, not proof of a booking: only entries confirmed by
    the authority are rendered. Retain the name after membership removal.
    """
    operation = models.CharField(max_length=200, primary_key=True)
    child = models.ForeignKey(ChildAccount, on_delete=models.CASCADE)
    display_name = models.CharField(max_length=300)
