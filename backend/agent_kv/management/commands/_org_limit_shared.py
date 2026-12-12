"""Shared helpers for the Agent-KV per-organisation ceiling commands.

Leading underscore deliberately: Django's command discovery skips files that
start with one, so this is a module rather than a sixth command.
"""

from account_v2.models import Organization
from django.core.management.base import CommandError


def resolve_organization(org_ref: str) -> Organization:
    """Find an organisation by its `organization_id` slug, else by name.

    Both are accepted because an operator reading a support ticket has the
    slug and an operator reading a dashboard has the name, and guessing wrong
    costs a round trip.

    An ambiguous NAME is refused rather than resolved. `Organization.name`
    carries no uniqueness constraint -- only `organization_id` does -- so
    `.filter(name=...).first()` with no ordering returned whichever row the
    database happened to hand back first. These commands edit a production
    concurrency ceiling, so that silently applied an operator's change to an
    arbitrary one of the matching tenants, and the confirmation line named the
    row it picked rather than the one they meant. The slug lookup needs no such
    guard and keeps its fast path.
    """
    org = Organization.objects.filter(organization_id=org_ref).first()
    if org is not None:
        return org
    matches = Organization.objects.filter(name=org_ref).order_by("organization_id")
    # Sliced for the SAMPLE only. `len()` of the slice reported "matches 6" for
    # any number at or above 6, so an operator with 50 same-named organisations
    # was told a figure the slice had invented.
    by_name = list(matches[:6])
    if not by_name:
        raise CommandError(f'No organization with ID or name "{org_ref}"')
    if len(by_name) > 1:
        total = matches.count()
        slugs = ", ".join(o.organization_id for o in by_name[:5])
        more = ", ..." if total > 5 else ""
        raise CommandError(
            f'"{org_ref}" matches {total} organizations by name '
            f"({slugs}{more}). Organization names are not unique -- re-run with "
            f"the organization ID of the one you mean."
        )
    return by_name[0]


def describe(org: Organization) -> str:
    return f'"{org.name}" ({org.organization_id})'
