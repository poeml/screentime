# SPDX-License-Identifier: GPL-3.0-or-later
import uuid
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("portal", "0002_parentpreference")]
    operations = [
        migrations.CreateModel(name="Device", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("name", models.CharField(max_length=100)),
            ("public_id", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
            ("family", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="portal.family")),
        ]),
        migrations.CreateModel(name="DeviceAccess", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("credential", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
            ("code_hash", models.CharField(blank=True, db_index=True, default="", max_length=64)),
            ("expires_at", models.DateTimeField(blank=True, null=True)),
            ("csr_hash", models.CharField(blank=True, default="", max_length=64)),
            ("issued_at", models.DateTimeField(blank=True, null=True)),
            ("revoked", models.BooleanField(default=False)),
            ("revocation_confirmed", models.BooleanField(default=False)),
            ("device", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="accesses", to="portal.device")),
            ("child", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="portal.childaccount")),
        ]),
        migrations.AddConstraint(model_name="deviceaccess",
            constraint=models.UniqueConstraint(fields=("device", "child"), name="one_device_child_access")),
    ]
