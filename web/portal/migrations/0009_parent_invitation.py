from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    dependencies = [("portal", "0008_parent_app_guard"), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.AddField(model_name="parentmembership", name="manage_members", field=models.BooleanField(default=True)),
        migrations.CreateModel(name="ParentInvitation", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("token_hash", models.CharField(max_length=64, unique=True)),
            ("created_at", models.DateTimeField(auto_now_add=True)),
            ("expires_at", models.DateTimeField(db_index=True)),
            ("manage_members", models.BooleanField(default=False)),
            ("revoked", models.BooleanField(default=False)),
            ("accepted_at", models.DateTimeField(null=True, blank=True)),
            ("accepted_by", models.ForeignKey(null=True, blank=True, on_delete=django.db.models.deletion.SET_NULL, related_name="accepted_family_invitations", to=settings.AUTH_USER_MODEL)),
            ("family", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to="portal.family")),
            ("inviter", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="sent_family_invitations", to=settings.AUTH_USER_MODEL)),
        ]),
    ]
