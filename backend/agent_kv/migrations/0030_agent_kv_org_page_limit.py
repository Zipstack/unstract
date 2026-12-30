import uuid

import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("account_v2", "0013_user_sessions_revoked_at"),
        ("agent_kv", "0029_agent_kv_job_page_ledger"),
    ]

    operations = [
        migrations.CreateModel(
            name="AgentKVOrganizationPageLimit",
            fields=[
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("modified_at", models.DateTimeField(auto_now=True)),
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                (
                    "platform_page_limit",
                    models.PositiveIntegerField(
                        db_comment="Maximum platform-funded pages this organization may run, replacing the policy's limit. Absent row means the policy's limit.",
                        validators=[django.core.validators.MinValueValidator(1)],
                    ),
                ),
                (
                    "organization",
                    models.ForeignKey(
                        blank=True,
                        db_comment="Foreign key reference to the Organization model.",
                        editable=False,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        to="account_v2.organization",
                    ),
                ),
            ],
            options={
                "verbose_name": "Agent-KV Organization Page Limit",
                "verbose_name_plural": "Agent-KV Organization Page Limits",
                "db_table": "agent_kv_organization_page_limit",
            },
        ),
        migrations.AddConstraint(
            model_name="agentkvorganizationpagelimit",
            constraint=models.UniqueConstraint(
                fields=("organization",), name="unique_agent_kv_org_page_limit"
            ),
        ),
    ]
