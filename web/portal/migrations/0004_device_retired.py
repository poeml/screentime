from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("portal", "0003_device_access")]
    operations = [
        migrations.AddField(model_name="device", name="retired",
                            field=models.BooleanField(default=False)),
    ]
