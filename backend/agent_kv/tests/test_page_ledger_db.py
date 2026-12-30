"""The platform-funded page count, and the writes that feed it.

DB-backed (``TestCase``): the sum is a SQL aggregate over real rows, and the
``pages_billable`` writes ride the same guarded UPDATEs as the terminal
transition, which a mock would only ever agree with.
"""

import os
import uuid
from datetime import timedelta
from unittest import mock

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

from agent_kv import multi  # noqa: E402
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
    """The cap counts Unstract's SPEND, not the bill.

    Every platform-funded job that was dispatched (whatever its outcome) or is
    still waiting or running counts its reservation. Billing
    (`pages_billable`) is a separate ledger.
    """

    def _ran(self, **kwargs):
        """A job that reached an executor: OCR and model calls were paid for."""
        kwargs.setdefault("dispatched_at", timezone.now())
        return self._job(**kwargs)

    def test_pages_used_counts_completed_and_in_flight(self):
        self._ran(status=JobStatus.COMPLETED, pages_billable=5, pages_total=50)
        self._job(status=JobStatus.RUNNING, pages_total=3)
        self._job(status=JobStatus.PENDING, pages_total=None)

        assert self._used() == 50 + 3 + 1

    def test_dispatched_counts_its_reservation(self):
        self._job(status=JobStatus.DISPATCHED, pages_total=4)

        assert self._used() == 4

    def test_completed_counts_its_reservation_not_pages_billable(self):
        self._ran(status=JobStatus.COMPLETED, pages_billable=2, pages_total=8)
        self._ran(status=JobStatus.COMPLETED, pages_billable=None, pages_total=None)

        assert self._used() == 8 + 1

    def test_dispatched_failed_counts_its_reservation(self):
        self._ran(status=JobStatus.FAILED, pages_total=50)

        assert self._used() == 50

    def test_dispatched_cancel_without_result_counts_its_reservation(self):
        self._ran(status=JobStatus.CANCELLED, pages_total=50, result_ref="")

        assert self._used() == 50

    def test_dispatched_cancel_with_result_counts_its_reservation(self):
        self._ran(
            status=JobStatus.CANCELLED,
            result_ref=_RESULT,
            pages_billable=4,
            pages_total=50,
        )

        assert self._used() == 50

    def test_never_dispatched_failed_or_cancelled_count_0(self):
        self._job(status=JobStatus.FAILED, pages_total=50)
        self._job(status=JobStatus.CANCELLED, pages_total=50, result_ref="")

        assert self._used() == 0

    def test_a_zero_page_count_reserves_one(self):
        # The same rule as the submit's reservation, so the two cannot drift.
        self._job(status=JobStatus.RUNNING, pages_total=0)
        self._ran(status=JobStatus.FAILED, pages_total=0)

        assert self._used() == 2

    def test_pages_used_ignores_own_funded_and_other_orgs(self):
        self._ran(
            status=JobStatus.COMPLETED,
            pages_total=9,
            llm_funding=Funding.OWN,
            ocr_funding=Funding.OWN,
        )
        self._ran(org=self.other, status=JobStatus.COMPLETED, pages_total=7)
        self._ran(
            status=JobStatus.COMPLETED,
            pages_total=2,
            llm_funding=Funding.OWN,
            ocr_funding=Funding.PLATFORM,
        )

        assert self._used() == 2
        assert self._used(self.other) == 7

    def test_pages_used_respects_since(self):
        old = self._ran(status=JobStatus.COMPLETED, pages_total=6)
        AgentKVJob.objects.filter(id=old.id).update(
            created_at=timezone.now() - timedelta(days=40)
        )
        self._ran(status=JobStatus.COMPLETED, pages_total=1)

        assert self._used(since=timezone.now() - timedelta(days=30)) == 1
        assert self._used() == 7

    def test_multi_parent_row_not_counted(self):
        parent = self._job(
            status=JobStatus.RUNNING, extractor=MULTI_EXTRACTOR_NAME, pages_total=10
        )
        self._job(status=JobStatus.RUNNING, pages_total=10, parent_id=parent.id)

        assert self._used() == 10

    def test_a_completed_multi_parent_is_not_counted(self):
        parent = self._ran(
            status=JobStatus.COMPLETED,
            extractor=MULTI_EXTRACTOR_NAME,
            pages_total=10,
            pages_billable=10,
        )
        self._ran(status=JobStatus.COMPLETED, pages_total=10, parent_id=parent.id)

        assert self._used() == 10

    def test_follower_child_with_zero_billable_counts_its_reservation(self):
        # A follower reads the leader's OCR from the cache and reports 0 pages,
        # but its own model calls still ran on Unstract's keys.
        parent = self._ran(
            status=JobStatus.COMPLETED, extractor=MULTI_EXTRACTOR_NAME, pages_total=6
        )
        self._ran(
            status=JobStatus.COMPLETED,
            extractor=JobExtractor.KV,
            pages_total=6,
            pages_billable=6,
            parent_id=parent.id,
        )
        self._ran(
            status=JobStatus.COMPLETED,
            pages_total=6,
            pages_billable=0,
            parent_id=parent.id,
        )

        assert self._used() == 6 + 6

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


class TestMultiParentIsNeverBilled(_Rows):
    """A multi-extractor parent runs nothing: billing reads its children.

    Its roll-up sums the children's usage into the parent's own, so a
    ``pages_billable`` written there would count the document twice for any
    biller reading COMPLETED rows.
    """

    def _family(self):
        parent = self._job(
            status=JobStatus.RUNNING, extractor=MULTI_EXTRACTOR_NAME, pages_total=6
        )
        leader = self._job(
            status=JobStatus.RUNNING,
            extractor=JobExtractor.KV,
            pages_total=6,
            parent_id=parent.id,
        )
        follower = self._job(
            status=JobStatus.RUNNING,
            extractor=JobExtractor.TABLE,
            pages_total=6,
            parent_id=parent.id,
        )
        return parent, leader, follower

    @mock.patch.object(multi, "delete_input", return_value=False)
    @mock.patch.object(multi, "dispatch_terminal_webhook", return_value=False)
    def test_a_completed_multi_parent_has_no_pages_billable(self, _hook, _delete):
        parent, leader, follower = self._family()
        AgentKVJob.mark_terminal(
            leader.id, self.org.id, JobStatus.COMPLETED, usage_summary={"pages": 6}
        )
        # A follower reads the leader's OCR from the cache and reports 0.
        AgentKVJob.mark_terminal(
            follower.id, self.org.id, JobStatus.COMPLETED, usage_summary={"pages": 0}
        )

        assert multi.roll_up(parent.id, self.org.id) is True
        for job in (parent, leader, follower):
            job.refresh_from_db()

        assert parent.status == JobStatus.COMPLETED
        assert parent.usage_summary["pages"] == 6
        assert parent.pages_billable is None
        assert (leader.pages_billable, follower.pages_billable) == (6, 0)

    def test_mark_terminal_leaves_a_multi_parent_unbilled(self):
        parent, _, _ = self._family()

        AgentKVJob.mark_terminal(
            parent.id, self.org.id, JobStatus.COMPLETED, usage_summary={"pages": 6}
        )
        parent.refresh_from_db()

        assert parent.status == JobStatus.COMPLETED
        assert parent.pages_billable is None

    def test_attach_to_a_cancelled_multi_parent_leaves_it_unbilled(self):
        parent = self._job(
            status=JobStatus.CANCELLED, extractor=MULTI_EXTRACTOR_NAME, pages_total=6
        )

        attached = AgentKVJob.attach_result_to_cancelled(
            parent.id, self.org.id, result_ref=_RESULT, usage_summary={"pages": 6}
        )
        parent.refresh_from_db()

        assert attached is True
        assert parent.pages_billable is None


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
