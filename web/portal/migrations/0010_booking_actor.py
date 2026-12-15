from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("portal", "0009_parent_invitation")]
    operations = [
        migrations.CreateModel(
            name="BookingActor",
            fields=[
                ("operation", models.CharField(max_length=200, primary_key=True, serialize=False)),
                ("display_name", models.CharField(max_length=300)),
                ("child", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to="portal.childaccount")),
            ],
        ),
    ]
