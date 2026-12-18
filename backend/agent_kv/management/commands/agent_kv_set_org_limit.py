from django.core.management.base import BaseCommand, CommandError

from agent_kv.models import AgentKVOrganizationRateLimit
from agent_kv.rate_limiter import AgentKVConcurrencyLimiter

from ._org_limit_shared import describe, resolve_organization


class Command(BaseCommand):
    help = "Set an organization's concurrent Agent-KV job limit."

    def add_arguments(self, parser):
        parser.add_argument("org", type=str, help="Organization ID or name")
        parser.add_argument("limit", type=int, help="Concurrent job limit (>= 1)")

    def handle(self, *args, **options):
        limit = options["limit"]
        # Refused here as well as by the field validator, because validators
        # only run on `full_clean()` and `update_or_create` does not call it.
        # A limit of 0 would read as "unset" while meaning "accept nothing".
        if limit < 1:
            raise CommandError("Limit must be 1 or greater")

        org = resolve_organization(options["org"])
        _, created = AgentKVOrganizationRateLimit.objects.update_or_create(
            organization=org, defaults={"concurrent_job_limit": limit}
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"{'Created' if created else 'Updated'} Agent-KV limit for "
                f"{describe(org)}: {limit} (cache invalidated on save)"
            )
        )

        try:
            usage = AgentKVConcurrencyLimiter.current_usage(str(org.id))
        except Exception as e:
            self.stdout.write(self.style.WARNING(f"Could not read usage: {e}"))
            return
        self.stdout.write(
            f"In flight now: {usage['org_count']}/{limit} for this organization"
        )
        if usage["org_count"] >= limit:
            self.stdout.write(
                self.style.WARNING(
                    "Already at or above the new limit: further submits queue "
                    "until running jobs finish."
                )
            )
