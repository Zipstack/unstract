"""What the review rules decided for a job, in the evaluator's own words.

Blank rather than nullable, matching `hitl_queue_class` beside it: every
existing row can honestly take `""`, because none of them were submitted with
rules, and the read sites all test truthiness rather than `is not None`.

Bounded at 512 because the text is built from the caller's own rule values.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("agent_kv", "0011_agentkvjob_hitl_rules"),
    ]

    operations = [
        migrations.AddField(
            model_name="agentkvjob",
            name="hitl_push_decision",
            field=models.CharField(blank=True, default="", max_length=512),
        ),
    ]
