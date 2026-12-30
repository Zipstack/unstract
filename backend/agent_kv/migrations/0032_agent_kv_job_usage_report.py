"""What the deployment's usage reporter did with a finished job.

Additive. ``usage_report`` is ``''`` until a report has run, and
``usage_reported_at`` is NULL until then; every existing row reads as not yet
reported. ``usage_report`` is NOT NULL, so it keeps ``''`` as a DATABASE default:
Django drops the default it used to fill existing rows, and the previous release
inserts job rows without this column during a rollout or after a rollback.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("agent_kv", "0031_agent_kv_job_org_created_all"),
    ]

    operations = [
        migrations.AddField(
            model_name="agentkvjob",
            name="usage_report",
            field=models.CharField(
                blank=True,
                choices=[
                    ("sent", "Sent"),
                    ("not_billed", "Not Billed"),
                    ("deferred", "Deferred"),
                ],
                default="",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="agentkvjob",
            name="usage_reported_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunSQL(
            sql="""ALTER TABLE "agent_kv_job" ALTER COLUMN "usage_report" SET DEFAULT ''""",
            reverse_sql="""ALTER TABLE "agent_kv_job" ALTER COLUMN "usage_report" DROP DEFAULT""",
        ),
    ]
