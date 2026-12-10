from django.db import migrations, models
import django.db.models.deletion
import uuid

class Migration(migrations.Migration):
    dependencies = [("portal", "0004_device_retired")]
    operations = [
        migrations.CreateModel(name="PairRequest", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("public_id", models.UUIDField(default=uuid.uuid4, unique=True, editable=False)),
            ("token_hash", models.CharField(max_length=64, unique=True)),
            ("csr_hash", models.CharField(max_length=64)),
            ("code", models.CharField(max_length=6, unique=True)),
            ("hostname", models.CharField(max_length=100)),
            ("login", models.CharField(max_length=128)),
            ("expires_at", models.DateTimeField(db_index=True)),
            ("last_poll", models.DateTimeField(null=True, blank=True)),
            ("access", models.ForeignKey(null=True, blank=True, on_delete=django.db.models.deletion.PROTECT, to="portal.deviceaccess")),
            ("credential", models.UUIDField(null=True, blank=True)),
            ("rejected", models.BooleanField(default=False)),
        ]),
        migrations.CreateModel(name="PairRate", fields=[
            ("key", models.CharField(max_length=64, primary_key=True, serialize=False)),
            ("window", models.DateTimeField(db_index=True)),
            ("count", models.PositiveIntegerField(default=0)),
        ]),
    ]
