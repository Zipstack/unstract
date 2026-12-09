from django.conf import settings
from django.core.management.base import BaseCommand

from agent_kv.models import AgentKVOrganizationRateLimit


class Command(BaseCommand):
    help = "List every organization with a custom Agent-KV job limit."

    def handle(self, *args, **options):
        rows = AgentKVOrganizationRateLimit.objects.select_related(
            "organization"
        ).order_by("organization__name")
        if not rows:
            self.stdout.write(
                "No per-organization rows. Every organization is on the "
                f"AGENT_KV_CONCURRENT_LIMIT default of "
                f"{settings.AGENT_KV_CONCURRENT_LIMIT}."
            )
            return
        self.stdout.write(
            f"{len(rows)} organization(s) overriding the default of "
            f"{settings.AGENT_KV_CONCURRENT_LIMIT}:"
        )
        for row in rows:
            org = row.organization
            name = org.name if org else "(orphaned row)"
            slug = org.organization_id if org else "-"
            self.stdout.write(f"  {row.concurrent_job_limit:>5}  {name} ({slug})")
