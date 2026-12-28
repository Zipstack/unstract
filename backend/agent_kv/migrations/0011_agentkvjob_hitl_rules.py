"""The rules that select which completed jobs are pushed for review.

Nullable rather than a default of `{}`: "no rules given" and "an empty rule
object" are different requests, and the submit serializer refuses the second.
NULL is the only value every existing row can honestly take -- none of them
were submitted with rules.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("agent_kv", "0010_agentkvjob_hitl_queue_name"),
    ]

    operations = [
        migrations.AddField(
            model_name="agentkvjob",
            name="hitl_rules",
            field=models.JSONField(blank=True, null=True),
        ),
    ]
