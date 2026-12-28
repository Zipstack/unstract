"""Whether a caller can see that a job is QUEUED rather than merely pending.

The 202 says so. Before this, nothing else did: `status` is `pending` both for
a job waiting on a concurrency slot and for one dispatched but not yet started,
so a 32-file batch against a ceiling of 5 showed 27 identical `pending`
entries. A caller could not tell a draining queue from a stuck job for the
whole `AGENT_KV_MAX_QUEUE_WAIT_SECONDS` before the tail turned into FAILED.
"""

import os
import uuid

import django
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from agent_kv import queueing  # noqa: E402
from agent_kv.execution_views import _status_document  # noqa: E402
from agent_kv.models import AgentKVJob, JobStatus  # noqa: E402


def _job(**overrides):
    from account_v2.models import Organization

    job = AgentKVJob(id=uuid.uuid4(), input_ref="org/o/agent_kv/j/input.pdf")
    job.organization = Organization(id=7, organization_id="org_slug_1")
    job.extractor = "kv"
    job.status = JobStatus.PENDING
    job.usage_summary = {}
    for k, v in overrides.items():
        setattr(job, k, v)
    return job


def test_a_job_waiting_for_a_slot_reports_queued():
    doc = _status_document(_job(dispatch_payload={"schema": {}, "options": {}}))

    assert doc["queued"] is True
    # The distinction the field exists for: `status` alone cannot carry it.
    assert doc["status"] == JobStatus.PENDING.lower()


def test_a_dispatched_but_unstarted_job_is_pending_and_not_queued():
    """The case that made `status` useless on its own."""
    doc = _status_document(_job(dispatch_payload=None))

    assert doc["queued"] is False
    assert doc["status"] == JobStatus.PENDING.lower()


def test_a_running_job_is_not_queued():
    from django.utils import timezone

    doc = _status_document(
        _job(status=JobStatus.RUNNING, dispatched_at=timezone.now())
    )

    assert doc["queued"] is False


def test_queued_is_always_present_so_a_client_need_not_probe_for_it():
    """Unlike the review keys, this is not omitted when false: a caller
    polling a batch reads it on every entry or cannot compare them.
    """
    for job in (_job(dispatch_payload={"schema": {}}), _job(dispatch_payload=None)):
        assert "queued" in _status_document(job)


def test_the_document_agrees_with_the_predicate_the_promoter_selects_on():
    """Derived, not stored -- so it must match `queueing.QUEUED` exactly. If
    the two drift, the document says "queued" for a row the promoter will
    never pick up, which is the stuck job it exists to reveal.
    """
    queued = _job(dispatch_payload={"schema": {}})

    assert queueing.QUEUED == {
        "status": JobStatus.PENDING,
        "dispatched_at__isnull": True,
        "dispatch_payload__isnull": False,
    }
    assert _status_document(queued)["queued"] is True
    # Each clause of the predicate, falsified one at a time.
    assert _status_document(_job(dispatch_payload=None))["queued"] is False
    assert (
        _status_document(
            _job(status=JobStatus.COMPLETED, dispatch_payload={"schema": {}})
        )["queued"]
        is False
    )
