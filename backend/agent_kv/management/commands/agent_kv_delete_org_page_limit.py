from django.core.management.base import BaseCommand

from agent_kv.models import AgentKVOrganizationPageLimit

from ._org_limit_shared import describe, resolve_organization


class Command(BaseCommand):
    help = "Remove an organization's page limit row, restoring the policy's limit."

    def add_arguments(self, parser):
        parser.add_argument("org", type=str, help="Organization ID or name")

    def handle(self, *args, **options):
        org = resolve_organization(options["org"])
        row = AgentKVOrganizationPageLimit.objects.filter(organization=org).first()
        if row is None:
            self.stdout.write(
                f"{describe(org)} has no page limit row; already on the policy's limit."
            )
            return
        previous = row.platform_page_limit
        row.delete()
        self.stdout.write(
            self.style.SUCCESS(
                f"Removed the page limit of {previous} for {describe(org)}; "
                f"now on the policy's limit."
            )
        )
