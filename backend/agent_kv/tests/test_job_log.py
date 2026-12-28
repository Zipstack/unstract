"""A job's execution log: line validation, and the public read endpoint.

DB-free. The queries themselves, the per-job cap, the purge and the
internal report endpoint are in `test_job_log_db.py`.
"""

import os
import uuid
from datetime import timedelta
from unittest import mock

import django
import pytest
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from django.utils import timezone  # noqa: E402
from rest_framework.test import APIRequestFactory  # noqa: E402

from agent_kv import execution_views as ev  # noqa: E402
from agent_kv import job_log  # noqa: E402
from agent_kv.models import AgentKVJob, AgentKVKey, JobStatus  # noqa: E402
from agent_kv.tests._factories import kv_key  # noqa: E402

JOB = uuid.uuid4()


def _line(**over):
    return {"level": "INFO", "message": "Started key extraction", **over}


class TestLineValidation:
    def test_a_good_line_is_kept_as_sent(self):
        row = job_log._clean_line(JOB, 0, _line(stage="extraction"))

        assert (row.level, row.stage, row.message) == (
            "INFO",
            "extraction",
            "Started key extraction",
        )
        assert row.job_id == JOB

    @pytest.mark.parametrize(
        ("line", "error"),
        [
            ("text", "lines[0] must be an object"),
            (_line(level="DEBUG"), "lines[0].level must be one of"),
            (_line(level=[]), "lines[0].level must be one of"),
            (_line(message=""), "lines[0].message must be a non-empty string"),
            (_line(message=3), "lines[0].message must be a non-empty string"),
            (_line(stage=7), "lines[0].stage must be a string"),
            (_line(time="yesterday"), "lines[0].time must be an ISO 8601"),
            (_line(time="2026-02-30T10:00:00"), "lines[0].time must be an ISO 8601"),
        ],
    )
    def test_a_bad_line_is_refused_by_index(self, line, error):
        with pytest.raises(job_log.LogLineError, match=error.replace("[", r"\[")):
            job_log._clean_line(JOB, 0, line)

    def test_long_message_and_stage_are_cut_not_refused(self):
        row = job_log._clean_line(JOB, 0, _line(message="x" * 5000, stage="s" * 40))

        assert len(row.message) == job_log.MAX_MESSAGE_CHARS
        assert len(row.stage) == job_log.MAX_STAGE_CHARS

    def test_a_naive_time_is_read_as_utc(self):
        row = job_log._clean_line(JOB, 0, _line(time="2026-12-04T05:00:00"))

        assert row.event_time.utcoffset() == timedelta(0)

    def test_no_time_means_now(self):
        before = timezone.now()
        row = job_log._clean_line(JOB, 0, _line())

        assert row.event_time >= before

    def test_lines_must_be_a_list_and_not_too_many(self):
        job = AgentKVJob(id=JOB)
        with pytest.raises(job_log.LogLineError, match="must be a list"):
            job_log.append(job, {"level": "INFO"})
        too_many = [_line()] * (job_log.MAX_LINES_PER_REPORT + 1)
        with pytest.raises(job_log.LogLineError, match="at most"):
            job_log.append(job, too_many)


def _authed(query=""):
    req = APIRequestFactory().get(f"/api/v1/agentic-extract/x/logs{query}")
    req.META["HTTP_AUTHORIZATION"] = "Bearer 123e4567-e89b-12d3-a456-426614174001"
    return req


def _job(**over):
    job = AgentKVJob(id=JOB, status=JobStatus.RUNNING, **over)
    job.organization_id = 1
    return job


@mock.patch.object(job_log, "read")
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
class TestTheLogsEndpoint:
    def _get(self, m_keys, m_jobs, query="", **job):
        m_keys.get.return_value = kv_key()
        m_jobs.get.return_value = _job(**job)
        return ev.JobLogsView.as_view()(_authed(query), job_id=JOB)

    def test_returns_lines_and_the_cursor(self, m_keys, m_jobs, m_read):
        m_read.return_value = [{"seq": 4}, {"seq": 9}]

        resp = self._get(m_keys, m_jobs, "?after=3&level=warn&limit=50")

        assert resp.status_code == 200
        assert resp.data == {
            "job_id": str(JOB),
            "status": "running",
            "logs": [{"seq": 4}, {"seq": 9}],
            "next_after": 9,
        }
        m_read.assert_called_once_with(
            m_jobs.get.return_value, after=3, min_level="WARN", limit=50
        )

    def test_no_new_lines_keeps_the_cursor(self, m_keys, m_jobs, m_read):
        m_read.return_value = []

        resp = self._get(m_keys, m_jobs, "?after=12")

        assert resp.data["next_after"] == 12

    def test_defaults(self, m_keys, m_jobs, m_read):
        m_read.return_value = []

        self._get(m_keys, m_jobs)

        m_read.assert_called_once_with(
            m_jobs.get.return_value,
            after=0,
            min_level=None,
            limit=job_log.DEFAULT_PAGE,
        )

    @pytest.mark.parametrize(
        "query",
        ["?after=x", "?after=-1", "?limit=0", "?limit=1001", "?level=DEBUG"],
    )
    def test_a_bad_parameter_is_a_400(self, m_keys, m_jobs, m_read, query):
        resp = self._get(m_keys, m_jobs, query)

        assert resp.status_code == 400
        m_read.assert_not_called()

    def test_gone_with_the_files(self, m_keys, m_jobs, m_read):
        resp = self._get(m_keys, m_jobs, files_purged=True)

        assert resp.status_code == 404
        m_read.assert_not_called()

    def test_gone_past_expiry(self, m_keys, m_jobs, m_read):
        resp = self._get(
            m_keys, m_jobs, expires_at=timezone.now() - timedelta(seconds=1)
        )

        assert resp.status_code == 404

    def test_scoped_to_the_key_organization(self, m_keys, m_jobs, m_read):
        m_keys.get.return_value = kv_key(org_pk=7)
        m_jobs.get.side_effect = AgentKVJob.DoesNotExist

        resp = ev.JobLogsView.as_view()(_authed(), job_id=JOB)

        assert resp.status_code == 404
        m_jobs.get.assert_called_once_with(
            id=JOB, organization_id=7, parent__isnull=True
        )
