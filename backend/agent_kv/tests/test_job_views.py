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

from django.test import override_settings  # noqa: E402
from django.utils import timezone  # noqa: E402
from rest_framework.test import APIRequestFactory  # noqa: E402

from agent_kv import execution_views as ev  # noqa: E402
from agent_kv import execution_views_result as evr  # noqa: E402
from agent_kv.constants import V1_EXTRACTOR_NAME  # noqa: E402
from agent_kv.models import AgentKVJob, AgentKVKey, JobStatus  # noqa: E402
from agent_kv.tests._factories import kv_key  # noqa: E402


def _authed(method="get", path="/api/v1/agentic-extract/x"):
    req = getattr(APIRequestFactory(), method)(path)
    req.META["HTTP_AUTHORIZATION"] = "Bearer 123e4567-e89b-12d3-a456-426614174001"
    return req


# ---------------------------------------------------------------------------
# (1) status for foreign-org job -> 404 (indistinguishable from unknown).
# ---------------------------------------------------------------------------
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_foreign_org_job_is_404(m_keys, m_jobs):
    m_keys.get.return_value = kv_key()
    m_jobs.get.side_effect = AgentKVJob.DoesNotExist
    resp = ev.JobStatusView.as_view()(_authed(), job_id=uuid.uuid4())
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# (1b) ...and the lookup is actually ORG-SCOPED.
#
# The test above forces `DoesNotExist` and asserts the view 404s, which says
# nothing about the `organization_id` filter: delete
# `organization_id=agent_kv_key.organization_id` from `_get_job` and it stays
# green -- while every org could then read, cancel, delete and fetch the result
# of every other org's job.
#
# The production code IS correctly scoped. What was missing is a test that can
# detect its removal, on the one security-relevant path in the app. Every
# job-scoped view funnels through `_get_job`, so each is covered.
#
# Reported by Greptile on PR #2317.
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("view", "method"),
    [
        (ev.JobStatusView, "get"),
        (ev.JobResultView, "get"),
        (ev.JobCancelView, "post"),
        (ev.JobDeleteView, "delete"),
        (ev.JobLogsView, "get"),
    ],
)
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_every_job_scoped_view_filters_by_organization(m_keys, m_jobs, view, method):
    m_keys.get.return_value = kv_key(org_pk=7)
    m_jobs.get.side_effect = AgentKVJob.DoesNotExist
    job_id = uuid.uuid4()

    view.as_view()(_authed(method=method), job_id=job_id)

    # `parent__isnull`: a multi-extractor job's child rows are not addressable.
    m_jobs.get.assert_called_once_with(
        id=job_id, organization_id=7, parent__isnull=True
    )


# ---------------------------------------------------------------------------
# (2) status running -> stages list ordered per STAGE_NAMES, lowercased
# status, only the stages actually present are included.
# ---------------------------------------------------------------------------
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_status_running_builds_ordered_stages_and_lowercases_status(m_keys, m_jobs):
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(
        # Explicit, not the column default: the stage names below are the KV
        # list, and `_status_document` filters a job's stages through
        # STAGE_NAMES_BY_EXTRACTOR[job.extractor]. This used to ride on
        # `extractor` defaulting to `kv`, which made a load-bearing fact
        # invisible in the test that depends on it.
        extractor=V1_EXTRACTOR_NAME,
        status=JobStatus.RUNNING,
        stage="extraction",
        stages={
            "extraction": {"status": "running"},
            "document_processing": {"status": "done", "seconds": 0.5},
        },
        pages_total=3,
    )
    job.created_at = timezone.now()
    m_jobs.get.return_value = job

    resp = ev.JobStatusView.as_view()(_authed(), job_id=uuid.uuid4())

    assert resp.status_code == 200
    # `status` is the JOB's, so it stays top level; stage reporting is
    # extractor-scoped (spec §7.2).
    assert resp.data["status"] == "running"
    kv = resp.data["extractors"]["kv"]
    assert kv["stage"] == "extraction"
    # STAGE_NAMES order is document_processing, extraction, ... -- "qa" and
    # every other configured stage name is absent from job.stages, so only
    # these two appear, in that order.
    assert [s["name"] for s in kv["stages"]] == [
        "document_processing",
        "extraction",
    ]
    assert resp.data["pages_total"] == 3
    assert "error" not in resp.data


# ---------------------------------------------------------------------------
# (3) result before completion (non-terminal, e.g. RUNNING) -> 409 with the
# current status, lowercased (spec §7.3 controller ruling).
# ---------------------------------------------------------------------------
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_result_before_completion_is_409_with_current_status(m_keys, m_jobs):
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(status=JobStatus.RUNNING)
    m_jobs.get.return_value = job

    resp = ev.JobResultView.as_view()(_authed(), job_id=uuid.uuid4())

    assert resp.status_code == 409
    assert resp.data == {"status": "running"}


# ---------------------------------------------------------------------------
# (4) result after expires_at -> 404.
# ---------------------------------------------------------------------------
@mock.patch.object(evr, "read_result")
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_result_after_expiry_is_404(m_keys, m_jobs, m_read):
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(
        status=JobStatus.COMPLETED,
        result_ref="org/o/agent_kv/j/result.json",
        expires_at=timezone.now() - timedelta(days=1),
    )
    m_jobs.get.return_value = job

    resp = ev.JobResultView.as_view()(_authed(), job_id=uuid.uuid4())

    assert resp.status_code == 404
    assert not m_read.called


# ---------------------------------------------------------------------------
# (5) result happy path -> returns read_result payload unchanged.
# ---------------------------------------------------------------------------
@mock.patch.object(evr, "read_result", return_value={"success": True, "fields": {}})
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_result_happy_path_returns_read_result_payload(m_keys, m_jobs, m_read):
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(
        # Explicit: the assertions below namespace the payload under `kv`,
        # which is `job.extractor`, not a constant of the response shape.
        extractor=V1_EXTRACTOR_NAME,
        status=JobStatus.COMPLETED,
        result_ref="org/o/agent_kv/j/result.json",
        expires_at=timezone.now() + timedelta(days=1),
    )
    m_jobs.get.return_value = job

    resp = ev.JobResultView.as_view()(_authed(), job_id=uuid.uuid4())

    assert resp.status_code == 200
    # The stored blob is the engine's own result; the response namespaces it
    # per extractor and adds per-extractor usage attribution (spec §7.3).
    # `success`/`status` at top level on every terminal payload, so a client
    # branches the same way for completed, failed and cancelled.
    assert resp.data["success"] is True
    assert resp.data["status"] == "completed"
    assert resp.data["extractors"] == {"kv": {"success": True, "fields": {}}}
    assert set(resp.data["usage_summary"]) == {"total", "by_extractor"}
    assert list(resp.data["usage_summary"]["by_extractor"]) == ["kv"]
    m_read.assert_called_once_with(job.result_ref)


# ---------------------------------------------------------------------------
# (5b) result for a FAILED job -> 200 with a success:false body carrying the
# job's own (user-safe) error -- spec §7.3: "Failed jobs: {success: false,
# error, timing} with a user-safe error". This also covers the SubmitView
# sync-wait fix: that branch reuses this exact function unconditionally for
# any terminal job, so it now gets a correct 200 body instead of a 404.
# ---------------------------------------------------------------------------
@mock.patch.object(evr, "read_result")
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_result_for_failed_job_is_200_with_success_false_and_error(
    m_keys, m_jobs, m_read
):
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(
        status=JobStatus.FAILED,
        error="LLM provider timed out",
        expires_at=timezone.now() + timedelta(days=1),
    )
    m_jobs.get.return_value = job

    resp = ev.JobResultView.as_view()(_authed(), job_id=uuid.uuid4())

    assert resp.status_code == 200
    assert resp.data == {
        "success": False,
        "status": "failed",
        "error": "LLM provider timed out",
        # No `custom_data` key at all: this job sent none, and a caller who
        # does not use the field must get the body they got before it existed.
        # Exact equality kept deliberately -- this is a wire contract, and a
        # subset check would stop noticing a field appearing by accident,
        # which is exactly how the echo first went out unconditionally.
    }
    assert not m_read.called


# ---------------------------------------------------------------------------
# (5c) result for a CANCELLED job -> 200 with a fixed success:false/cancelled
# body (spec §7.3 controller ruling).
# ---------------------------------------------------------------------------
@mock.patch.object(evr, "read_result")
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_result_for_cancelled_job_is_200_with_cancelled_body(m_keys, m_jobs, m_read):
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(
        status=JobStatus.CANCELLED,
        expires_at=timezone.now() + timedelta(days=1),
    )
    m_jobs.get.return_value = job

    resp = ev.JobResultView.as_view()(_authed(), job_id=uuid.uuid4())

    assert resp.status_code == 200
    assert resp.data == {
        "success": False,
        "status": "cancelled",
    }
    assert not m_read.called


@mock.patch.object(evr, "read_result")
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_a_job_that_sent_custom_data_gets_it_echoed(m_keys, m_jobs, m_read):
    """The other half of the omission, and the one that keeps the echo alive.

    Asserting only that the key is absent for a job that sent none would pass
    with the echo deleted outright. This is the case that fails if it is.
    """
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(
        status=JobStatus.CANCELLED,
        expires_at=timezone.now() + timedelta(days=1),
        custom_data={"vendor": "Acme", "nested": {"k": "v"}},
    )
    m_jobs.get.return_value = job

    resp = ev.JobResultView.as_view()(_authed(), job_id=uuid.uuid4())

    assert resp.status_code == 200
    assert resp.data == {
        "success": False,
        "status": "cancelled",
        "custom_data": {"vendor": "Acme", "nested": {"k": "v"}},
    }


# ---------------------------------------------------------------------------
# (5d) result for a COMPLETED job with a blank result_ref (files already
# swept by TTL cleanup, row not yet expired) -> 404, same as the expired
# case -- exercises the new blank-ref branch distinctly from expiry.
# ---------------------------------------------------------------------------
@mock.patch.object(evr, "read_result")
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_result_completed_with_blank_ref_is_404(m_keys, m_jobs, m_read):
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(
        status=JobStatus.COMPLETED,
        result_ref="",
        expires_at=timezone.now() + timedelta(days=1),
    )
    m_jobs.get.return_value = job

    resp = ev.JobResultView.as_view()(_authed(), job_id=uuid.uuid4())

    assert resp.status_code == 404
    assert not m_read.called


# ---------------------------------------------------------------------------
# (6) cancel on RUNNING -> mark_terminal called with CANCELLED, 200.
# ---------------------------------------------------------------------------
@mock.patch.object(ev.AgentKVConcurrencyLimiter, "release")
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_cancel_on_running_marks_terminal_and_200s(
    m_keys, m_jobs, m_mark_terminal, m_release
):
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(status=JobStatus.RUNNING)
    job.organization_id = "org1"
    m_jobs.get.return_value = job

    resp = ev.JobCancelView.as_view()(_authed(method="post"), job_id=uuid.uuid4())

    assert resp.status_code == 200
    assert resp.data == {"status": "cancelled"}
    m_mark_terminal.assert_called_once_with(
        job.id, job.organization_id, JobStatus.CANCELLED
    )


# ---------------------------------------------------------------------------
# (6b) cancel that WINS the terminal guard releases the concurrency slot --
# a job cancelled BEFORE dispatch gets no finalize callback and the sweep's
# phase-1 only targets PENDING (not CANCELLED), so without this its slot
# would leak until the 6h TTL (pre-Greptile important #4). release() is
# idempotent (zrem), so a later finalize-callback release is harmless.
# ---------------------------------------------------------------------------
@mock.patch.object(ev.AgentKVConcurrencyLimiter, "release")
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_cancel_win_releases_concurrency_slot(m_keys, m_jobs, m_mark_terminal, m_release):
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(status=JobStatus.PENDING)
    job.organization_id = "org1"
    m_jobs.get.return_value = job
    _executor_may_exist_in_db(m_jobs, False)

    resp = ev.JobCancelView.as_view()(_authed(method="post"), job_id=uuid.uuid4())

    assert resp.status_code == 200
    m_release.assert_called_once_with("org1", str(job.id))


def _executor_may_exist_in_db(m_jobs, may_exist: bool) -> None:
    """Wire the DB re-read `_never_dispatched` performs.

    It no longer reads `job.dispatched_at` off the in-memory row -- that row
    predates `mark_terminal`, and a dispatch completing in that gap made the
    cancel release a slot whose executor was still running (round-2 C1). It now
    asks the database for EITHER durable marker (`dispatched_at` set, or a
    `stage` recorded by the executor's first progress report), so these tests
    have to say what the database would answer.

    `may_exist=True` means the DB has evidence of an executor, so the slot must
    NOT be released.
    """
    m_jobs.filter.return_value.exclude.return_value.exists.return_value = may_exist


# ---------------------------------------------------------------------------
# (6c) cancel that LOSES the guard (job already terminal) must NOT release --
# whoever terminalized it (finalize callback / a prior cancel) owns the slot.
# ---------------------------------------------------------------------------
@mock.patch.object(ev.AgentKVConcurrencyLimiter, "release")
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=False)
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_cancel_loss_does_not_release_slot(m_keys, m_jobs, m_mark_terminal, m_release):
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(status=JobStatus.COMPLETED)
    job.organization_id = "org1"
    m_jobs.get.return_value = job

    resp = ev.JobCancelView.as_view()(_authed(method="post"), job_id=uuid.uuid4())

    assert resp.status_code == 409
    assert not m_release.called


# ---------------------------------------------------------------------------
# (7) cancel on COMPLETED -> 409 with current status; result untouched
# (the guard lost, so nothing about the stored result is read or written).
# ---------------------------------------------------------------------------
@mock.patch.object(evr, "read_result")
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=False)
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_cancel_on_completed_is_409_and_result_untouched(
    m_keys, m_jobs, m_mark_terminal, m_read
):
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(status=JobStatus.COMPLETED)
    job.organization_id = "org1"
    m_jobs.get.return_value = job

    resp = ev.JobCancelView.as_view()(_authed(method="post"), job_id=uuid.uuid4())

    assert resp.status_code == 409
    # Status is lowercased consistently across every endpoint (spec §7.2) --
    # the 409 body used to leak the raw uppercase value (pre-Greptile #5).
    assert resp.data == {"status": "completed"}
    assert m_mark_terminal.called
    assert not m_read.called


# ---------------------------------------------------------------------------
# (8) delete calls delete_job_files and blanks both refs.
# ---------------------------------------------------------------------------
# `mark_files_purged` is stubbed to None throughout this DB-free suite. DELETE
# calls it on EVERY request now -- it writes the `files_purged` marker and hands
# back the row read under a lock -- and the real method opens a transaction, so
# the request would 500 here. Returning None exercises the view's documented
# fallback (`... or job`), which keeps these cases asserting exactly what they
# were written to assert: the files the caller's own row points at. The claim's
# real return value is honoured in
# `test_delete_acts_on_the_row_the_purge_claim_returns`, that it happens at all
# in `test_delete_claims_the_purge_even_when_it_wins_the_cancel`, and the marker
# itself DB-backed in `test_models.py`.
@mock.patch.object(AgentKVJob, "mark_files_purged", return_value=None)
@mock.patch.object(AgentKVJob, "save")
@mock.patch.object(ev, "delete_job_files")
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_delete_calls_delete_job_files_and_blanks_refs(
    m_keys, m_jobs, m_delete_files, m_save, m_purge
):
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(
        status=JobStatus.COMPLETED,
        input_ref="org/o/agent_kv/j/input.pdf",
        result_ref="org/o/agent_kv/j/result.json",
    )
    m_jobs.get.return_value = job
    m_delete_files.return_value = ["input_ref", "result_ref"]

    resp = ev.JobDeleteView.as_view()(_authed(method="delete"), job_id=uuid.uuid4())

    assert resp.status_code == 204
    m_delete_files.assert_called_once_with(job)
    assert job.input_ref == ""
    assert job.result_ref == ""
    # update_fields carries exactly the blanked refs, so a ref left set is not
    # written back as "" by a wider save().
    assert m_save.call_args.kwargs["update_fields"] == ["input_ref", "result_ref"]


# ---------------------------------------------------------------------------
# (8b) delete on a non-terminal (RUNNING) job cancels it FIRST, before the
# files are deleted -- a still-running job that finalizes late would
# otherwise write a fresh result onto a job the caller just deleted.
# ---------------------------------------------------------------------------
# See the note on `mark_files_purged` at (8); stubbed for the same reason.
@mock.patch.object(AgentKVJob, "mark_files_purged", return_value=None)
@mock.patch.object(AgentKVJob, "save")
@mock.patch.object(ev, "delete_job_files")
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_delete_on_running_job_cancels_before_deleting_files(
    m_keys, m_jobs, m_mark_terminal, m_delete_files, m_save, m_purge
):
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(status=JobStatus.RUNNING)
    job.organization_id = "org1"
    m_jobs.get.return_value = job
    m_delete_files.return_value = ["input_ref", "result_ref"]

    manager = mock.Mock()
    manager.attach_mock(m_mark_terminal, "mark_terminal")
    manager.attach_mock(m_delete_files, "delete_job_files")

    resp = ev.JobDeleteView.as_view()(_authed(method="delete"), job_id=uuid.uuid4())

    assert resp.status_code == 204
    m_mark_terminal.assert_called_once_with(job.id, "org1", JobStatus.CANCELLED)
    m_delete_files.assert_called_once_with(job)
    assert [c[0] for c in manager.mock_calls] == ["mark_terminal", "delete_job_files"]


# ---------------------------------------------------------------------------
# (8e) DELETE on an in-flight job RELEASES the concurrency slot, exactly as
# JobCancelView does (Greptile review #2). The slot is taken at submit and
# released by _abandon_job, the finalize callback and the sweep -- a job
# terminalized here before dispatch hits none of those, and the sweep's phase-1
# only targets PENDING, never CANCELLED. Without the release each such delete
# leaked a slot until the 6h TTL, and enough of them exhaust the org's
# allowance and start rejecting new submits.
# ---------------------------------------------------------------------------
# See the note on `mark_files_purged` at (8); stubbed for the same reason.
@mock.patch.object(AgentKVJob, "mark_files_purged", return_value=None)
@mock.patch.object(ev.AgentKVConcurrencyLimiter, "release")
@mock.patch.object(AgentKVJob, "save")
@mock.patch.object(ev, "delete_job_files", return_value=["input_ref", "result_ref"])
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_delete_on_a_running_job_does_NOT_release_the_slot(
    m_keys, m_jobs, m_mark_terminal, m_delete_files, m_save, m_release, m_purge
):
    """Inverted: this used to assert the release, which was the bug.

    Nothing revokes a running executor -- `job.task_id` is written at dispatch
    and never read again -- so the engine keeps running, keeps calling LLMs and
    keeps billing. Handing its slot back immediately let the next submit start
    alongside it, so submit-then-delete in a loop ran arbitrarily many
    concurrent extractions against a ceiling of AGENT_KV_CONCURRENT_LIMIT, all
    paid for.

    The slot is released by `FinalizeView`'s `finally` when the executor's
    callback lands. Reported as 2.5 in the branch review.
    """
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(status=JobStatus.RUNNING)
    job.organization_id = "org1"
    job.dispatched_at = timezone.now()
    m_jobs.get.return_value = job

    resp = ev.JobDeleteView.as_view()(_authed(method="delete"), job_id=uuid.uuid4())

    assert resp.status_code == 204
    assert not m_release.called, (
        "the executor is still running and still billing; its slot belongs to "
        "the finalize callback, not to this request"
    )


# See the note on `mark_files_purged` at (8); stubbed for the same reason.
@mock.patch.object(AgentKVJob, "mark_files_purged", return_value=None)
@mock.patch.object(ev, "dispatch_cancelled_webhook")
@mock.patch.object(ev.AgentKVConcurrencyLimiter, "release")
@mock.patch.object(AgentKVJob, "save")
@mock.patch.object(ev, "delete_job_files", return_value=["input_ref", "result_ref"])
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_delete_on_a_never_dispatched_job_DOES_release_the_slot(
    m_keys,
    m_jobs,
    m_mark_terminal,
    m_delete_files,
    m_save,
    m_release,
    m_hook,
    m_purge,
):
    """The case the release exists for, and the only one.

    A job cancelled before dispatch gets no finalize callback, and the sweep's
    phase-1 only targets PENDING, never CANCELLED -- so without this its slot
    leaks until the 6h TTL.
    """
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(status=JobStatus.PENDING)
    job.organization_id = "org1"
    job.dispatched_at = None
    m_jobs.get.return_value = job
    _executor_may_exist_in_db(m_jobs, False)

    resp = ev.JobDeleteView.as_view()(_authed(method="delete"), job_id=uuid.uuid4())

    assert resp.status_code == 204
    m_release.assert_called_once_with("org1", str(job.id))


# ---------------------------------------------------------------------------
# (8f) ...but only when THIS request won the terminal-state race. A concurrent
# cancel or finalize that terminalized first is the one accounting for the
# slot; releasing on a lost race would hand a slot back twice.
# ---------------------------------------------------------------------------
@mock.patch.object(ev.AgentKVConcurrencyLimiter, "release")
@mock.patch.object(AgentKVJob, "save")
# DELETE re-reads the row before cleanup (see 8i) -- now through the purge claim
# rather than a bare `refresh_from_db`. This suite touches no database, so the
# claim is stubbed out here; see the note at (8).
@mock.patch.object(AgentKVJob, "mark_files_purged", return_value=None)
@mock.patch.object(ev, "delete_job_files", return_value=["input_ref", "result_ref"])
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=False)
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_delete_does_not_release_the_slot_when_it_loses_the_terminal_race(
    m_keys, m_jobs, m_mark_terminal, m_delete_files, m_purge, m_save, m_release
):
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(status=JobStatus.RUNNING)
    job.organization_id = "org1"
    m_jobs.get.return_value = job

    resp = ev.JobDeleteView.as_view()(_authed(method="delete"), job_id=uuid.uuid4())

    assert resp.status_code == 204
    assert not m_release.called


# ---------------------------------------------------------------------------
# (8g) a ref whose file could NOT be deleted is left set (Greptile review #3).
# It is the only handle TTL cleanup can retry from: its candidate query matches
# rows by `input_ref > "" OR result_ref > ""`, so blanking a ref whose object is
# still in the bucket orphans that object permanently. Still 204 -- the job is
# terminal and the caller's intent is recorded.
# ---------------------------------------------------------------------------
# See the note on `mark_files_purged` at (8); stubbed for the same reason.
@mock.patch.object(AgentKVJob, "mark_files_purged", return_value=None)
@mock.patch.object(AgentKVJob, "save")
@mock.patch.object(ev, "delete_job_files")
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_delete_keeps_the_ref_whose_file_delete_failed(
    m_keys, m_jobs, m_delete_files, m_save, m_purge
):
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(
        status=JobStatus.COMPLETED,
        input_ref="org/o/agent_kv/j/input.pdf",
        result_ref="org/o/agent_kv/j/result.json",
    )
    m_jobs.get.return_value = job
    # Input gone; the result delete raised inside delete_job_files.
    m_delete_files.return_value = ["input_ref"]

    resp = ev.JobDeleteView.as_view()(_authed(method="delete"), job_id=uuid.uuid4())

    assert resp.status_code == 204
    assert job.input_ref == ""
    assert job.result_ref == "org/o/agent_kv/j/result.json"
    assert m_save.call_args.kwargs["update_fields"] == ["input_ref"]


# ---------------------------------------------------------------------------
# (8c) delete on an already-terminal job never attempts to cancel it again --
# unchanged behavior for the terminal case.
# ---------------------------------------------------------------------------
# See the note on `mark_files_purged` at (8); stubbed for the same reason.
@mock.patch.object(AgentKVJob, "mark_files_purged", return_value=None)
@mock.patch.object(AgentKVJob, "save")
@mock.patch.object(ev, "delete_job_files")
@mock.patch.object(AgentKVJob, "mark_terminal")
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_delete_on_terminal_job_does_not_call_mark_terminal(
    m_keys, m_jobs, m_mark_terminal, m_delete_files, m_save, m_purge
):
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(status=JobStatus.COMPLETED)
    job.organization_id = "org1"
    m_jobs.get.return_value = job

    resp = ev.JobDeleteView.as_view()(_authed(method="delete"), job_id=uuid.uuid4())

    assert resp.status_code == 204
    assert not m_mark_terminal.called
    m_delete_files.assert_called_once_with(job)


# ---------------------------------------------------------------------------
# (9) every job-scoped endpoint 401s (403, per Forbidden.status_code)
# without a key (spec §6.8 regression).
#
# The brief's shown snippet for this test wraps the call in
# ``pytest.raises(Forbidden)``, mirroring test_auth.py -- but that suite
# calls the ``@validate_api_key``-decorated function directly, bypassing
# DRF's dispatch(). Routed through the real ``.as_view()()`` cycle (as here,
# and as every other view in this module is exercised), DRF's dispatch()
# catches the raised ``Forbidden`` (an APIException) via
# ``drf_standardized_errors``'s exception handler and renders it as a normal
# Response -- exactly like ``test_foreign_org_job_is_404`` above asserts
# ``resp.status_code`` for ``JobNotFound`` rather than expecting a raise.
# Verified empirically (see task-9-report.md); asserting the response here
# instead keeps the same regression coverage without a spurious failure.
# ---------------------------------------------------------------------------
def test_all_job_views_401_without_key():
    for view, method in [
        (ev.JobStatusView, "get"),
        (ev.JobResultView, "get"),
        (ev.JobCancelView, "post"),
        (ev.JobDeleteView, "delete"),
    ]:
        req = getattr(APIRequestFactory(), method)("/api/v1/agentic-extract/x")
        resp = view.as_view()(req, job_id=uuid.uuid4())
        assert resp.status_code == 403


# ---------------------------------------------------------------------------
# (8i) DELETE must act on the row the purge claim returns, not on its own
# earlier read.
#
# The race: DELETE reads a RUNNING job (result_ref ""), the finalize callback
# wins the guarded UPDATE in between and writes COMPLETED + a real result_ref,
# and `mark_terminal` here returns False. Acting on the stale copy,
# `delete_job_files` reports an already-empty `result_ref` as "cleared" (there
# was nothing to delete), and the save then writes "" OVER the winner's real
# ref. The job stays COMPLETED, its result 404s, and the object is orphaned --
# TTL cleanup selects on `result_ref > ""`, so a blanked row never comes back.
#
# Originally reported by Greptile on PR #2317 against a bare `refresh_from_db`
# on the lost-race branch. `AgentKVJob.mark_files_purged` now owns that re-read
# (it has to: it must also be ordered against a concurrent salvage), so this
# pins the row it hands back actually being the one that gets cleaned up.
# ---------------------------------------------------------------------------
@mock.patch.object(ev.AgentKVConcurrencyLimiter, "release")
@mock.patch.object(AgentKVJob, "save")
@mock.patch.object(ev, "delete_job_files")
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=False)
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_delete_acts_on_the_row_the_purge_claim_returns(
    m_keys, m_jobs, m_mark_terminal, m_delete_files, m_save, m_release
):
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(status=JobStatus.RUNNING)
    job.organization_id = "org1"
    m_jobs.get.return_value = job

    # What the claim reads back under its lock: the winner's write.
    fresh = AgentKVJob(
        status=JobStatus.COMPLETED, result_ref="org1/job/result.json", files_purged=True
    )
    fresh.organization_id = "org1"

    with mock.patch.object(
        AgentKVJob, "mark_files_purged", return_value=fresh
    ) as m_purge:
        # Capture what the cleanup actually SAW. `call_args` would be useless
        # here: it records a reference to the object the view then blanks, so by
        # assertion time it reads "" whether the fix works or not.
        seen: list[str] = []

        def _record(j):
            seen.append(j.result_ref)
            return ["input_ref", "result_ref"] if j.result_ref else ["input_ref"]

        m_delete_files.side_effect = _record
        resp = ev.JobDeleteView.as_view()(_authed(method="delete"), job_id=uuid.uuid4())

    assert resp.status_code == 204
    assert m_purge.called, (
        "DELETE skipped the purge claim; acting on its own stale copy blanks "
        "the winner's result_ref and orphans the result file"
    )
    # The file helper saw the winner's ref, so the real object is deleted...
    assert seen == ["org1/job/result.json"]
    # ...and the blanking is of a ref that was genuinely cleared, not a stale "".
    assert m_save.call_args.kwargs["update_fields"] == ["input_ref", "result_ref"]
    assert fresh.result_ref == ""


# ---------------------------------------------------------------------------
# (8i-ii) The claim is made on EVERY delete, including one that wins the cancel.
#
# This replaces `test_delete_does_not_refresh_when_it_wins_the_terminal_race`,
# whose premise -- "winning means nothing else wrote to the row, so the extra
# query is waste" -- the salvage invalidates: a late finalize can still ATTACH a
# result to the row this request just cancelled, and the marker that stops it
# serving one has to be written here.
#
# Note what makes a conditional version of this quietly wrong. `mark_terminal`
# is a queryset UPDATE and never touches the in-memory row, so `job.status` is
# still RUNNING below even though this request won the cancel -- a re-read
# gated on `job.status == CANCELLED` would skip precisely the path that needs
# it, and this mock reproduces the un-mutated row faithfully, so it would agree
# with that mistake. The claim is unconditional, so there is no condition to get
# wrong.
# ---------------------------------------------------------------------------
@mock.patch.object(ev, "dispatch_cancelled_webhook")
@mock.patch.object(ev.AgentKVConcurrencyLimiter, "release")
@mock.patch.object(AgentKVJob, "save")
@mock.patch.object(ev, "delete_job_files", return_value=["input_ref", "result_ref"])
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_delete_claims_the_purge_even_when_it_wins_the_cancel(
    m_keys, m_jobs, m_mark_terminal, m_delete_files, m_save, m_release, m_hook
):
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(status=JobStatus.RUNNING)
    job.id = uuid.uuid4()
    job.organization_id = "org1"
    m_jobs.get.return_value = job

    with mock.patch.object(AgentKVJob, "mark_files_purged", return_value=None) as m_purge:
        resp = ev.JobDeleteView.as_view()(_authed(method="delete"), job_id=job.id)

    assert resp.status_code == 204
    assert job.status == JobStatus.RUNNING, (
        "guard for the trap this test exists for: if mark_terminal ever starts "
        "mutating the in-memory row, a status-gated re-read would start passing "
        "here for the wrong reason"
    )
    m_purge.assert_called_once_with(job.id, "org1")


# ---------------------------------------------------------------------------
# (8j) Cancellation must deliver the documented terminal webhook.
#
# Cancellation never reaches finalize -- JobCancelView and DELETE terminalize
# the row themselves -- so nothing in the finalize path ever fired a webhook for
# a cancelled job, and a late executor callback cannot either: it loses the
# terminal guard, and `_maybe_webhook` correctly declines a non-fresh finalize.
# A caller who supplied `webhook_url` was simply never told, despite docs §8.
#
# Guarded on `won`, which is what keeps exactly one path owning the
# notification: a cancel that LOST means a finalize won and will send.
#
# Reported by Greptile on PR #2317.
# ---------------------------------------------------------------------------
@mock.patch.object(ev, "dispatch_cancelled_webhook")
@mock.patch.object(ev.AgentKVConcurrencyLimiter, "release")
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_cancel_that_wins_queues_the_terminal_webhook(
    m_keys, m_jobs, m_mark_terminal, m_release, m_hook
):
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(status=JobStatus.RUNNING, webhook_url="https://hook.example/x")
    job.organization_id = "org1"
    m_jobs.get.return_value = job

    resp = ev.JobCancelView.as_view()(_authed(method="post"), job_id=uuid.uuid4())

    assert resp.status_code == 200
    assert m_hook.called, "a won cancel must notify; nothing else will"
    assert m_hook.call_args.args[0] is job


@mock.patch.object(ev, "dispatch_cancelled_webhook")
@mock.patch.object(ev.AgentKVConcurrencyLimiter, "release")
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=False)
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_cancel_that_loses_does_not_queue_a_webhook(
    m_keys, m_jobs, m_mark_terminal, m_release, m_hook
):
    """The finalize that beat it owns the notification. Sending here too would
    double-notify the caller for one job.
    """
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(status=JobStatus.RUNNING, webhook_url="https://hook.example/x")
    job.organization_id = "org1"
    m_jobs.get.return_value = job

    resp = ev.JobCancelView.as_view()(_authed(method="post"), job_id=uuid.uuid4())

    assert resp.status_code == 409
    assert not m_hook.called


# See the note on `mark_files_purged` at (8); stubbed for the same reason.
@mock.patch.object(AgentKVJob, "mark_files_purged", return_value=None)
@mock.patch.object(ev, "dispatch_cancelled_webhook")
@mock.patch.object(ev.AgentKVConcurrencyLimiter, "release")
@mock.patch.object(AgentKVJob, "save")
@mock.patch.object(ev, "delete_job_files", return_value=["input_ref", "result_ref"])
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_delete_that_cancels_a_running_job_also_queues_the_webhook(
    m_keys,
    m_jobs,
    m_mark_terminal,
    m_delete_files,
    m_save,
    m_release,
    m_hook,
    m_purge,
):
    """DELETE on a non-terminal job cancels it first; that cancellation is just
    as terminal, and just as invisible to the caller without this.
    """
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(status=JobStatus.RUNNING, webhook_url="https://hook.example/x")
    job.organization_id = "org1"
    m_jobs.get.return_value = job

    resp = ev.JobDeleteView.as_view()(_authed(method="delete"), job_id=uuid.uuid4())

    assert resp.status_code == 204
    assert m_hook.called


# ---------------------------------------------------------------------------
# (8k) The same narrowing on JobCancelView, which has the identical shape.
# ---------------------------------------------------------------------------
@mock.patch.object(ev, "dispatch_cancelled_webhook")
@mock.patch.object(ev.AgentKVConcurrencyLimiter, "release")
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_cancel_on_a_running_job_does_NOT_release_the_slot(
    m_keys, m_jobs, m_mark_terminal, m_release, m_hook
):
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(status=JobStatus.RUNNING)
    job.organization_id = "org1"
    job.dispatched_at = timezone.now()
    m_jobs.get.return_value = job

    resp = ev.JobCancelView.as_view()(_authed(method="post"), job_id=uuid.uuid4())

    assert resp.status_code == 200
    assert not m_release.called


@mock.patch.object(ev, "dispatch_cancelled_webhook")
@mock.patch.object(ev.AgentKVConcurrencyLimiter, "release")
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_cancel_on_a_never_dispatched_job_DOES_release_the_slot(
    m_keys, m_jobs, m_mark_terminal, m_release, m_hook
):
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(status=JobStatus.PENDING)
    job.organization_id = "org1"
    job.dispatched_at = None
    m_jobs.get.return_value = job
    _executor_may_exist_in_db(m_jobs, False)

    resp = ev.JobCancelView.as_view()(_authed(method="post"), job_id=uuid.uuid4())

    assert resp.status_code == 200
    m_release.assert_called_once_with("org1", str(job.id))


@mock.patch.object(ev, "dispatch_cancelled_webhook")
@mock.patch.object(ev.AgentKVConcurrencyLimiter, "release")
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_a_cancel_that_raced_a_dispatch_does_NOT_release_the_slot(
    m_keys, m_jobs, m_mark_terminal, m_release, m_hook
):
    """Round-2 C1. The in-memory row says undispatched; the database disagrees.

    The interleaving: the cancel reads a PENDING row with `dispatched_at=NULL`,
    then `dispatch_job` passes its own terminal re-read, enqueues, and stamps
    `dispatched_at` / DISPATCHED. The cancel's `mark_terminal` still wins
    (DISPATCHED is not terminal), and the old check -- reading
    `job.dispatched_at` off the snapshot -- answered True and released a slot
    whose executor was running and billing.

    That is a smaller instance of the very over-release bug the narrowing was
    written to fix. The row here is deliberately left looking undispatched, so
    the ONLY thing that can produce the right answer is the DB re-read.
    """
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(status=JobStatus.PENDING)
    job.organization_id = "org1"
    job.dispatched_at = None  # the stale snapshot, as the cancel path sees it
    m_jobs.get.return_value = job
    _executor_may_exist_in_db(m_jobs, True)  # what actually happened meanwhile

    resp = ev.JobCancelView.as_view()(_authed(method="post"), job_id=uuid.uuid4())

    assert resp.status_code == 200
    assert not m_release.called, (
        "released a slot for a job that HAD been dispatched -- the executor is "
        "still running and its finalize callback owns the slot"
    )
    # The caller is still told, since cancellation never reaches finalize.
    assert m_hook.called


@mock.patch.object(AgentKVJob, "objects")
def test_the_undispatched_check_asks_the_database_not_the_row(m_jobs):
    """Pins the mechanism, so the C1 regression cannot return quietly.

    If `_never_dispatched` goes back to reading `job.dispatched_at`, this fails:
    the row says dispatched (which the old code would honour) while the DB says
    it is not, and only the DB answer is correct after a `mark_terminal`.
    """
    job = AgentKVJob(status=JobStatus.CANCELLED)
    job.dispatched_at = timezone.now()
    _executor_may_exist_in_db(m_jobs, False)

    assert ev._never_dispatched(job) is True

    _executor_may_exist_in_db(m_jobs, True)
    assert ev._never_dispatched(job) is False


@mock.patch.object(AgentKVJob, "objects")
def test_a_reported_stage_counts_as_evidence_of_an_executor(m_jobs):
    """The case dropping the `status` condition lost, pinned on the query.

    `dispatch_job` wraps `_record_dispatch` in a try/except so a bookkeeping
    failure cannot be reported as a failed dispatch -- the task is already
    queued. So a job can be RUNNING, with an executor spending money, while
    `dispatched_at` is still NULL; the executor's first stage report is the only
    thing that recorded it (`internal_views.py:152-156` writes `stage` and
    promotes the status).

    Checking `dispatched_at` alone released that slot. The old
    `status == PENDING` arm had been catching it by accident, off the stale row.
    This asserts the query consults BOTH markers, so neither can be dropped
    again: a filter on one field only would not produce this `exclude` call.
    """
    job = AgentKVJob(status=JobStatus.CANCELLED)
    job.dispatched_at = None
    _executor_may_exist_in_db(m_jobs, True)

    assert ev._never_dispatched(job) is False

    excluded = m_jobs.filter.return_value.exclude.call_args.kwargs
    assert excluded == {"dispatched_at__isnull": True, "stage": ""}, excluded


# ---------------------------------------------------------------------------
# (7c) cancel that LOSES the guard reports the row's CURRENT status, not the
# one read before the race.
#
# `job` is loaded before the guarded UPDATE. Losing that guard means something
# else terminalized the row in between -- a finalize, or a competing cancel --
# so the in-memory copy is stale by definition on this path. Reporting it
# answered `409 {"status": "running"}` for a job that was already `completed`,
# which is the one thing a caller reads this body for. Reported by Greptile on
# #2317.
# ---------------------------------------------------------------------------
@mock.patch.object(ev.AgentKVConcurrencyLimiter, "release")
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=False)
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_cancel_loss_reports_the_refreshed_status(
    m_keys, m_jobs, m_mark_terminal, m_release
):
    m_keys.get.return_value = kv_key()
    stale = AgentKVJob(status=JobStatus.RUNNING)
    stale.organization_id = "org1"
    fresh = AgentKVJob(status=JobStatus.COMPLETED)
    fresh.organization_id = "org1"
    # First read is the pre-race one the view cancels against; the second is
    # the re-read after the guard was lost.
    m_jobs.get.side_effect = [stale, fresh]

    resp = ev.JobCancelView.as_view()(_authed(method="post"), job_id=uuid.uuid4())

    assert resp.status_code == 409
    assert resp.data == {
        "status": "completed"
    }, "the 409 body reported the status read BEFORE the guard was lost"


# ---------------------------------------------------------------------------
# (7d) ...and a DELETE landing in that same window answers 404, not a status.
# The job is gone, so "running" would be a worse answer than not-found.
# ---------------------------------------------------------------------------
@mock.patch.object(ev.AgentKVConcurrencyLimiter, "release")
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=False)
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_cancel_loss_to_a_delete_is_404(m_keys, m_jobs, m_mark_terminal, m_release):
    m_keys.get.return_value = kv_key()
    stale = AgentKVJob(status=JobStatus.RUNNING)
    stale.organization_id = "org1"
    m_jobs.get.side_effect = [stale, AgentKVJob.DoesNotExist()]

    resp = ev.JobCancelView.as_view()(_authed(method="post"), job_id=uuid.uuid4())

    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# A cancel that frees a slot must also drain the queue.
#
# Finalize promotes right after ITS release, which is what keeps queue latency
# near zero. Cancel released and stopped there, so the only thing that noticed
# a cancel had freed capacity was the sweep: a caller who cancelled to make
# room for a retry waited a sweep interval for a slot their own cancel had
# already freed.
# ---------------------------------------------------------------------------
@mock.patch.object(ev, "promote_after_release")
@mock.patch.object(ev.AgentKVConcurrencyLimiter, "release")
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_cancel_that_releases_a_slot_promotes_the_queue(
    m_keys, m_jobs, m_mark_terminal, m_release, m_promote
):
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(status=JobStatus.PENDING)
    job.organization_id = "org1"
    m_jobs.get.return_value = job
    _executor_may_exist_in_db(m_jobs, False)

    resp = ev.JobCancelView.as_view()(_authed(method="post"), job_id=uuid.uuid4())

    assert resp.status_code == 200
    m_promote.assert_called_once_with("org1")


@mock.patch.object(ev, "promote_after_release")
@mock.patch.object(ev.AgentKVConcurrencyLimiter, "release")
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_a_cancel_that_releases_nothing_promotes_nothing(
    m_keys, m_jobs, m_mark_terminal, m_release, m_promote
):
    """A mid-run cancel frees no slot -- the executor still holds it until its
    finalize lands -- so there is no capacity to promote into. Promoting here
    would dispatch a queued job against a ceiling that is still full.
    """
    m_keys.get.return_value = kv_key()
    job = AgentKVJob(status=JobStatus.RUNNING)
    job.organization_id = "org1"
    m_jobs.get.return_value = job
    _executor_may_exist_in_db(m_jobs, True)

    ev.JobCancelView.as_view()(_authed(method="post"), job_id=uuid.uuid4())

    assert not m_release.called
    assert not m_promote.called


# ---------------------------------------------------------------------------
# A platform model is shown by its display name, never its internal id.
# ---------------------------------------------------------------------------
_PLATFORM_ROLE_MAP = {
    "llm": "platform:llm",
    "lite_llm": "platform:lite_llm",
    "ink_llm": "platform:ink_llm",
    "x2text": "33333333-3333-3333-3333-333333333333",
}


def _kv_job_with_platform_models():
    job = AgentKVJob(
        extractor=V1_EXTRACTOR_NAME,
        status=JobStatus.RUNNING,
        adapters=dict(_PLATFORM_ROLE_MAP),
    )
    job.created_at = timezone.now()
    return job


@override_settings(AGENT_KV_PLATFORM_MODEL_LABELS={"llm": "Model A"})
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_status_echoes_platform_labels(m_keys, m_jobs):
    m_keys.get.return_value = kv_key()
    m_jobs.get.return_value = _kv_job_with_platform_models()

    resp = ev.JobStatusView.as_view()(_authed(), job_id=uuid.uuid4())

    assert resp.status_code == 200
    assert resp.data["adapters"] == {
        "llm": "Model A",
        "lite_llm": "platform",
        "ink_llm": "platform",
        "x2text": "33333333-3333-3333-3333-333333333333",
    }


@override_settings(AGENT_KV_PLATFORM_MODEL_LABELS={"llm": "Model A"})
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_batch_status_echoes_platform_labels(m_keys, m_jobs):
    m_keys.get.return_value = kv_key()
    batch_id = uuid.uuid4()
    m_jobs.filter.return_value.order_by.return_value = [_kv_job_with_platform_models()]

    resp = ev.BatchStatusView.as_view()(_authed(), batch_id=batch_id)

    assert resp.status_code == 200
    adapters = resp.data["jobs"][0]["adapters"]
    assert adapters["llm"] == "Model A"
    assert adapters["ink_llm"] == "platform"


@override_settings(AGENT_KV_PLATFORM_MODEL_LABELS={"llm": "Model A"})
def test_a_two_extractor_status_echoes_platform_labels_per_extractor():
    from agent_kv import multi  # noqa: PLC0415

    table_adapters = {
        "llm": "11111111-1111-1111-1111-111111111111",
        "lite_llm": "22222222-2222-2222-2222-222222222222",
        "x2text": _PLATFORM_ROLE_MAP["x2text"],
    }
    kv_child = _kv_job_with_platform_models()
    table_child = AgentKVJob(
        extractor="table", status=JobStatus.RUNNING, adapters=table_adapters
    )

    block = multi.status_extractors([kv_child, table_child])

    assert block["kv"]["adapters"]["llm"] == "Model A"
    assert block["kv"]["adapters"]["ink_llm"] == "platform"
    assert block["table"]["adapters"] == table_adapters
