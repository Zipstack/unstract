from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("agent_kv", "0015_agentkvjoblog"),
    ]

    operations = [
        migrations.AddField(
            model_name="agentkvjob",
            name="hitl_pushed",
            field=models.BooleanField(default=None, null=True),
        ),
    ]
