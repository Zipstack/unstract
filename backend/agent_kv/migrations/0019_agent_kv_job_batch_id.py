"""Add the `batch_id` column that groups the N jobs of one multi-file submit.

`POST /api/v1/agentic-extract/` now accepts up to 32 documents and creates one
job per document, so a caller who submitted a batch holds one handle instead
of N job ids. `GET .../batches/{batch_id}` is what that handle opens, and this
column is what it looks up.

NULL for every job that predates this and for every single-file submit through
the legacy `file` field, whose response carries no batch handle -- see the
field's own comment for why it is not backfilled with the job's own id.

**Ordinary and atomic, and separate from the index build on purpose.** The
index needs `atomic = False` (see 0021), and Django records a migration only
once its LAST operation succeeds -- so with the column in that same migration,
an interrupted `CREATE INDEX CONCURRENTLY` leaves the column committed and the
migration unrecorded. The replay then re-runs `ALTER TABLE ... ADD COLUMN`,
which has no `IF NOT EXISTS`, and dies on `DuplicateColumn`; because
`entrypoint.sh` migrates before gunicorn starts, every backend pod then fails
to start, and the documented index recovery does not clear it because the
failure is one operation earlier. `0014`, which 0021 follows, has no AddField
for exactly this reason.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("agent_kv", "0018_agent_kv_job_dispatch_payload"),
    ]

    operations = [
        migrations.AddField(
            model_name="agentkvjob",
            name="batch_id",
            field=models.UUIDField(
                blank=True,
                db_comment=(
                    "Groups the jobs created by one multi-file submit. NULL for "
                    "a single-file submit through the legacy `file` field."
                ),
                null=True,
            ),
        ),
    ]
