# SPDX-License-Identifier: GPL-3.0-or-later
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    initial = True
    dependencies = [migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.CreateModel(name="Family", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("name", models.CharField(max_length=100)),
        ]),
        migrations.CreateModel(name="ChildAccount", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("name", models.CharField(max_length=100)),
            ("ledger_child_id", models.CharField(max_length=128, unique=True)),
            ("family", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to="portal.family")),
        ]),
        migrations.CreateModel(name="ParentMembership", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("family", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to="portal.family")),
            ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL)),
        ], options={"constraints": [
            models.UniqueConstraint(fields=("family", "user"), name="one_parent_membership"),
        ]}),
    ]
