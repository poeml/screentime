from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [("portal", "0005_device_pair")]
    operations = [
        migrations.AddField(model_name="childaccount", name="retiring", field=models.BooleanField(default=False)),
        migrations.AddField(model_name="childaccount", name="retired", field=models.BooleanField(default=False)),
    ]
