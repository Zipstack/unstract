"""The per-key webhook setting. One new table; no change to existing ones."""

import uuid

import django.db.models.deletion
import utils.fields
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("account_v2", "0013_user_sessions_revoked_at"),
        ("agent_kv", "0019_agent_kv_job_parent_idx"),
    ]

    operations = [
        migrations.CreateModel(
            name="AgentKVWebhookConfig",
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
                ("url", models.URLField(max_length=1024)),
                (
                    "authorization_type",
                    models.CharField(
                        choices=[
                            ("BEARER", "Bearer"),
                            ("API_KEY", "Api key"),
                            ("CUSTOM_HEADER", "Custom header"),
                            ("NONE", "None"),
                        ],
                        default="NONE",
                        max_length=50,
                    ),
                ),
                (
                    "authorization_header",
                    models.CharField(blank=True, default="", max_length=128),
                ),
                ("authorization_secret", utils.fields.EncryptedBinaryField(null=True)),
                (
                    "created_by",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "key",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="webhook_config",
                        to="agent_kv.agentkvkey",
                    ),
                ),
                (
                    "modified_by",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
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
                "db_table": "agent_kv_webhook_config",
            },
        ),
    ]
