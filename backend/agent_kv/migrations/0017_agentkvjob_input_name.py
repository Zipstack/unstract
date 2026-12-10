from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("agent_kv", "0016_agentkvjob_hitl_pushed"),
    ]

    operations = [
        migrations.AddField(
            model_name="agentkvjob",
            name="input_name",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
        # Django drops the default it adds; pods still on the old code insert
        # rows without this column during a rollout (see 0012).
        migrations.RunSQL(
            "ALTER TABLE agent_kv_job ALTER COLUMN input_name SET DEFAULT ''",
            reverse_sql="ALTER TABLE agent_kv_job ALTER COLUMN input_name DROP DEFAULT",
        ),
    ]
