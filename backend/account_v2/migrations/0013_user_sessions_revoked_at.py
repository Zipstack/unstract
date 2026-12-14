from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("account_v2", "0012_platform_key_key_idx"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="sessions_revoked_at",
            field=models.DateTimeField(
                blank=True,
                db_comment="When sign out everywhere last ran; an identity provider sign-in authenticated before this is refused",
                editable=False,
                null=True,
            ),
        ),
    ]
