from django.core.management.base import BaseCommand

from agent_kv.models import _clear_org_limit_cache

from ._org_limit_shared import describe, resolve_organization


class Command(BaseCommand):
    help = "Drop the cached Agent-KV ceiling for one organization."

    def add_arguments(self, parser):
        parser.add_argument("org", type=str, help="Organization ID or name")

    def handle(self, *args, **options):
        org = resolve_organization(options["org"])
        _clear_org_limit_cache(org.id)
        self.stdout.write(
            self.style.SUCCESS(f"Cleared the cached Agent-KV ceiling for {describe(org)}")
        )
