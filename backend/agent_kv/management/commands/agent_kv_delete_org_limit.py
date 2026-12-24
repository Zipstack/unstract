from django.conf import settings
from django.core.management.base import BaseCommand

from agent_kv.models import AgentKVOrganizationRateLimit

from ._org_limit_shared import describe, resolve_organization


class Command(BaseCommand):
    help = "Remove an organization's custom Agent-KV limit, restoring the default."

    def add_arguments(self, parser):
        parser.add_argument("org", type=str, help="Organization ID or name")

    def handle(self, *args, **options):
        org = resolve_organization(options["org"])
        row = AgentKVOrganizationRateLimit.objects.filter(organization=org).first()
        if row is None:
            self.stdout.write(
                f"{describe(org)} has no custom limit; already on the default."
            )
            return
        previous = row.concurrent_job_limit
        # `.delete()` on the instance fires post_delete, which invalidates the
        # cache. A queryset `.delete()` would also fire it, but deleting the
        # instance keeps the signal path obvious at the call site.
        row.delete()
        self.stdout.write(
            self.style.SUCCESS(
                f"Removed the custom limit of {previous} for {describe(org)}; "
                f"now on the default of {settings.AGENT_KV_CONCURRENT_LIMIT}."
            )
        )
