from django.core.management.base import BaseCommand, CommandError

from agent_kv.models import AgentKVOrganizationPageLimit

from ._org_limit_shared import describe, resolve_organization


class Command(BaseCommand):
    help = "Set an organization's platform-funded page limit."

    def add_arguments(self, parser):
        parser.add_argument("org", type=str, help="Organization ID or name")
        parser.add_argument("limit", type=int, help="Platform page limit (>= 1)")

    def handle(self, *args, **options):
        limit = options["limit"]
        # Refused here as well as by the field validator, because validators
        # only run on `full_clean()` and `update_or_create` does not call it.
        if limit < 1:
            raise CommandError("Limit must be 1 or greater")

        org = resolve_organization(options["org"])
        _, created = AgentKVOrganizationPageLimit.objects.update_or_create(
            organization=org, defaults={"platform_page_limit": limit}
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"{'Created' if created else 'Updated'} Agent-KV page limit for "
                f"{describe(org)}: {limit}"
            )
        )
