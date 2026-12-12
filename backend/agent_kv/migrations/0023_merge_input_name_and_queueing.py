"""Rejoin the two leaves `agent_kv` grew while this branch was open.

`0017_agentkvjob_input_name` landed on main in parallel with this branch's
`0017_agent_kv_org_rate_limit` .. `0022_agent_kv_job_queued_idx`, so the app
had two leaf nodes and `migrate` refused to run at all.

A MERGE rather than a renumber, deliberately. Renaming main's migration to sit
after `0022` would make Django treat it as unapplied on every database that
already ran main -- and re-running it would fail on an `input_name` column that
is already there. A merge node records that both lines are applied and adds no
operations of its own, so it is a no-op everywhere.
"""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("agent_kv", "0017_agentkvjob_input_name"),
        ("agent_kv", "0022_agent_kv_job_queued_idx"),
    ]

    operations = []
