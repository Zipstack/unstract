"""Multi-extractor jobs: a parent row plus one child job per extractor.

Additive only. `parent` and `dispatch_spec` are nullable, and every existing row
is a top-level single-extractor job, which is exactly what NULL in both means,
so there is nothing to backfill. The `extractor` choices change is model state
only (Django emits no DDL for `choices`; see 0005).

`parent` is added WITHOUT the FK's implicit index (`db_index=False`). That index
would be a plain CREATE INDEX inside this transaction, blocking writes to
`agent_kv_job` for as long as it takes to build. 0019 builds it CONCURRENTLY.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("agent_kv", "0017_agentkvjob_input_name"),
    ]

    operations = [
        migrations.AddField(
            model_name="agentkvjob",
            name="parent",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="children",
                to="agent_kv.agentkvjob",
                db_index=False,
            ),
        ),
        migrations.AddField(
            model_name="agentkvjob",
            name="dispatch_spec",
            field=models.JSONField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="agentkvjob",
            name="extractor",
            field=models.CharField(
                choices=[("kv", "Kv"), ("table", "Table"), ("multi", "Multi")],
                max_length=32,
            ),
        ),
    ]
