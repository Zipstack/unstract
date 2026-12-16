"""SuperExtract usage on the dashboard (UN-4772).

DB-backed Django ``TestCase`` → auto-marked ``integration`` by ``backend/conftest.py``.
"""

import uuid
from datetime import UTC, datetime, timedelta
from io import StringIO
from unittest import mock

from account_usage.models import PageUsage
from account_v2.models import Organization
from agent_kv.models import AgentKVJob, AgentKVKey, JobStatus
from agent_kv.multi import children_of, summed_usage
from celery.exceptions import SoftTimeLimitExceeded
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.db import DatabaseError, connection
from django.db.models import Sum
from django.test import TestCase
from django.test.utils import CaptureQueriesContext, override_settings
from django.urls import resolve
from permissions.tests.base import CoOwnerOrgTestMixin
from rest_framework import serializers
from rest_framework.test import APIRequestFactory, force_authenticate
from utils.user_context import UserContext
from workflow_manager.file_execution.models import WorkflowFileExecution
from workflow_manager.workflow_v2.models.execution import WorkflowExecution
from workflow_manager.workflow_v2.models.workflow import Workflow

from dashboard_metrics import superextract, tasks
from dashboard_metrics.internal_views import AggregateMetricsAPIView
from dashboard_metrics.management.commands import backfill_metrics
from dashboard_metrics.models import (
    EventMetricsDaily,
    EventMetricsHourly,
    EventMetricsMonthly,
)
from dashboard_metrics.serializers import SuperExtractUsageSerializer
from dashboard_metrics.views import DashboardMetricsViewSet

# Mid-month and mid-hour, so a run's 24-hour window starts inside an hour.
NOW = datetime(2026, 11, 18, 12, 40, tzinfo=UTC)


def usage(pages: float, cost: float) -> dict:
    return {
        "pages": pages,
        "total_cost": cost,
        "input_tokens": 100,
        "output_tokens": 20,
    }


# Redis entries outlive a test run, and organization ids repeat between runs.
@override_settings(
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "superextract-tests",
        }
    }
)
class _Base(CoOwnerOrgTestMixin, TestCase):
    def setUp(self) -> None:
        cache.clear()
        redis = mock.patch(
            "dashboard_metrics.cache._get_redis_client", return_value=None
        )
        redis.start()
        self.addCleanup(redis.stop)
        self._seed_org()
        self.key = self._key("invoices")
        clock = mock.patch("django.utils.timezone.now", return_value=NOW)
        self.now = clock.start()
        self.addCleanup(clock.stop)

    def _key(self, name: str, org: Organization | None = None) -> AgentKVKey:
        return AgentKVKey.objects.create(name=name, organization=org or self.org)

    def _job(
        self,
        *,
        extractor: str = "kv",
        status: str = JobStatus.COMPLETED,
        summary: dict | None = None,
        at: datetime = NOW - timedelta(hours=2),
        **fields,
    ) -> AgentKVJob:
        fields.setdefault("organization", self.org)
        fields.setdefault("api_key", self.key)
        job = AgentKVJob.objects.create(
            extractor=extractor, status=status, usage_summary=summary, **fields
        )
        AgentKVJob.objects.filter(pk=job.pk).update(created_at=at)
        job.refresh_from_db()
        return job

    def _multi(self, *, kv: dict | None, table: dict | None, **fields) -> AgentKVJob:
        """A kv+table job and its runs; a run without a summary did not finish."""
        parent = self._job(extractor="multi", **fields)
        for extractor, summary in (("kv", kv), ("table", table)):
            self._job(
                extractor=extractor,
                status=JobStatus.COMPLETED if summary else parent.status,
                summary=summary,
                parent=parent,
                at=parent.created_at,
            )
        return parent

    def _aggregate(self, **kwargs) -> dict:
        result = tasks._run_aggregation(**kwargs)
        self.assertEqual(result["errors"], 0)
        return result

    def _request(self, action: str, **params):
        params.setdefault("refresh", "true")
        request = APIRequestFactory().get(f"/metrics/{action}/", params)
        force_authenticate(request, user=self.owner)
        return DashboardMetricsViewSet.as_view({"get": action})(request)

    def _get(self, action: str, **params):
        response = self._request(action, **params)
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def _stored(self, model) -> set[str]:
        return set(model.objects.values_list("metric_name", flat=True))

    def _usage(self, days: int = 30) -> dict:
        return self._get(
            "superextract",
            start_date=(NOW - timedelta(days=days)).isoformat(),
            end_date=NOW.isoformat(),
        )


class TotalsTests(_Base):
    def test_totals_match_the_usage_summaries_on_every_tier(self) -> None:
        jobs = [
            self._job(summary=usage(3, 0.10)),
            self._job(extractor="table", summary=usage(2, 0.25)),
            # The leader reports the document's pages; the follower reports none.
            self._multi(summary=usage(4, 0.5), kv=usage(4, 0.2), table=usage(0, 0.3)),
        ]
        self._aggregate()

        for days in (7, 30, 120):  # hourly, daily, monthly
            with self.subTest(days=days):
                totals = self._usage(days)["totals"]
                self.assertEqual(totals["jobs"], 3)
                self.assertEqual(totals["completed"], 3)
                self.assertEqual(
                    totals["pages"], sum(j.usage_summary["pages"] for j in jobs)
                )
                self.assertAlmostEqual(
                    totals["cost"], sum(j.usage_summary["total_cost"] for j in jobs)
                )

    def test_failed_and_cancelled_are_counted_apart_from_completed(self) -> None:
        self._job(summary=usage(1, 0.1))
        self._job(status=JobStatus.FAILED)
        self._job(status=JobStatus.FAILED)
        self._job(status=JobStatus.CANCELLED)
        # Not finished yet, so in no count.
        self._job(status=JobStatus.RUNNING)
        self._job(status=JobStatus.PENDING)
        self._aggregate()

        totals = self._usage()["totals"]
        self.assertEqual(
            {k: totals[k] for k in ("jobs", "completed", "failed", "cancelled")},
            {"jobs": 4, "completed": 1, "failed": 2, "cancelled": 1},
        )

    def test_a_cancelled_kv_table_job_counts_the_extractor_that_finished(self) -> None:
        self._multi(status=JobStatus.CANCELLED, kv=usage(5, 0.4), table=None)
        self._aggregate()

        totals = self._usage()["totals"]
        self.assertEqual((totals["jobs"], totals["pages"]), (1, 5))
        self.assertAlmostEqual(totals["cost"], 0.4)

    def test_a_cancelled_job_whose_table_run_finished_counts_the_document(self) -> None:
        """``kv`` read the document and was cancelled; ``table`` reports 0 pages."""
        job = self._multi(
            status=JobStatus.CANCELLED, kv=None, table=usage(0, 0.3), pages_total=4
        )
        AgentKVJob.objects.filter(parent=job).update(pages_total=4)
        self._aggregate()
        expected = summed_usage(children_of(job))
        totals = self._usage()["totals"]
        self.assertEqual(expected["pages"], 4)
        self.assertEqual(totals["pages"], expected["pages"])
        self.assertAlmostEqual(totals["cost"], expected["total_cost"])

    def test_a_cancelled_job_with_no_finished_run_counts_no_pages(self) -> None:
        job = self._multi(status=JobStatus.CANCELLED, kv=None, table=None, pages_total=4)
        AgentKVJob.objects.filter(parent=job).update(pages_total=4)
        self._aggregate()
        self.assertIsNone(summed_usage(children_of(job)))
        totals = self._usage()["totals"]
        self.assertEqual((totals["cancelled"], totals["pages"]), (1, 0))

    def test_only_pages_fall_back_to_the_document(self) -> None:
        job = self._multi(
            status=JobStatus.CANCELLED, kv=None, table=usage(0, 0), pages_total=4
        )
        AgentKVJob.objects.filter(parent=job).update(pages_total=4)
        self._aggregate()
        totals = self._usage()["totals"]
        self.assertEqual((totals["pages"], totals["cost"]), (4, 0))

    def test_the_overview_carries_the_same_totals(self) -> None:
        self._job(summary=usage(3, 0.5))
        self._job(status=JobStatus.FAILED, api_key=self._key("receipts"))
        self._aggregate()

        overview = self._get(
            "overview",
            start_date=(NOW - timedelta(days=30)).isoformat(),
            end_date=NOW.isoformat(),
        )
        self.assertEqual(
            {row["metric_name"]: row["total_value"] for row in overview["totals"]},
            {
                "superextract_jobs_completed": 1,
                "superextract_jobs_failed": 1,
                "superextract_pages": 3,
                "superextract_cost": 0.5,
            },
        )

    def test_existing_metrics_are_not_changed_by_superextract_jobs(self) -> None:
        """Its pages and cost reach those through page_usage and usage."""
        self._job(summary=usage(3, 0.5))
        self._aggregate()
        self.assertFalse(
            EventMetricsDaily.objects.filter(
                metric_name__in=["pages_processed", "llm_usage"]
            ).exists()
        )

    def test_the_row_count_is_the_jobs_behind_the_value(self) -> None:
        self._job(summary=usage(3, 0.5))
        self._job(summary=usage(3, 0.5))
        self._job(summary=usage(0, 0.3))
        self._job(status=JobStatus.FAILED)
        self._aggregate()
        self.assertEqual(
            dict(EventMetricsDaily.objects.values_list("metric_name", "metric_count")),
            {
                "superextract_jobs_completed": 3,
                "superextract_jobs_failed": 1,
                "superextract_pages": 2,
                "superextract_cost": 3,
            },
        )

    def test_the_reconcile_pass_recounts_the_whole_month(self) -> None:
        self._job(summary=usage(2, 0.2), at=NOW.replace(day=1))
        self._job(summary=usage(3, 0.3))
        self._aggregate()
        self.assertEqual(self._usage(120)["totals"]["pages"], 3)
        self._aggregate(source_window_days=tasks.DASHBOARD_RECONCILE_WINDOW_DAYS)
        for days in (30, 120):  # daily, monthly
            with self.subTest(days=days):
                self.assertEqual(self._usage(days)["totals"]["pages"], 5)

    def test_the_reconcile_pass_reaches_an_organization_gone_quiet(self) -> None:
        self._job(summary=usage(2, 0.2), at=NOW.replace(day=1))
        self._aggregate(source_window_days=tasks.DASHBOARD_RECONCILE_WINDOW_DAYS)
        self.assertEqual(self._usage(120)["totals"]["pages"], 2)

    def test_no_jobs_stores_nothing_and_returns_empty(self) -> None:
        self._aggregate()
        self.assertFalse(EventMetricsDaily.objects.exists())
        data = self._usage()
        self.assertEqual(data["totals"]["jobs"], 0)
        self.assertEqual(
            (data["by_extractor"], data["by_api_key"], data["daily_trend"]), ([], [], [])
        )


class BreakdownTests(_Base):
    def test_by_extractor_and_by_key(self) -> None:
        other = self._key("receipts")
        self._job(summary=usage(1, 0.1))
        self._job(summary=usage(2, 0.2), api_key=other)
        self._job(extractor="table", status=JobStatus.FAILED)
        self._multi(summary=usage(7, 0.7), kv=usage(7, 0.3), table=usage(0, 0.4))
        self._aggregate()

        data = self._usage()
        self.assertEqual(
            {r["extractor"]: (r["jobs"], r["pages"]) for r in data["by_extractor"]},
            {"kv": (2, 3), "table": (1, 0), "multi": (1, 7)},
        )
        self.assertEqual(
            [(r["api_key_name"], r["jobs"], r["pages"]) for r in data["by_api_key"]],
            [("invoices", 3, 8), ("receipts", 1, 2)],
        )

    def test_trend_has_one_point_per_day(self) -> None:
        self._job(summary=usage(1, 0.1), at=NOW - timedelta(days=1))
        self._job(summary=usage(2, 0.2))
        self._job(status=JobStatus.FAILED)
        self._aggregate()

        hours = {
            "start_date": (NOW - timedelta(hours=23)).isoformat(),
            "end_date": NOW.isoformat(),
        }
        for trend, expected in (
            (
                self._usage()["daily_trend"],
                [("2026-11-17", 1, 0, 1), ("2026-11-18", 1, 1, 2)],
            ),
            (
                self._get("superextract", **hours)["daily_trend"],
                [("2026-11-18", 1, 1, 2)],
            ),
        ):
            self.assertEqual(
                [(p["date"], p["completed"], p["failed"], p["pages"]) for p in trend],
                expected,
            )


class RangeTests(_Base):
    def test_a_short_range_past_the_hourly_retention_reads_daily(self) -> None:
        self._job(summary=usage(2, 0.2), at=NOW - timedelta(days=33))
        call_command("backfill_metrics", days=62, skip_hourly=True)
        for start, end in ((35, 31), (34, 28)):
            with self.subTest(start=start, end=end):
                data = self._get(
                    "superextract",
                    start_date=(NOW - timedelta(days=start)).isoformat(),
                    end_date=(NOW - timedelta(days=end)).isoformat(),
                )
                self.assertEqual(
                    (data["source"], data["totals"]["pages"]), ("daily", 2)
                )

    def test_a_tag_filter_does_not_reach_other_queries(self) -> None:
        self._job(summary=usage(2, 0.2))
        self._job(extractor="table", summary=usage(3, 0.3))
        self._aggregate()
        params = {
            "start_date": (NOW - timedelta(days=2)).isoformat(),
            "end_date": NOW.isoformat(),
        }
        tag = superextract.make_tag("kv", self.key.id)

        def pages(action: str, **filters) -> float:
            params["metric_name"] = "superextract_pages"
            data = self._get(action, **params, **filters)
            if action == "summary":
                return sum(row["total_value"] for row in data["summary"])
            return sum(p["value"] for s in data["series"] for p in s["data"])

        for action in ("summary", "series"):
            with self.subTest(action=action):
                self.assertEqual(pages(action, tag=tag), 2)
                self.assertEqual(pages(action, project="other"), 0)
                self.assertEqual(pages(action), 5)
                self.assertEqual(pages(action, tag=tag), 2)
                self.assertEqual(pages(action, project="other"), 0)

    def test_a_filter_keeps_the_first_partial_hour(self) -> None:
        self._job(summary=usage(2, 0.2), at=NOW - timedelta(hours=5))
        self._aggregate()
        params = {
            # The job's hour bucket starts before the range does.
            "start_date": (NOW - timedelta(hours=5, minutes=5)).isoformat(),
            "end_date": NOW.isoformat(),
            "metric_name": "superextract_pages",
        }
        tag = superextract.make_tag("kv", self.key.id)
        for filters in ({}, {"tag": tag}, {"project": "default"}):
            with self.subTest(filters=filters):
                summary = self._get("summary", **params, **filters)["summary"]
                self.assertEqual([row["total_value"] for row in summary], [2])
        self.assertEqual(self._get("superextract", **params)["totals"]["pages"], 2)
        totals = self._get("overview", **params)["totals"]
        self.assertIn(
            ("superextract_pages", 2),
            [(row["metric_name"], row["total_value"]) for row in totals],
        )

    def test_a_day_starting_mid_utc_hour_keeps_its_first_jobs(self) -> None:
        self._job(summary=usage(2, 0.2), at=datetime(2026, 11, 16, 18, 40, tzinfo=UTC))
        call_command("backfill_metrics", days=3)
        params = {"start_date": "2026-11-17T00:00:00+05:30", "end_date": NOW.isoformat()}
        data = self._get("superextract", **params)
        self.assertEqual((data["source"], data["totals"]["pages"]), ("hourly", 2))

    def test_a_reversed_range_is_refused(self) -> None:
        response = self._request(
            "superextract",
            start_date=NOW.isoformat(),
            end_date=(NOW - timedelta(days=1)).isoformat(),
        )
        self.assertEqual(response.status_code, 400)

    def test_its_cached_reply_is_not_the_overviews(self) -> None:
        self._job(summary=usage(2, 0.2))
        self._aggregate()
        dates = {
            "start_date": (NOW - timedelta(days=30)).isoformat(),
            "end_date": NOW.isoformat(),
        }
        self._get("overview", **dates)
        reply = self._get("superextract", refresh="false", **dates)
        self.assertEqual(reply["totals"]["pages"], 2)

    def test_the_reply_matches_its_schema(self) -> None:
        self._job(summary=usage(2, 0.2))
        self._aggregate()
        data = self._usage()

        def check(serializer, value) -> None:
            if isinstance(serializer, serializers.ListSerializer):
                self.assertTrue(value)
                serializer, value = serializer.child, value[0]
            self.assertEqual(set(value), set(serializer.fields))
            for name, field in serializer.fields.items():
                if isinstance(field, serializers.BaseSerializer):
                    check(field, value[name])

        check(SuperExtractUsageSerializer(), data)

    def test_a_malformed_date_is_refused(self) -> None:
        for name in ("start_date", "end_date"):
            with self.subTest(name=name):
                # What an unencoded "+" in the offset arrives as.
                params = {name: "2026-11-01T00:00:00 05:30"}
                response = self._request("superextract", **params)
                self.assertEqual(response.status_code, 400)

    def test_the_route_resolves(self) -> None:
        match = resolve("/superextract/", urlconf="dashboard_metrics.urls")
        self.assertEqual(match.url_name, "metrics-superextract")


class OrganizationIsolationTests(_Base):
    def test_another_organizations_jobs_are_never_included(self) -> None:
        other = Organization.objects.create(
            name="org-b", display_name="Org B", organization_id="org-b"
        )
        theirs = self._key("theirs", org=other)
        self._job(summary=usage(1, 0.1))
        self._job(summary=usage(50, 5), organization=other, api_key=theirs)
        self._aggregate()

        data = self._usage()
        self.assertEqual((data["totals"]["jobs"], data["totals"]["pages"]), (1, 1))
        self.assertEqual([r["api_key_name"] for r in data["by_api_key"]], ["invoices"])
        self.assertEqual(len(self._get("recent_activity")["activity"]), 1)

        UserContext.set_organization_identifier(other.organization_id)
        self.assertEqual(self._usage()["totals"]["pages"], 50)


class RecountTests(_Base):
    """Every run recounts its window, so a repeat must never add to a total."""

    def test_deleting_a_key_moves_its_jobs_and_counts_them_once(self) -> None:
        # One job inside every run's window and one only the stored rows still hold.
        self._job(summary=usage(2, 0.2))
        self._job(summary=usage(3, 0.3), at=NOW - timedelta(days=6))
        self._aggregate(source_window_days=7)
        self.key.delete()
        self._aggregate()

        for days in (7, 30, 120):
            with self.subTest(days=days):
                data = self._usage(days)
                self.assertEqual(data["totals"]["pages"], 2 if days == 7 else 5)
                self.assertEqual(
                    [(r["api_key_id"], r["api_key_name"]) for r in data["by_api_key"]],
                    [(None, None)],
                )

    def test_an_hour_leaving_the_window_keeps_its_count(self) -> None:
        # 24 hours before NOW is 12:40; this job shares that hour bucket.
        self._job(summary=usage(2, 0.2), at=NOW - timedelta(hours=24, minutes=30))
        self._job(summary=usage(1, 0.1), at=NOW - timedelta(hours=24, minutes=-5))
        self._aggregate()
        total = EventMetricsHourly.objects.filter(
            metric_name="superextract_pages"
        ).aggregate(total=Sum("metric_value"))["total"]
        self.assertEqual(total, 3)

    def test_a_result_attached_after_a_cancel_is_picked_up(self) -> None:
        job = self._job(status=JobStatus.CANCELLED)
        self._aggregate()
        AgentKVJob.attach_result_to_cancelled(
            job.id, self.org.id, result_ref="r", usage_summary=usage(4, 0.4)
        )
        self._aggregate()
        totals = self._usage()["totals"]
        self.assertEqual((totals["cancelled"], totals["pages"]), (1, 4))

    def test_each_scheduled_tier_writes_its_own_tables(self) -> None:
        self._job(summary=usage(1, 0.1))
        tables = (EventMetricsHourly, EventMetricsDaily, EventMetricsMonthly)
        for tier, written in (
            ("hourly", (True, False, False)),
            ("daily_monthly", (False, True, True)),
        ):
            with self.subTest(tier=tier):
                for model in tables:
                    model.objects.all().delete()
                result = self._aggregate(tier=tier)
                self.assertEqual(
                    tuple("superextract_pages" in self._stored(m) for m in tables),
                    written,
                )
                self.assertEqual(
                    tuple(
                        result[t]["upserted"] > 0 for t in ("hourly", "daily", "monthly")
                    ),
                    written,
                )

    def test_one_organizations_failure_is_reported_not_raised(self) -> None:
        self._job(summary=usage(1, 0.1))
        with mock.patch.object(superextract, "collect", side_effect=DatabaseError):
            result = tasks._run_aggregation()
        self.assertEqual(result["errors"], 1)
        self.assertEqual(result["organizations_processed"], 1)

    def test_the_soft_time_limit_stops_the_run(self) -> None:
        self._job(summary=usage(1, 0.1))
        with (
            mock.patch.object(superextract, "collect", side_effect=SoftTimeLimitExceeded),
            self.assertRaises(SoftTimeLimitExceeded),
        ):
            tasks._run_aggregation()

    def test_a_value_that_is_not_a_number_counts_as_missing(self) -> None:
        self._job(summary={"pages": "many", "total_cost": True, "input_tokens": []})
        self._job(summary=usage(2, 0.2))
        self._aggregate()
        totals = self._usage()["totals"]
        self.assertEqual((totals["jobs"], totals["pages"]), (2, 2))
        self.assertAlmostEqual(totals["cost"], 0.2)
        rows = self._get("recent_activity")["activity"]
        self.assertEqual(sorted(r["total_tokens"] for r in rows), [0, 120])

    def test_a_run_counts_jobs_created_since_it_started(self) -> None:
        """Else a slow run undoes the totals of one that finished meanwhile."""
        self._job(summary=usage(1, 0.1))
        self._job(summary=usage(2, 0.2), at=NOW + timedelta(minutes=10))

        def slow(*args, **kwargs):
            self.now.return_value = NOW + timedelta(minutes=15)
            return {}, {}, 0

        with mock.patch.object(tasks, "_collect_org_metrics", side_effect=slow):
            self._aggregate()
        self.assertEqual(self._usage()["totals"]["pages"], 3)

    def test_the_lock_is_the_first_thing_in_the_transaction(self) -> None:
        with CaptureQueriesContext(connection) as queries:
            tasks.aggregate_superextract(
                str(self.org.id), hourly_start=NOW, daily_start=NOW
            )
        first, second = (q["sql"] for q in queries.captured_queries[:2])
        self.assertTrue(first.startswith("SAVEPOINT"), first)
        self.assertIn("pg_advisory_xact_lock", second)

    def test_the_lock_is_released_per_organization_under_atomic_requests(self) -> None:
        view = AggregateMetricsAPIView.as_view()
        self.assertIn("default", view._non_atomic_requests)

    def test_the_end_time_is_read_after_waiting_for_the_lock(self) -> None:
        self._job(summary=usage(2, 0.2), at=NOW + timedelta(minutes=10))

        def wait(org_id):
            self.now.return_value = NOW + timedelta(minutes=15)

        with mock.patch.object(superextract, "lock_rows", side_effect=wait):
            tasks.aggregate_superextract(
                str(self.org.id), hourly_start=NOW, daily_start=NOW
            )
        self.assertEqual(self._usage()["totals"]["pages"], 2)


class MonthlyOwnershipTests(_Base):
    """Only ``aggregate_superextract`` writes these metrics' monthly rows."""

    MONTH = datetime(2026, 10, 1, tzinfo=UTC).date()

    def _row(self, model, value: float, **fields):
        fields.setdefault("organization", self.org)
        fields.setdefault("metric_name", "superextract_cost")
        return model._base_manager.create(
            metric_type="histogram",
            metric_value=value,
            metric_count=1,
            project="default",
            tag=superextract.make_tag("kv", self.key.id),
            **fields,
        )

    def test_the_rollup_leaves_them_alone(self) -> None:
        self._row(EventMetricsDaily, 1, date=self.MONTH)
        stored = self._row(EventMetricsMonthly, 2, month=self.MONTH)
        result = self._aggregate()
        self.assertNotIn("needs_daily_repair", result["monthly"])
        stored.delete()
        self._aggregate()
        self.assertFalse(EventMetricsMonthly.objects.exists())

    def test_they_do_not_hide_a_missing_day(self) -> None:
        """A backfill stores them for days it stores no other metric for."""
        for day in range(1, 18):
            self._row(
                EventMetricsDaily,
                1,
                date=NOW.date().replace(day=day),
                metric_name="superextract_cost" if day == 5 else "llm_usage",
            )
        self.assertEqual(
            tasks._months_missing_days(NOW.date().replace(day=1)),
            ["2026-11 (16/17 days)"],
        )

    def test_the_backfill_of_other_metrics_leaves_them_alone(self) -> None:
        self._row(EventMetricsDaily, 4, date=self.MONTH)
        key = (str(self.org.id), self.MONTH.isoformat(), "llm_usage", "default", "")
        self.assertEqual(
            backfill_metrics.Command._monthly_from_daily(str(self.org.id), {key: {}}), {}
        )

    def test_a_rebuild_keeps_other_metrics_and_organizations(self) -> None:
        other = Organization.objects.create(
            name="org-b", display_name="Org B", organization_id="org-b"
        )
        monthly = EventMetricsMonthly._base_manager
        docs = {"metric_name": "documents_processed"}
        theirs = self._row(EventMetricsMonthly, 9, month=self.MONTH, organization=other)
        ours = self._row(EventMetricsMonthly, 7, month=self.MONTH, **docs)
        self._row(EventMetricsDaily, 4, date=self.MONTH, **docs)

        self._job(summary=usage(2, 0.2), at=NOW - timedelta(days=40))
        call_command(
            "backfill_metrics", org_id=str(self.org.id), days=62, skip_monthly=True
        )

        self.assertEqual(monthly.get(pk=theirs.pk).metric_value, 9)
        self.assertEqual(monthly.get(pk=ours.pk).metric_value, 7)
        self.assertEqual(
            set(
                monthly.filter(organization=self.org).values_list(
                    "metric_name", flat=True
                )
            ),
            {
                "documents_processed",
                "superextract_jobs_completed",
                "superextract_pages",
                "superextract_cost",
            },
        )


class BackfillTests(_Base):
    def test_backfill_fills_every_tier_and_can_be_repeated(self) -> None:
        self._job(summary=usage(2, 0.2), at=NOW - timedelta(days=40))
        self._job(summary=usage(3, 0.3))
        for _ in range(2):
            call_command("backfill_metrics", days=62)
        for model in (EventMetricsHourly, EventMetricsDaily, EventMetricsMonthly):
            with self.subTest(model=model.__name__):
                total = model.objects.filter(metric_name="superextract_pages").aggregate(
                    total=Sum("metric_value")
                )["total"]
                self.assertEqual(total, 5)

    def test_backfill_after_a_key_is_deleted_does_not_count_twice(self) -> None:
        self._job(summary=usage(2, 0.2), at=NOW - timedelta(days=40))
        call_command("backfill_metrics", days=62)
        self.key.delete()
        call_command("backfill_metrics", days=62, skip_hourly=True, skip_monthly=True)
        self.assertEqual(self._usage(60)["totals"]["pages"], 2)
        self.assertEqual(self._usage(120)["totals"]["pages"], 2)

    def test_dry_run_and_skip_flags_write_nothing(self) -> None:
        self._job(summary=usage(2, 0.2))
        call_command("backfill_metrics", days=5, dry_run=True)
        self.assertFalse(EventMetricsDaily.objects.exists())
        call_command("backfill_metrics", days=5, skip_hourly=True)
        self.assertFalse(EventMetricsHourly.objects.exists())
        self.assertTrue(EventMetricsDaily.objects.exists())
        EventMetricsDaily.objects.all().delete()
        EventMetricsMonthly.objects.all().delete()
        call_command("backfill_metrics", days=5, skip_daily=True)
        self.assertTrue(EventMetricsHourly.objects.exists())
        self.assertFalse(EventMetricsDaily.objects.exists())
        self.assertFalse(EventMetricsMonthly.objects.exists())

    def test_a_range_inside_a_month_recounts_the_whole_month(self) -> None:
        for day in (2, 15, 31):
            self._job(summary=usage(1, 0.1), at=datetime(2026, 10, day, 9, tzinfo=UTC))
        for window in (
            {"days": 36},  # From 13 October.
            {"start_date": "2026-10-10", "end_date": "2026-10-20"},
        ):
            with self.subTest(**window):
                EventMetricsDaily.objects.all().delete()
                EventMetricsMonthly.objects.all().delete()
                call_command(
                    "backfill_metrics", skip_hourly=True, skip_monthly=True, **window
                )
                self.assertEqual(self._usage(120)["totals"]["pages"], 3)

    def test_a_past_range_keeps_the_rows_after_it(self) -> None:
        self._job(summary=usage(2, 0.2))
        self._job(summary=usage(1, 0.1), at=datetime(2026, 10, 10, 9, tzinfo=UTC))
        self._job(summary=usage(1, 0.1), at=datetime(2026, 10, 20, 9, tzinfo=UTC))
        call_command("backfill_metrics", days=62)
        # Wrong on purpose: an hourly recount past the range would correct it.
        later = EventMetricsHourly.objects.filter(
            metric_name="superextract_pages", timestamp__date="2026-10-20"
        )
        later.update(metric_value=9)
        call_command(
            "backfill_metrics",
            start_date="2026-10-09",
            end_date="2026-10-12",
            skip_monthly=True,
        )
        self.assertEqual(later.get().metric_value, 9)
        for days, pages in ((7, 2), (60, 4), (120, 4)):
            with self.subTest(days=days):
                self.assertEqual(self._usage(days)["totals"]["pages"], pages)

    def test_superextract_only_runs_nothing_else(self) -> None:
        Organization.objects.create(
            name="org-b", display_name="Org B", organization_id="org-b"
        )
        # Before the start date: its month is recounted in full.
        self._job(summary=usage(2, 0.2), at=datetime(2026, 10, 1, 9, tzinfo=UTC))
        recount = mock.patch.object(
            backfill_metrics,
            "aggregate_superextract",
            side_effect=tasks.aggregate_superextract,
        )
        with (
            mock.patch.object(backfill_metrics.Command, "_collect_metrics") as others,
            recount as recounted,
        ):
            options = {"start_date": "2026-10-09", "superextract_only": True}
            call_command("backfill_metrics", dry_run=True, **options)
            recounted.assert_not_called()
            call_command("backfill_metrics", **options)
        others.assert_not_called()
        self.assertEqual(
            {call.args[0] for call in recounted.call_args_list}, {str(self.org.id)}
        )
        self.assertEqual(self._usage(60)["totals"]["pages"], 2)
        self.assertEqual(self._usage(120)["totals"]["pages"], 2)

    def test_skipping_daily_warns_of_a_frozen_rollup_only_for_other_metrics(self) -> None:
        for only, warned in ((True, False), (False, True)):
            with self.subTest(superextract_only=only):
                out = StringIO()
                call_command(
                    "backfill_metrics",
                    days=5,
                    skip_daily=True,
                    superextract_only=only,
                    stdout=out,
                )
                self.assertEqual("will freeze" in out.getvalue(), warned)

    def test_flags_that_leave_nothing_to_do_are_refused(self) -> None:
        with self.assertRaisesMessage(CommandError, "Nothing to do"):
            call_command(
                "backfill_metrics",
                superextract_only=True,
                skip_hourly=True,
                skip_daily=True,
            )

    def test_backfill_counts_jobs_created_since_it_started(self) -> None:
        self._job(summary=usage(1, 0.1))
        self._job(summary=usage(2, 0.2), at=NOW + timedelta(minutes=10))

        def slow(*args, **kwargs):
            self.now.return_value = NOW + timedelta(minutes=15)
            return {}, {}, {}, 0

        with mock.patch.object(
            backfill_metrics.Command, "_collect_metrics", side_effect=slow
        ):
            call_command("backfill_metrics", days=5)
        for days in (7, 30):  # hourly, daily
            with self.subTest(days=days):
                self.assertEqual(self._usage(days)["totals"]["pages"], 3)

    def test_a_failure_keeps_the_organizations_other_metrics(self) -> None:
        PageUsage.objects.create(
            organization_id=self.org.organization_id,
            file_name="doc.pdf",
            file_type="application/pdf",
            run_id="run-1",
            pages_processed=10,
            file_size=1,
        )
        with (
            mock.patch.object(superextract, "collect", side_effect=DatabaseError),
            self.assertRaises(CommandError),
        ):
            call_command("backfill_metrics", days=5)
        self.assertEqual(
            EventMetricsMonthly.objects.get(metric_name="pages_processed").metric_value,
            10,
        )


class RecentActivityTests(_Base):
    def _file(self, hours_ago: int) -> WorkflowFileExecution:
        execution = WorkflowExecution.objects.create(
            workflow=Workflow.objects.create(
                workflow_name=uuid.uuid4().hex[:6], organization=self.org
            ),
            status="COMPLETED",
        )
        row = WorkflowFileExecution.objects.create(
            workflow_execution=execution, file_name="wf.pdf", status="COMPLETED"
        )
        WorkflowFileExecution.objects.filter(pk=row.pk).update(
            created_at=NOW - timedelta(hours=hours_ago)
        )
        return row

    def test_jobs_are_merged_by_time_and_limited(self) -> None:
        old_file, new_file = self._file(5), self._file(1)
        done = self._job(
            summary=usage(1, 0.25),
            input_name="invoice.pdf",
            dispatched_at=NOW - timedelta(minutes=10),
            completed_at=NOW - timedelta(minutes=9),
        )
        running = self._multi(
            status=JobStatus.RUNNING, kv=None, table=None, at=NOW - timedelta(hours=3)
        )

        rows = self._get("recent_activity")["activity"]
        self.assertEqual(
            [r["id"] for r in rows],
            [str(j.pk) for j in (new_file, done, running, old_file)],
        )
        self.assertEqual(
            rows[1],
            {
                "id": str(done.pk),
                "execution_id": str(done.pk),
                "type": "superextract",
                "file_name": "invoice.pdf",
                "status": "COMPLETED",
                "workflow_name": "",
                "created_at": done.created_at.isoformat(),
                "execution_time": 60.0,
                "extractor": "kv",
                "total_tokens": 120,
                "cost": 0.25,
            },
        )
        self.assertEqual(rows[2]["status"], "RUNNING")
        self.assertEqual(rows[2]["file_name"], f"Job {running.pk}")

        for gone in (
            {"files_purged": True},
            {"files_purged": False, "expires_at": NOW - timedelta(minutes=1)},
        ):
            with self.subTest(fields=sorted(gone)):
                AgentKVJob.objects.filter(pk=done.pk).update(**gone)
                row = self._get("recent_activity")["activity"][1]
                self.assertEqual(row["file_name"], f"Job {done.pk}")

        # Cancelled midway: the parent has no summary, its finished run does.
        self._multi(status=JobStatus.CANCELLED, kv=usage(5, 0.4), table=None, at=NOW)
        latest = self._get("recent_activity", limit=1)["activity"][0]
        self.assertEqual((latest["total_tokens"], latest["cost"]), (120, 0.4))
        AgentKVJob.objects.filter(status=JobStatus.CANCELLED).update(
            created_at=NOW - timedelta(days=9)
        )

        limited = self._get("recent_activity", limit=2)["activity"]
        self.assertEqual([r["id"] for r in limited], [str(new_file.pk), str(done.pk)])
