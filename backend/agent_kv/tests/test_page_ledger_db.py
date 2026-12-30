"""The platform-funded page count, and the writes that feed it.

DB-backed (``TestCase``): the sum is a SQL aggregate over real rows, and the
``pages_billable`` writes ride the same guarded UPDATEs as the terminal
transition, which a mock would only ever agree with.
"""

import os
import uuid
from datetime import timedelta

import django
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from account_v2.models import Organization  # noqa: E402
from adapter_processor_v2.models import AdapterInstance  # noqa: E402
from django.test import TestCase  # noqa: E402
from django.utils import timezone  # noqa: E402
from utils.user_context import UserContext  # noqa: E402

from agent_kv.constants import MULTI_EXTRACTOR_NAME  # noqa: E402
from agent_kv.models import (  # noqa: E402
    AgentKVJob,
    Funding,
    JobExtractor,
    JobStatus,
)
from agent_kv.page_ledger import (  # noqa: E402
    free_trial_adapter_ids,
    platform_pages_used,
)

_RESULT = "unstract/agent_kv/org/job/result-abc.json"
_LONG_AGO = timezone.now() - timedelta(days=365)


class _Rows(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(
            display_name="Acme", organization_id="org_acme", name="acme"
        )
        self.other = Organization.objects.create(
            display_name="Other", organization_id="org_other", name="other"
        )
        UserContext.set_organization_identifier(None)

    def _job(self, org=None, **kwargs):
        kwargs.setdefault("llm_funding", Funding.PLATFORM)
        kwargs.setdefault("extractor", JobExtractor.TABLE)
        job = AgentKVJob(organization_id=(org or self.org).id, **kwargs)
        job.save()
        return job

    def _used(self, org=None, since=_LONG_AGO):
        return platform_pages_used((org or self.org).id, since)


class TestPlatformPagesUsed(_Rows):
    def test_pages_used_counts_completed_and_in_flight(self):
        self._job(status=JobStatus.COMPLETED, pages_billable=5, pages_total=50)
        self._job(status=JobStatus.RUNNING, pages_total=3)
        self._job(status=JobStatus.PENDING, pages_total=None)

        assert self._used() == 5 + 3 + 1

    def test_dispatched_counts_its_reservation(self):
        self._job(status=JobStatus.DISPATCHED, pages_total=4)

        assert self._used() == 4

    def test_completed_without_pages_billable_falls_back(self):
        self._job(status=JobStatus.COMPLETED, pages_billable=None, pages_total=8)

        assert self._used() == 8

    def test_pages_used_ignores_failed_and_bare_cancel(self):
        self._job(status=JobStatus.FAILED, pages_total=50)
        self._job(status=JobStatus.CANCELLED, pages_total=50, result_ref="")

        assert self._used() == 0

    def test_pages_used_counts_cancelled_with_result(self):
        self._job(
            status=JobStatus.CANCELLED,
            result_ref=_RESULT,
            pages_billable=4,
            pages_total=50,
        )

        assert self._used() == 4

    def test_pages_used_counts_cancelled_with_result_and_no_billable(self):
        self._job(
            status=JobStatus.CANCELLED,
            result_ref=_RESULT,
            pages_billable=None,
            pages_total=4,
        )

        assert self._used() == 4

    def test_pages_used_ignores_own_funded_and_other_orgs(self):
        self._job(
            status=JobStatus.COMPLETED,
            pages_billable=9,
            llm_funding=Funding.OWN,
            ocr_funding=Funding.OWN,
        )
        self._job(org=self.other, status=JobStatus.COMPLETED, pages_billable=7)
        self._job(
            status=JobStatus.COMPLETED,
            pages_billable=2,
            llm_funding=Funding.OWN,
            ocr_funding=Funding.PLATFORM,
        )

        assert self._used() == 2
        assert self._used(self.other) == 7

    def test_pages_used_respects_since(self):
        old = self._job(status=JobStatus.COMPLETED, pages_billable=6)
        AgentKVJob.objects.filter(id=old.id).update(
            created_at=timezone.now() - timedelta(days=40)
        )
        self._job(status=JobStatus.COMPLETED, pages_billable=1)

        assert self._used(since=timezone.now() - timedelta(days=30)) == 1
        assert self._used() == 7

    def test_multi_parent_row_not_counted(self):
        parent = self._job(
            status=JobStatus.RUNNING, extractor=MULTI_EXTRACTOR_NAME, pages_total=10
        )
        self._job(status=JobStatus.RUNNING, pages_total=10, parent_id=parent.id)

        assert self._used() == 10

    def test_nothing_is_zero(self):
        assert self._used() == 0


class TestPagesBillableWrites(_Rows):
    def test_complete_sets_pages_billable(self):
        job = self._job(status=JobStatus.RUNNING, pages_total=9)

        done = AgentKVJob.mark_terminal(
            job.id, self.org.id, JobStatus.COMPLETED, usage_summary={"pages": 6}
        )
        job.refresh_from_db()

        assert done is True
        assert job.pages_billable == 6

    def test_complete_without_usage_falls_back_to_pages_total(self):
        job = self._job(status=JobStatus.RUNNING, pages_total=9)

        AgentKVJob.mark_terminal(job.id, self.org.id, JobStatus.COMPLETED)
        job.refresh_from_db()

        assert job.pages_billable == 9

    def test_failed_leaves_pages_billable_unset(self):
        job = self._job(status=JobStatus.RUNNING, pages_total=9)

        AgentKVJob.mark_terminal(
            job.id, self.org.id, JobStatus.FAILED, usage_summary={"pages": 6}
        )
        job.refresh_from_db()

        assert job.pages_billable is None

    def test_attach_to_cancelled_sets_pages_billable(self):
        job = self._job(status=JobStatus.CANCELLED, pages_total=9, input_ref="x")

        attached = AgentKVJob.attach_result_to_cancelled(
            job.id, self.org.id, result_ref=_RESULT, usage_summary={"pages": 4}
        )
        job.refresh_from_db()

        assert attached is True
        assert job.pages_billable == 4

    def test_attach_to_cancelled_without_usage_uses_pages_total(self):
        job = self._job(status=JobStatus.CANCELLED, pages_total=9)

        AgentKVJob.attach_result_to_cancelled(job.id, self.org.id, result_ref=_RESULT)
        job.refresh_from_db()

        assert job.pages_billable == 9


class TestFreeTrialAdapterIds(_Rows):
    """Run with no organisation thread-local, as on the Agent-KV submit route."""

    def _adapter(self, org, *, friction_less):
        return AdapterInstance.objects.create(
            adapter_name=f"a-{uuid.uuid4().hex[:8]}",
            adapter_id="anthropic|abc",
            adapter_type="LLM",
            adapter_metadata={},
            organization=org,
            is_friction_less=friction_less,
        )

    def test_free_trial_ids_finds_friction_less_adapters(self):
        free = self._adapter(self.org, friction_less=True)
        normal = self._adapter(self.org, friction_less=False)
        assert UserContext.get_organization() is None

        found = free_trial_adapter_ids(
            {"llm": str(free.id), "lite_llm": str(normal.id), "ink_llm": "platform:llm"},
            self.org.id,
        )

        assert found == {str(free.id)}

    def test_free_trial_ids_ignores_other_orgs(self):
        theirs = self._adapter(self.other, friction_less=True)

        found = free_trial_adapter_ids({"llm": str(theirs.id)}, self.org.id)

        assert found == set()
