"""Usage by deployment (``workflow-token-usage/``), grouped in SQL (UN-4563).

* Totals per deployment for each deployment type: runs, completed and failed
  runs, first and last run, LLM tokens, cost and calls, and pages.
* No run id is loaded into Python or sent back in a query.
* The range is trimmed to 30 days unless the caller asks for up to 90 with
  ``max_range_days``.

DB-backed Django ``TestCase`` → auto-marked ``integration`` by ``backend/conftest.py``.
"""

import uuid
from datetime import UTC, datetime, timedelta

from account_usage.models import PageUsage
from account_v2.models import Organization
from django.db import connection
from django.test import SimpleTestCase, TestCase
from django.test.utils import CaptureQueriesContext
from usage_v2.models import Usage, UsageType
from workflow_manager.execution.enum import ExecutionEntity
from workflow_manager.file_execution.models import WorkflowFileExecution
from workflow_manager.workflow_v2.enums import ExecutionStatus
from workflow_manager.workflow_v2.models.execution import WorkflowExecution

from dashboard_metrics.serializers import DeploymentUsageQuerySerializer
from dashboard_metrics.services import MetricsQueryService
from dashboard_metrics.tests.test_attention_attribution import _Seed

COMPLETED = ExecutionStatus.COMPLETED.value
ERROR = ExecutionStatus.ERROR.value
STOPPED = ExecutionStatus.STOPPED.value


class _UsageSeed(_Seed):
    def _llm(self, execution, tokens: int, cost: float, hours_ago: float = 1, **kw):
        usage = Usage.objects.create(
            organization=self.org,
            execution_id=str(execution.pk),
            adapter_instance_id=str(uuid.uuid4()),
            usage_type=kw.pop("usage_type", UsageType.LLM),
            model_name="gpt-4o-mini",
            embedding_tokens=0,
            prompt_tokens=tokens,
            completion_tokens=0,
            total_tokens=tokens,
            cost_in_dollars=cost,
        )
        Usage.objects.filter(pk=usage.pk).update(
            created_at=self.now - timedelta(hours=hours_ago)
        )

    def _pages(self, execution, pages: int, hours_ago: float | None = None) -> None:
        file_execution = WorkflowFileExecution.objects.create(
            workflow_execution=execution,
            file_name=f"{uuid.uuid4().hex[:6]}.pdf",
            status=COMPLETED,
        )
        PageUsage.objects.create(
            organization_id=self.org.organization_id,
            file_name=file_execution.file_name,
            file_type="application/pdf",
            run_id=str(file_execution.pk),
            pages_processed=pages,
            file_size=1024,
        )
        if hours_ago is not None:
            PageUsage.objects.filter(run_id=str(file_execution.pk)).update(
                created_at=self.now - timedelta(hours=hours_ago)
            )

    def _usage(self, deployment_type: str, days: int = 2):
        return MetricsQueryService.get_deployment_usage(
            deployment_type, self.now - timedelta(days=days), self.now
        )


class DeploymentUsageTotalsTests(_UsageSeed, TestCase):
    def test_api_totals_per_deployment(self) -> None:
        busy = self._deployment("Invoices API")
        quiet = self._deployment("Receipts API")
        self._deployment("Never ran")

        first = self._run(busy, COMPLETED, 30)
        second = self._run(busy, ERROR, 5)
        third = self._run(busy, STOPPED, 3)
        self._llm(first, 100, 0.5)
        self._llm(first, 50, 0.25)
        self._llm(second, 10, 0.125)
        # Embedding calls and calls outside the range are not counted.
        self._llm(second, 999, 9.0, usage_type=UsageType.EMBEDDING)
        self._llm(third, 999, 9.0, hours_ago=24 * 5)
        self._pages(first, 3)
        self._pages(first, 4)
        self._pages(third, 2)
        # A run before the range counts nowhere, nor do its calls and pages.
        old = self._run(busy, COMPLETED, 24 * 5)
        self._llm(old, 999, 9.0)
        self._pages(old, 99)

        quiet_run = self._run(quiet, COMPLETED, 2)

        rows = self._usage(ExecutionEntity.API.value)

        self.assertEqual(
            rows,
            [
                {
                    "deployment_id": str(busy.pk),
                    "deployment_name": "Invoices API",
                    "total_tokens": 160,
                    "total_cost": 0.875,
                    "call_count": 3,
                    "execution_count": 3,
                    "completed_executions": 1,
                    "failed_executions": 1,
                    "total_pages_processed": 9,
                    "first_execution_at": WorkflowExecution.objects.get(
                        pk=first.pk
                    ).created_at.isoformat(),
                    "last_execution_at": WorkflowExecution.objects.get(
                        pk=third.pk
                    ).created_at.isoformat(),
                },
                {
                    "deployment_id": str(quiet.pk),
                    "deployment_name": "Receipts API",
                    "total_tokens": 0,
                    "total_cost": 0,
                    "call_count": 0,
                    "execution_count": 1,
                    "completed_executions": 1,
                    "failed_executions": 0,
                    "total_pages_processed": 0,
                    "first_execution_at": WorkflowExecution.objects.get(
                        pk=quiet_run.pk
                    ).created_at.isoformat(),
                    "last_execution_at": WorkflowExecution.objects.get(
                        pk=quiet_run.pk
                    ).created_at.isoformat(),
                },
            ],
        )

    def test_each_type_counts_only_its_own_runs(self) -> None:
        etl = self._pipeline("nightly-etl", "ETL")
        task = self._pipeline("cleanup-task", "TASK")
        api = self._deployment("Invoices API")
        manual = self._workflow(name="manual")

        for row, tokens in ((etl, 10), (task, 20), (api, 40)):
            self._llm(self._run(row, COMPLETED, 1), tokens, 0.0)
        # A direct workflow run has no pipeline.
        self._llm(self._run(None, COMPLETED, 1, workflow=manual), 80, 0.0)
        self.assertEqual(
            {
                kind: [(r["deployment_id"], r["total_tokens"]) for r in self._usage(kind)]
                for kind in ("ETL", "TASK", "API", "WF")
            },
            {
                "ETL": [(str(etl.pk), 10)],
                "TASK": [(str(task.pk), 20)],
                "API": [(str(api.pk), 40)],
                "WF": [(str(manual.pk), 80)],
            },
        )

    def test_another_orgs_usage_and_pages_are_not_counted(self) -> None:
        own = self._deployment("Own API")
        run = self._run(own, COMPLETED, 1)
        self._llm(run, 5, 0.0)
        self._pages(run, 2)

        # Rows of another organization that point at this organization's run
        # must not be counted: usage and pages are scoped by organization too.
        other_org = self._other_org()
        self._llm(run, 999, 9.0)
        Usage.objects.filter(total_tokens=999).update(organization=other_org)
        page = PageUsage.objects.get()
        PageUsage.objects.create(
            organization_id=other_org.organization_id,
            file_name=page.file_name,
            file_type=page.file_type,
            run_id=page.run_id,
            pages_processed=99,
            file_size=1,
        )

        (row,) = self._usage(ExecutionEntity.API.value)
        self.assertEqual(row["deployment_id"], str(own.pk))
        self.assertEqual((row["total_tokens"], row["call_count"]), (5, 1))
        self.assertEqual(row["total_pages_processed"], 2)

    def test_another_orgs_runs_are_not_counted(self) -> None:
        own = self._deployment("Own API")
        self._llm(self._run(own, COMPLETED, 1), 5, 0.0)
        foreign = WorkflowExecution.objects.create(
            workflow=self._workflow(org=self._other_org()),
            pipeline_id=uuid.uuid4(),
            status=COMPLETED,
        )
        self._llm(foreign, 999, 9.0)

        rows = self._usage(ExecutionEntity.API.value)
        self.assertEqual([r["deployment_id"] for r in rows], [str(own.pk)])
        self.assertEqual(rows[0]["total_tokens"], 5)

    def test_pages_stamped_before_the_range_still_count(self) -> None:
        # platform-service stamps page_usage in its local time, so a page of a
        # run that started just inside the range can read as before the range.
        deployment = self._deployment("Invoices API")
        run = self._run(deployment, COMPLETED, 47)
        self._pages(run, 3, hours_ago=52)

        (row,) = self._usage(ExecutionEntity.API.value, days=2)
        self.assertEqual(row["total_pages_processed"], 3)

    def test_no_runs_in_range_is_empty(self) -> None:
        self._run(self._deployment("Old API"), COMPLETED, 24 * 5)
        self.assertEqual(self._usage(ExecutionEntity.API.value), [])

    def _other_org(self) -> Organization:
        tag = uuid.uuid4().hex[:6]
        return Organization.objects.create(
            organization_id=f"org-{tag}", name=tag, display_name=tag
        )


class DeploymentUsageQueryShapeTests(_UsageSeed, TestCase):
    """The ids of the runs never travel to Python or back (UN-4563)."""

    def _seed_runs(self, deployment, count: int) -> list[WorkflowExecution]:
        runs = [self._run(deployment, COMPLETED, 1 + i / 10) for i in range(count)]
        for run in runs:
            self._llm(run, 1, 0.0)
            self._pages(run, 1)
        return runs

    def _capture(self) -> CaptureQueriesContext:
        with CaptureQueriesContext(connection) as ctx:
            rows = self._usage(ExecutionEntity.API.value)
        self.rows = rows
        return ctx

    def test_no_run_id_appears_in_any_query(self) -> None:
        runs = self._seed_runs(self._deployment("Invoices API"), 5)
        ctx = self._capture()
        sql = "\n".join(q["sql"] for q in ctx.captured_queries)
        for run in runs:
            self.assertNotIn(str(run.pk), sql)
        self.assertEqual(self.rows[0]["call_count"], 5)
        self.assertEqual(self.rows[0]["total_pages_processed"], 5)


class DeploymentUsageEndpointTests(_UsageSeed, TestCase):
    def test_response_reports_the_limit_it_applied(self) -> None:
        self._llm(self._run(self._deployment("Invoices API"), COMPLETED, 24 * 60), 7, 0.0)
        params = {
            "start_date": (self.now - timedelta(days=90)).isoformat(),
            "end_date": self.now.isoformat(),
            "refresh": "true",
        }

        default = self._get("workflow_token_usage", **params)
        self.assertEqual(default.status_code, 200)
        self.assertEqual(
            (default.data["max_range_days"], default.data["range_truncated"]), (30, True)
        )
        self.assertEqual(default.data["deployments"], [])

        wide = self._get("workflow_token_usage", max_range_days=90, **params)
        self.assertEqual(wide.status_code, 200)
        self.assertEqual(
            (wide.data["max_range_days"], wide.data["range_truncated"]), (90, False)
        )
        self.assertEqual([d["total_tokens"] for d in wide.data["deployments"]], [7])


class DeploymentUsageRangeTests(SimpleTestCase):
    END = datetime(2026, 12, 1, tzinfo=UTC)

    def _start(self, days: float) -> str:
        return (self.END - timedelta(days=days)).isoformat()

    def _validate(self, days: float, **params) -> dict:
        serializer = DeploymentUsageQuerySerializer(
            data={
                "start_date": self._start(days),
                "end_date": self.END.isoformat(),
                **params,
            }
        )
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data

    def test_default_trims_to_30_days(self) -> None:
        data = self._validate(90)
        self.assertTrue(data["range_truncated"])
        self.assertEqual(data["max_range_days"], 30)
        self.assertEqual(data["end_date"] - data["start_date"], timedelta(days=30))

    def test_opt_in_serves_90_days(self) -> None:
        data = self._validate(90, max_range_days=90)
        self.assertFalse(data["range_truncated"])
        self.assertEqual(data["end_date"] - data["start_date"], timedelta(days=90))

    def test_opt_in_still_trims_past_its_limit(self) -> None:
        data = self._validate(120, max_range_days=90)
        self.assertTrue(data["range_truncated"])
        self.assertEqual(data["end_date"] - data["start_date"], timedelta(days=90))

    def test_limit_above_90_is_rejected(self) -> None:
        serializer = DeploymentUsageQuerySerializer(
            data={
                "start_date": self._start(10),
                "end_date": self.END.isoformat(),
                "max_range_days": 91,
            }
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("max_range_days", serializer.errors)
