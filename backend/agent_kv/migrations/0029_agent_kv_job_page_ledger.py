"""The page ledger on the job row: who paid for the models and OCR, and the pages billed.

Additive. ``llm_funding`` / ``ocr_funding`` default to ``own`` (so every
existing row reads as not platform-funded, which it was not counted as before)
and ``pages_billable`` is nullable (NULL until a job completes). Constant
defaults on Postgres 11+ add the columns without rewriting the table.
"""

from django.db import migrations, models

_FUNDING_CHOICES = [
    ("platform", "Platform"),
    ("free_trial", "Free Trial"),
    ("own", "Own"),
]


class Migration(migrations.Migration):
    dependencies = [
        ("agent_kv", "0028_agent_kv_job_waiting_child_idx"),
    ]

    operations = [
        migrations.AddField(
            model_name="agentkvjob",
            name="llm_funding",
            field=models.CharField(
                choices=_FUNDING_CHOICES, default="own", max_length=16
            ),
        ),
        migrations.AddField(
            model_name="agentkvjob",
            name="ocr_funding",
            field=models.CharField(
                choices=_FUNDING_CHOICES, default="own", max_length=16
            ),
        ),
        migrations.AddField(
            model_name="agentkvjob",
            name="pages_billable",
            field=models.IntegerField(blank=True, null=True),
        ),
    ]
