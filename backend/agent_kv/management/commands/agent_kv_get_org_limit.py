from django.conf import settings
from django.core.management.base import BaseCommand

from agent_kv.models import AgentKVOrganizationRateLimit
from agent_kv.rate_limiter import AgentKVConcurrencyLimiter

from ._org_limit_shared import describe, resolve_organization


class Command(BaseCommand):
    help = "Show an organization's Agent-KV job limit and what is in flight."

    def add_arguments(self, parser):
        parser.add_argument("org", type=str, help="Organization ID or name")

    def handle(self, *args, **options):
        org = resolve_organization(options["org"])
        row = AgentKVOrganizationRateLimit.objects.filter(organization=org).first()
        # Said explicitly, because "5" from a row and "5" from the setting
        # behave differently the next time someone changes the setting.
        if row is None:
            source = f"AGENT_KV_CONCURRENT_LIMIT default ({settings.AGENT_KV_CONCURRENT_LIMIT})"
            limit = settings.AGENT_KV_CONCURRENT_LIMIT
        else:
            source = "per-organization row"
            limit = row.concurrent_job_limit

        self.stdout.write(f"{describe(org)}: limit {limit} from {source}")
        try:
            usage = AgentKVConcurrencyLimiter.current_usage(str(org.id))
        except Exception as e:
            self.stdout.write(self.style.WARNING(f"Could not read usage: {e}"))
            return
        self.stdout.write(f"  in flight: {usage['org_count']}/{usage['org_limit']}")
        platform = usage["platform_limit"]
        self.stdout.write(
            f"  platform: {usage['platform_count']}/"
            f"{platform if platform else 'no ceiling'}"
        )
