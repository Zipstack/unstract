"""Page totals above the deployment table (``page-totals/``).

DB-backed Django ``TestCase`` → auto-marked ``integration`` by ``backend/conftest.py``.
"""

import uuid
from datetime import UTC, datetime, timedelta, timezone
from unittest import mock

from account_usage.models import PageUsage
from account_v2.models import Organization
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from django.test.utils import override_settings
from django.urls import resolve
from permissions.tests.base import CoOwnerOrgTestMixin
from rest_framework.test import APIRequestFactory, force_authenticate
from utils.user_context import UserContext
from workflow_manager.file_execution.models import WorkflowFileExecution
from workflow_manager.workflow_v2.enums import ExecutionStatus
from workflow_manager.workflow_v2.models.execution import WorkflowExecution
from workflow_manager.workflow_v2.models.workflow import Workflow

from dashboard_metrics.views import DashboardMetricsViewSet

NOW = datetime(2026, 11, 18, 12, 40, tzinfo=UTC)


@override_settings(
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "page-totals-tests",
        }
    }
)
class PageTotalsTests(CoOwnerOrgTestMixin, TestCase):
    def setUp(self) -> None:
        cache.clear()
        for patch in (
            mock.patch("dashboard_metrics.cache._get_redis_client", return_value=None),
            mock.patch("django.utils.timezone.now", return_value=NOW),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self._seed_org()

    def _pages(self, pages: int, at: datetime, run_id: str, org=None) -> None:
        row = PageUsage.objects.create(
            organization_id=(org or self.org).organization_id,
            file_name="a.pdf",
            file_type="application/pdf",
            run_id=run_id,
            pages_processed=pages,
            file_size=1,
        )
        PageUsage.objects.filter(pk=row.pk).update(created_at=at)

    def _file_execution(self) -> WorkflowFileExecution:
        workflow = Workflow.objects.create(
            workflow_name=f"wf-{uuid.uuid4().hex[:6]}",
            organization=self.org,
            created_by=self.owner,
        )
        return WorkflowFileExecution.objects.create(
            workflow_execution=WorkflowExecution.objects.create(
                workflow=workflow, status=ExecutionStatus.COMPLETED.value
            ),
            file_name="a.pdf",
            status=ExecutionStatus.COMPLETED.value,
        )

    def _get(self, action: str, start: datetime, end: datetime = NOW, **params) -> dict:
        request = APIRequestFactory().get(
            f"/metrics/{action}/",
            {"start_date": start.isoformat(), "end_date": end.isoformat(), **params},
        )
        force_authenticate(request, user=self.owner)
        response = DashboardMetricsViewSet.as_view({"get": action})(request)
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def _split(self, *args, **params) -> tuple[int, int, int]:
        data = self._get("page_totals", *args, **params)
        return data["total"], data["deployments"], data["other"]

    def test_splits_runs_from_prompt_studio(self) -> None:
        run = self._file_execution()
        at = NOW - timedelta(days=2)
        self._pages(10, at, str(run.pk))
        self._pages(5, at, str(run.pk))  # Extracted twice, counted twice
        self._pages(3, at, str(uuid.uuid4()))
        self._pages(2, at, "")  # Not a UUID: must not fail the cast
        self._pages(1, at, "tool:not-a-uuid")

        self.assertEqual(self._split(NOW - timedelta(days=30)), (21, 15, 6))

    def test_a_deleted_run_moves_to_other(self) -> None:
        run = self._file_execution()
        self._pages(10, NOW - timedelta(days=2), str(run.pk))
        run.workflow_execution.workflow.delete()

        self.assertEqual(self._split(NOW - timedelta(days=30)), (10, 0, 10))

    def test_no_pages(self) -> None:
        self.assertEqual(self._split(NOW - timedelta(days=30)), (0, 0, 0))

    def test_other_organizations_are_left_out(self) -> None:
        other = Organization.objects.create(
            name="other", display_name="other", organization_id="org_other_pages"
        )
        self._pages(9, NOW - timedelta(days=2), str(uuid.uuid4()), org=other)

        self.assertEqual(self._split(NOW - timedelta(days=30)), (0, 0, 0))

    def test_total_matches_the_overview(self) -> None:
        """Whole days or hours, on both sides of each edge the overview cuts at."""
        for day in (0, 1, 3, 6, 7, 8, 29, 30, 31):
            for hour, minute in ((0, 5), (7, 10), (12, 5), (12, 39), (23, 50)):
                at = (NOW - timedelta(days=day)).replace(hour=hour, minute=minute)
                if at <= NOW:
                    # Distinct sizes, so one wrong row cannot hide another
                    self._pages(day * 100 + hour + 1, at, str(uuid.uuid4()))
        call_command("backfill_metrics", days=62)

        manila = timezone(timedelta(hours=8))
        ranges = {
            "30 days": (NOW - timedelta(days=30), NOW),
            "7 days, hourly": (NOW - timedelta(days=7), NOW),
            "1 day, hourly": (NOW - timedelta(days=1), NOW),
            "30 days, UTC+8": (
                (NOW - timedelta(days=30)).astimezone(manila),
                NOW.astimezone(manila),
            ),
            "picked days, UTC+8": (
                datetime(2026, 10, 20, tzinfo=manila),
                datetime(2026, 11, 12, 23, 59, 59, tzinfo=manila),
            ),
        }
        for name, (start, end) in ranges.items():
            with self.subTest(name):
                totals = {
                    t["metric_name"]: t["total_value"]
                    for t in self._get("overview", start, end)["totals"]
                }
                self.assertGreater(totals["pages_processed"], 0)
                self.assertEqual(
                    self._split(start, end)[0], totals["pages_processed"]
                )

    def test_a_long_range_is_cut_to_its_last_30_days(self) -> None:
        self._pages(4, NOW - timedelta(days=30), str(uuid.uuid4()))
        self._pages(8, NOW - timedelta(days=31), str(uuid.uuid4()))

        self.assertEqual(self._split(NOW - timedelta(days=200)), (4, 0, 4))

    def test_a_reload_reuses_the_totals_until_a_refresh(self) -> None:
        """The dashboard's range ends at the minute it was opened."""
        later = NOW + timedelta(minutes=1)
        for days in (30, 1):  # Whole days, then whole hours
            with self.subTest(days=days):
                start, reloaded = (at - timedelta(days=days) for at in (NOW, later))
                before = self._split(start)[0]
                self._pages(3, NOW - timedelta(hours=2), str(uuid.uuid4()))

                self.assertEqual(self._split(reloaded, later)[0], before)
                self.assertEqual(
                    self._split(reloaded, later, refresh="true")[0], before + 3
                )
                self.assertEqual(self._split(start)[0], before + 3)

    def test_ranges_and_organizations_do_not_share_totals(self) -> None:
        self._pages(4, NOW - timedelta(days=20), str(uuid.uuid4()))
        self.assertEqual(self._split(NOW - timedelta(days=30))[0], 4)
        self.assertEqual(self._split(NOW - timedelta(days=10))[0], 0)

        other = Organization.objects.create(
            name="other", display_name="other", organization_id="org_other_pages"
        )
        UserContext.set_organization_identifier(other.organization_id)
        self.addCleanup(
            UserContext.set_organization_identifier, self.org.organization_id
        )
        self.assertEqual(self._split(NOW - timedelta(days=30))[0], 0)

    def test_route(self) -> None:
        match = resolve("/page-totals/", urlconf="dashboard_metrics.urls")
        self.assertEqual(match.url_name, "metrics-page-totals")
