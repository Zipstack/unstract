"""The support-raisable per-organisation platform page limit.

DB-backed (``TestCase``): the limit is a row, the commands write and delete
it, and the lookup has to work with the organisation thread-local unset (the
Agent-KV submit route never sets it), which only a real query shows.
"""

import os
from io import StringIO

import django
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from account_v2.models import Organization  # noqa: E402
from django.contrib import admin  # noqa: E402
from django.core.management import call_command  # noqa: E402
from django.core.management.base import CommandError  # noqa: E402
from django.test import TestCase  # noqa: E402
from utils.user_context import UserContext  # noqa: E402

from agent_kv.models import AgentKVOrganizationPageLimit  # noqa: E402
from agent_kv.page_cap import org_page_limit  # noqa: E402


def _run(name, *args):
    out = StringIO()
    call_command(name, *args, stdout=out)
    return out.getvalue()


class TestOrgPageLimit(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(
            display_name="Acme", organization_id="org_acme", name="acme"
        )
        UserContext.set_organization_identifier(None)

    def test_set_get_delete_round_trip(self):
        _run("agent_kv_set_org_page_limit", "org_acme", "5000")
        row = AgentKVOrganizationPageLimit.objects.get(organization=self.org)
        assert row.platform_page_limit == 5000

        assert "5000" in _run("agent_kv_get_org_page_limit", "org_acme")

        _run("agent_kv_set_org_page_limit", "acme", "7000")
        row.refresh_from_db()
        assert row.platform_page_limit == 7000

        _run("agent_kv_delete_org_page_limit", "org_acme")
        assert not AgentKVOrganizationPageLimit.objects.filter(
            organization=self.org
        ).exists()

    def test_get_and_delete_without_a_row_say_so(self):
        assert "no" in _run("agent_kv_get_org_page_limit", "org_acme").lower()
        assert "no" in _run("agent_kv_delete_org_page_limit", "org_acme").lower()

    def test_set_refuses_unknown_org(self):
        with self.assertRaises(CommandError):
            _run("agent_kv_set_org_page_limit", "nope", "5000")
        assert not AgentKVOrganizationPageLimit.objects.exists()

    def test_set_refuses_a_non_positive_limit(self):
        with self.assertRaises(CommandError):
            _run("agent_kv_set_org_page_limit", "org_acme", "0")
        assert not AgentKVOrganizationPageLimit.objects.exists()

    def test_admin_registered(self):
        assert AgentKVOrganizationPageLimit in admin.site._registry

    def test_org_page_limit_reads_the_row(self):
        # The submit route leaves the organisation thread-local unset; the
        # lookup must not depend on it.
        assert UserContext.get_organization() is None
        assert org_page_limit(self.org.id) is None

        AgentKVOrganizationPageLimit.objects.create(
            organization=self.org, platform_page_limit=5000
        )
        assert UserContext.get_organization() is None
        assert org_page_limit(self.org.id) == 5000
