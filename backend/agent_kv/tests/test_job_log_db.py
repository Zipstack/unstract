"""A job's execution log against real rows: write, read, cap and purge.

DB-backed, so ``TestCase`` and the integration tier (``backend/conftest.py``
auto-marks on that basis; no manual marker).
"""

import os
from unittest import mock

import django
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from account_v2.models import Organization  # noqa: E402
from django.test import TestCase  # noqa: E402
from rest_framework.test import APIRequestFactory  # noqa: E402
from utils.user_context import UserContext  # noqa: E402

from agent_kv import internal_views as iv  # noqa: E402
from agent_kv import job_log  # noqa: E402
from agent_kv.models import (  # noqa: E402
    AgentKVJob,
    AgentKVJobLog,
    JobExtractor,
    JobStatus,
)


def _line(level="INFO", message="m", **over):
    return {"level": level, "message": message, **over}


class _Rows(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(
            display_name="Acme", organization_id="org_acme", name="acme"
        )
        UserContext.set_organization_identifier(None)
        self.job = AgentKVJob(
            organization_id=self.org.id,
            extractor=JobExtractor.KV,
            status=JobStatus.RUNNING,
            input_ref="unstract/agent_kv/org/job/input.pdf",
        )
        self.job.save()

    def _report(self, lines, org_id=None):
        req = APIRequestFactory().post(
            "/x",
            {"org_id": org_id or self.org.id, "lines": lines},
            format="json",
        )
        return iv.JobLogReportView.as_view()(req, job_id=self.job.id)


class TestWriteAndRead(_Rows):
    def test_lines_come_back_in_order_with_their_cursor(self):
        job_log.append(self.job, [_line(message="a"), _line(message="b")])
        first = job_log.read(self.job, after=0, min_level=None, limit=10)

        assert [r["message"] for r in first] == ["a", "b"]
        job_log.append(self.job, [_line(message="c")])
        newer = job_log.read(
            self.job, after=first[-1]["seq"], min_level=None, limit=10
        )
        assert [r["message"] for r in newer] == ["c"]

    def test_level_is_a_floor(self):
        job_log.append(
            self.job,
            [_line("INFO", "i"), _line("WARN", "w"), _line("ERROR", "e")],
        )

        warn_up = job_log.read(self.job, after=0, min_level="WARN", limit=10)

        assert [r["message"] for r in warn_up] == ["w", "e"]

    def test_limit_pages(self):
        job_log.append(self.job, [_line(message=str(i)) for i in range(5)])

        page = job_log.read(self.job, after=0, min_level=None, limit=2)

        assert [r["message"] for r in page] == ["0", "1"]

    def test_another_jobs_lines_are_not_read(self):
        other = AgentKVJob(
            organization_id=self.org.id, extractor=JobExtractor.KV, input_ref="x"
        )
        other.save()
        job_log.append(other, [_line(message="theirs")])

        assert job_log.read(self.job, after=0, min_level=None, limit=10) == []

    def test_the_per_job_cap_keeps_the_first_lines(self):
        with mock.patch.object(job_log, "MAX_LINES_PER_JOB", 3):
            kept = job_log.append(self.job, [_line(message=str(i)) for i in range(5)])
            again = job_log.append(self.job, [_line(message="late")])

        assert (kept, again) == (3, 0)
        assert AgentKVJobLog.objects.filter(job=self.job).count() == 3


class TestTheReportEndpoint(_Rows):
    def test_stores_the_lines(self):
        resp = self._report([_line(message="hello", stage="extraction")])

        assert resp.status_code == 200
        assert resp.data == {"ok": True, "kept": 1}
        row = AgentKVJobLog.objects.get(job=self.job)
        assert (row.message, row.stage) == ("hello", "extraction")

    def test_a_bad_line_stores_nothing(self):
        resp = self._report([_line(), _line(level="DEBUG")])

        assert resp.status_code == 400
        assert resp.data == {"detail": "invalid log lines"}
        assert not AgentKVJobLog.objects.filter(job=self.job).exists()

    def test_another_orgs_job_is_a_noop(self):
        other = Organization.objects.create(
            display_name="Other", organization_id="org_other", name="other"
        )

        resp = self._report([_line()], org_id=other.id)

        assert resp.data["noop"] is True
        assert not AgentKVJobLog.objects.filter(job=self.job).exists()

    def test_a_terminal_job_still_takes_lines(self):
        AgentKVJob.objects.filter(id=self.job.id).update(status=JobStatus.FAILED)

        resp = self._report([_line("ERROR", "key extraction failed")])

        assert resp.data == {"ok": True, "kept": 1}


class TestThePurge(_Rows):
    def test_ttl_cleanup_purges_an_expired_job_with_no_files_left(self):
        from datetime import timedelta

        from django.utils import timezone

        from agent_kv.maintenance import run_ttl_cleanup

        AgentKVJob.objects.filter(id=self.job.id).update(
            status=JobStatus.FAILED,
            input_ref="",
            result_ref="",
            expires_at=timezone.now() - timedelta(days=1),
        )
        job_log.append(self.job, [_line()])

        with (
            mock.patch("agent_kv.maintenance.sweep_document_cache") as sweep,
            mock.patch(
                "agent_kv.maintenance.delete_job_files",
                return_value=["input_ref", "result_ref"],
            ),
        ):
            sweep.return_value = (0, 0)
            run_ttl_cleanup()

        assert not AgentKVJobLog.objects.filter(job=self.job).exists()
        self.job.refresh_from_db()
        assert self.job.files_purged is True

    def test_purging_the_files_deletes_the_log(self):
        job_log.append(self.job, [_line(), _line()])

        AgentKVJob.mark_files_purged(self.job.id, self.org.id)

        assert not AgentKVJobLog.objects.filter(job=self.job).exists()

    def test_a_purged_job_takes_no_more_lines(self):
        AgentKVJob.mark_files_purged(self.job.id, self.org.id)

        resp = self._report([_line()])

        assert resp.data == {"ok": True, "noop": True, "reason": "purged"}
        assert not AgentKVJobLog.objects.filter(job=self.job).exists()
