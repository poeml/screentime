import uuid
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    dependencies = [("portal", "0006_child_retirement"), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.CreateModel(name="ParentSecurity", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("handle", models.UUIDField(default=uuid.uuid4, unique=True, editable=False)),
            ("session_epoch", models.PositiveBigIntegerField(default=0)),
            ("user", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL)),
        ]),
        migrations.CreateModel(name="ParentPasskey", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("credential_hash", models.CharField(max_length=64, unique=True)),
            ("credential", models.BinaryField()),
            ("origin", models.CharField(max_length=255)),
            ("name", models.CharField(max_length=100)),
            ("counter", models.PositiveBigIntegerField(default=0)),
            ("created_at", models.DateTimeField(auto_now_add=True)),
            ("last_used", models.DateTimeField(null=True, blank=True)),
            ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL)),
        ]),
        migrations.CreateModel(name="PasskeyChallenge", fields=[
            ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
            ("session_hash", models.CharField(max_length=64, db_index=True)),
            ("purpose", models.CharField(max_length=12)),
            ("origin", models.CharField(max_length=255)),
            ("state", models.JSONField()),
            ("epoch", models.PositiveBigIntegerField(default=0)),
            ("expires_at", models.DateTimeField(db_index=True)),
            ("user", models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL)),
        ]),
    ]
