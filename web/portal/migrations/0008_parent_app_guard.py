import uuid
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    dependencies = [("portal", "0007_parent_security"), ("sessions", "0001_initial"),
                    migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.CreateModel(name="ParentAppGuard", fields=[
            ("session", models.OneToOneField(primary_key=True, serialize=False, on_delete=django.db.models.deletion.CASCADE, to="sessions.session")),
            ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL)),
            ("minutes", models.PositiveSmallIntegerField(default=5)),
            ("confirm_unlimited", models.BooleanField(default=False)),
            ("deadline", models.DateTimeField(null=True, blank=True)),
            ("generation", models.UUIDField(default=uuid.uuid4, editable=False)),
            ("unlimited_child", models.ForeignKey(null=True, blank=True, on_delete=django.db.models.deletion.SET_NULL, to="portal.childaccount")),
            ("unlimited_until", models.DateTimeField(null=True, blank=True)),
        ]),
    ]
