"""The internal usage-report endpoint, against real rows."""

import os
from unittest import mock

import django
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from account_v2.models import Organization  # noqa: E402
from django.test import TestCase  # noqa: E402
from django.utils import timezone  # noqa: E402
from rest_framework.test import APIRequestFactory  # noqa: E402
from utils.user_context import UserContext  # noqa: E402

from agent_kv import internal_views as iv  # noqa: E402
from agent_kv.constants import MULTI_EXTRACTOR_NAME  # noqa: E402
from agent_kv.models import AgentKVJob, JobExtractor, JobStatus  # noqa: E402

_REPORTER = "agent_kv.internal_views.usage_reporting.reporter"


def _call(job_id, org_id):
    request = APIRequestFactory().post(
        f"/internal/v1/agent-kv/jobs/{job_id}/report-usage/",
        {"org_id": str(org_id)},
        format="json",
    )
    return iv.UsageReportView.as_view()(request, job_id=job_id)


class TestUsageReportView(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(
            display_name="Acme", organization_id="org_acme", name="acme"
        )
        self.other = Organization.objects.create(
            display_name="Other", organization_id="org_other", name="other"
        )
        UserContext.set_organization_identifier(None)

    def _job(self, **kwargs):
        kwargs.setdefault("extractor", JobExtractor.KV)
        kwargs.setdefault("status", JobStatus.COMPLETED)
        kwargs.setdefault("pages_billable", 3)
        job = AgentKVJob(organization_id=self.org.id, **kwargs)
        job.save()
        return job

    def test_report_usage_records_outcome(self):
        job = self._job()
        report = mock.Mock(return_value="sent")
        with mock.patch(_REPORTER, return_value=report):
            response = _call(job.id, self.org.id)
        assert response.status_code == 200
        assert response.data == {"outcome": "sent", "already": False}
        report.assert_called_once()
        job.refresh_from_db()
        assert job.usage_report == "sent"
        assert job.usage_reported_at is not None

    def test_report_usage_is_idempotent(self):
        job = self._job()
        report = mock.Mock(return_value="sent")
        with mock.patch(_REPORTER, return_value=report):
            _call(job.id, self.org.id)
            response = _call(job.id, self.org.id)
        assert response.status_code == 200
        assert response.data == {"outcome": "sent", "already": True}
        report.assert_called_once()

    def test_already_reported_answers_even_when_reporting_is_off(self):
        job = self._job(usage_report="not_billed", usage_reported_at=timezone.now())
        with mock.patch(_REPORTER, return_value=None):
            response = _call(job.id, self.org.id)
        assert response.status_code == 200
        assert response.data == {"outcome": "not_billed", "already": True}

    def test_report_usage_503_when_off(self):
        job = self._job()
        with mock.patch(_REPORTER, return_value=None):
            response = _call(job.id, self.org.id)
        assert response.status_code == 503
        assert response.data == {"error": "usage reporting is off"}
        job.refresh_from_db()
        assert job.usage_reported_at is None

    def test_report_usage_503_and_nothing_recorded_when_reporter_raises(self):
        job = self._job()
        report = mock.Mock(side_effect=RuntimeError("provider down"))
        with mock.patch(_REPORTER, return_value=report):
            response = _call(job.id, self.org.id)
        assert response.status_code == 503
        assert response.data == {"error": "usage report failed"}
        job.refresh_from_db()
        assert job.usage_reported_at is None
        assert job.usage_report == ""

    def test_an_outcome_outside_the_vocabulary_is_a_failed_report(self):
        job = self._job()
        report = mock.Mock(return_value="paid")
        with mock.patch(_REPORTER, return_value=report):
            response = _call(job.id, self.org.id)
        assert response.status_code == 503
        assert response.data == {"error": "usage report failed"}
        job.refresh_from_db()
        assert job.usage_reported_at is None

    def test_report_usage_skips_failed_and_multi_parent(self):
        failed = self._job(status=JobStatus.FAILED, pages_billable=None)
        parent = self._job(extractor=MULTI_EXTRACTOR_NAME)
        report = mock.Mock(return_value="sent")
        with mock.patch(_REPORTER, return_value=report):
            for job in (failed, parent):
                response = _call(job.id, self.org.id)
                assert response.status_code == 200
                assert response.data == {"outcome": "", "skipped": "not_billable"}
        report.assert_not_called()

    def test_a_concurrent_record_answers_with_the_stored_outcome(self):
        job = self._job()

        def _report_and_lose_the_race(row):
            AgentKVJob.objects.filter(id=row.id).update(
                usage_report="deferred", usage_reported_at=timezone.now()
            )
            return "sent"

        with mock.patch(_REPORTER, return_value=_report_and_lose_the_race):
            response = _call(job.id, self.org.id)
        assert response.status_code == 200
        assert response.data == {"outcome": "deferred", "already": True}

    def test_report_usage_other_org_404(self):
        job = self._job()
        report = mock.Mock(return_value="sent")
        with mock.patch(_REPORTER, return_value=report):
            response = _call(job.id, self.other.id)
        assert response.status_code == 404
        report.assert_not_called()

    def test_missing_org_id_is_400(self):
        job = self._job()
        request = APIRequestFactory().post("/x/", {}, format="json")
        response = iv.UsageReportView.as_view()(request, job_id=job.id)
        assert response.status_code == 400
