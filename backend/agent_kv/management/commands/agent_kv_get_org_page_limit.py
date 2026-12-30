from django.core.management.base import BaseCommand

from agent_kv.models import AgentKVOrganizationPageLimit

from ._org_limit_shared import describe, resolve_organization


class Command(BaseCommand):
    help = "Show an organization's platform-funded page limit."

    def add_arguments(self, parser):
        parser.add_argument("org", type=str, help="Organization ID or name")

    def handle(self, *args, **options):
        org = resolve_organization(options["org"])
        row = AgentKVOrganizationPageLimit.objects.filter(organization=org).first()
        if row is None:
            self.stdout.write(
                f"{describe(org)} has no page limit row; the policy's limit applies."
            )
            return
        self.stdout.write(
            f"{describe(org)}: page limit {row.platform_page_limit} "
            f"from per-organization row"
        )
