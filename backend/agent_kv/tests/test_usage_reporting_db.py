"""Usage-report queueing against real rows: it rides the terminal transaction."""

import os
from unittest import mock

import django
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from account_v2.models import Organization  # noqa: E402
from django.db import connection  # noqa: E402
from django.test import TestCase  # noqa: E402
from django.utils import timezone  # noqa: E402
from utils.user_context import UserContext  # noqa: E402

from agent_kv import usage_reporting  # noqa: E402
from agent_kv.constants import MULTI_EXTRACTOR_NAME  # noqa: E402
from agent_kv.models import (  # noqa: E402
    AgentKVJob,
    JobExtractor,
    JobStatus,
    UsageReportOutcome,
)

_ENQUEUE = "pg_queue.producer.enqueue_task"
_PLUGIN = "agent_kv.usage_reporting.get_plugin"
_RESULT = "unstract/agent_kv/org/job/result-abc.json"


def _enabled_plugin(**extra):
    return {
        "usage_reporter": lambda job: "sent",
        "usage_reporting_enabled": lambda: True,
        **extra,
    }


def _failing_sql(*args, **kwargs):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1/0")


class _Rows(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(
            display_name="Acme", organization_id="org_acme", name="acme"
        )
        UserContext.set_organization_identifier(None)
        patcher = mock.patch(_PLUGIN, return_value=_enabled_plugin())
        patcher.start()
        self.addCleanup(patcher.stop)

    def _job(self, **kwargs):
        kwargs.setdefault("extractor", JobExtractor.KV)
        kwargs.setdefault("status", JobStatus.RUNNING)
        job = AgentKVJob(organization_id=self.org.id, **kwargs)
        job.save()
        return job

    def _complete(self, job, **kwargs):
        kwargs.setdefault("usage_summary", {"pages": 3})
        return AgentKVJob.mark_terminal(
            job.id, self.org.id, JobStatus.COMPLETED, **kwargs
        )


class TestQueueing(_Rows):
    def test_completed_win_queues_one_report(self):
        job = self._job()
        with mock.patch(_ENQUEUE) as enqueue:
            assert self._complete(job)
            assert not self._complete(job)
        enqueue.assert_called_once()
        kwargs = enqueue.call_args.kwargs
        assert kwargs["task_name"] == usage_reporting.REPORT_TASK
        assert kwargs["kwargs"] == {
            "callback_kwargs": {"job_id": str(job.id), "org_id": str(self.org.id)}
        }

    def test_failed_and_bare_cancel_queue_none(self):
        failed, cancelled = self._job(), self._job()
        with mock.patch(_ENQUEUE) as enqueue:
            # A FAILED job may carry a salvaged result; it is still not billed.
            AgentKVJob.mark_terminal(
                failed.id,
                self.org.id,
                JobStatus.FAILED,
                error="x",
                result_ref=_RESULT,
                usage_summary={"pages": 3},
            )
            AgentKVJob.mark_terminal(cancelled.id, self.org.id, JobStatus.CANCELLED)
        enqueue.assert_not_called()
        failed.refresh_from_db()
        assert failed.status == JobStatus.FAILED
        assert failed.result_ref == _RESULT
        assert failed.pages_billable is None

    def test_attach_to_cancelled_queues_one_report(self):
        job = self._job(status=JobStatus.CANCELLED, completed_at=timezone.now())
        with mock.patch(_ENQUEUE) as enqueue:
            assert AgentKVJob.attach_result_to_cancelled(
                job.id, self.org.id, result_ref=_RESULT, usage_summary={"pages": 4}
            )
            assert not AgentKVJob.attach_result_to_cancelled(
                job.id, self.org.id, result_ref=_RESULT, usage_summary={"pages": 4}
            )
        enqueue.assert_called_once()

    def test_multi_parent_completion_queues_none(self):
        parent = self._job(extractor=MULTI_EXTRACTOR_NAME)
        with mock.patch(_ENQUEUE) as enqueue:
            assert self._complete(parent)
        enqueue.assert_not_called()

    def test_multi_child_completion_queues_one(self):
        parent = self._job(extractor=MULTI_EXTRACTOR_NAME)
        child = self._job(parent=parent)
        with mock.patch(_ENQUEUE) as enqueue:
            assert self._complete(child)
        enqueue.assert_called_once()

    def test_enqueue_failure_keeps_the_job_completed(self):
        job = self._job()
        with mock.patch(_ENQUEUE, side_effect=RuntimeError("queue down")):
            assert self._complete(job)
        job.refresh_from_db()
        assert job.status == JobStatus.COMPLETED
        assert job.pages_billable == 3

    def test_a_failing_enabled_check_keeps_the_job_completed(self):
        job = self._job()
        plugin = _enabled_plugin(usage_reporting_enabled=_failing_sql)
        with mock.patch(_PLUGIN, return_value=plugin), mock.patch(_ENQUEUE) as enqueue:
            assert self._complete(job)
        enqueue.assert_not_called()
        job.refresh_from_db()
        assert job.status == JobStatus.COMPLETED
        assert job.pages_billable == 3

    def test_failing_sql_in_the_enqueue_keeps_the_job_completed(self):
        job = self._job()
        with mock.patch(_ENQUEUE, side_effect=_failing_sql):
            assert self._complete(job)
        job.refresh_from_db()
        assert job.status == JobStatus.COMPLETED
        assert job.pages_billable == 3

    def test_no_reporter_queues_nothing(self):
        job = self._job()
        with (
            mock.patch.object(usage_reporting, "reporter", return_value=None),
            mock.patch(_ENQUEUE) as enqueue,
        ):
            assert self._complete(job)
        enqueue.assert_not_called()


class TestRecord(_Rows):
    def test_record_writes_once(self):
        job = self._job()
        assert usage_reporting.record(job.id, self.org.id, UsageReportOutcome.SENT)
        assert not usage_reporting.record(
            job.id, self.org.id, UsageReportOutcome.NOT_BILLED
        )
        job.refresh_from_db()
        assert job.usage_report == UsageReportOutcome.SENT
        assert job.usage_reported_at is not None

    def test_record_is_scoped_to_the_organization(self):
        job = self._job()
        assert not usage_reporting.record(
            job.id, self.org.id + 999, UsageReportOutcome.SENT
        )

    def test_unreported_q_matches_only_billable_unreported_rows(self):
        billable = self._job(pages_billable=2)
        self._job()  # not billable
        self._job(pages_billable=2, usage_reported_at=timezone.now())
        self._job(extractor=MULTI_EXTRACTOR_NAME, pages_billable=2)
        got = set(
            AgentKVJob.objects.filter(usage_reporting.UNREPORTED).values_list(
                "id", flat=True
            )
        )
        assert got == {billable.id}
