"""Shared helpers for the Agent-KV per-organisation ceiling commands.

Leading underscore deliberately: Django's command discovery skips files that
start with one, so this is a module rather than a fifth command.
"""

from account_v2.models import Organization
from django.core.management.base import CommandError


def resolve_organization(org_ref: str) -> Organization:
    """Find an organisation by its `organization_id` slug, else by name.

    Both are accepted because an operator reading a support ticket has the
    slug and an operator reading a dashboard has the name, and guessing wrong
    costs a round trip.
    """
    org = Organization.objects.filter(organization_id=org_ref).first()
    if org is None:
        org = Organization.objects.filter(name=org_ref).first()
    if org is None:
        raise CommandError(f'No organization with ID or name "{org_ref}"')
    return org


def describe(org: Organization) -> str:
    return f'"{org.name}" ({org.organization_id})'
