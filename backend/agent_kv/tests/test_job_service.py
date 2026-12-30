"""Opening a job for the Studio's Multi-Stage agent (UN-3917).

Limiter, storage and adapter lookup are patched: what is pinned is the ORDER
(refusals, then slot, then copy, then row) and that every failure after the
slot is taken gives it back.
"""

import uuid
from unittest import mock

import pytest
from agent_kv import job_service
from agent_kv.models import AgentKVJob, JobStatus
from django.core.files.base import ContentFile
from agent_kv.rate_limiter import SlotDecision
from rest_framework.exceptions import ValidationError

ORG_PK = 7
ADAPTERS = {"llm": "a", "lite_llm": "b", "x2text": "c"}


@pytest.fixture
def env(settings):
    settings.AGENT_KV_KV_EXTRACTOR_ENABLED = True
    settings.AGENT_KV_MAX_FILE_SIZE_MB = 1
    settings.AGENT_KV_MAX_PAGES = 10
    settings.AGENT_KV_CONCURRENT_LIMIT = 5
    order = mock.Mock()
    with (
        mock.patch("agent_kv.execution_views._resolved_adapters", order.adapters),
        mock.patch.object(
            job_service.AgentKVConcurrencyLimiter, "acquire_slot", order.acquire
        ),
        mock.patch.object(job_service, "promote_after_release", order.promote),
        mock.patch.object(
            job_service.AgentKVConcurrencyLimiter, "release", order.release
        ),
        mock.patch.object(job_service, "stage_input", order.stage),
        mock.patch.object(AgentKVJob, "save", order.save),
        mock.patch("agent_kv.execution_views._discard_orphaned_input", order.discard),
    ):
        order.acquire.return_value = SlotDecision(acquired=True)
        order.stage.return_value = "unstract/agent_kv/7/j/input.pdf"
        order.load.return_value = ContentFile(b"%PDF", name="doc.pdf")
        yield order


def _open(env, **overrides):
    kwargs = {
        "job_id": uuid.uuid4(),
        "organization_id": ORG_PK,
        "extractor": "kv",
        "adapters": ADAPTERS,
        "options": {"qa": True},
        "load_file": env.load,
        "pages_total": 2,
        **overrides,
    }
    return job_service.open_job(**kwargs), kwargs


def _names(env):
    return [c[0] for c in env.mock_calls]


def test_opens_a_job_in_order(env):
    job, kwargs = _open(env)

    assert _names(env) == ["adapters", "acquire", "load", "stage", "save"]
    assert job.id == kwargs["job_id"]
    assert job.organization_id == ORG_PK
    assert job.extractor == "kv"
    assert job.adapters == ADAPTERS
    assert job.pages_total == 2
    assert job.status == JobStatus.PENDING
    assert job.input_ref == "unstract/agent_kv/7/j/input.pdf"
    assert job.input_name == "doc.pdf"
    assert job.api_key_id is None


def test_the_copy_expires_with_the_job(env):
    """`run_ttl_cleanup` selects on `expires_at`; without it the copy is kept
    for ever."""
    assert _open(env)[0].expires_at is not None


def test_the_slot_and_the_copy_use_the_org_primary_key(env):
    _, kwargs = _open(env)
    job_id = str(kwargs["job_id"])

    env.acquire.assert_called_once_with("7", job_id)
    assert env.stage.call_args.args[:2] == ("7", job_id)


@pytest.mark.parametrize(
    "slot, says",
    [
        (SlotDecision(False, "organization", 3), "Your organization .* limit of 3"),
        (SlotDecision(False, "platform", 40), "platform-wide limit of 40"),
        (SlotDecision(False, "unavailable"), "cannot be checked"),
    ],
)
def test_no_free_slot_copies_nothing_and_says_which_limit(env, slot, says):
    env.acquire.return_value = slot

    with pytest.raises(job_service.ConcurrencyLimitReached, match=says):
        _open(env)

    assert _names(env) == ["adapters", "acquire"]


def test_a_disabled_extractor_is_refused_before_a_slot(env, settings):
    settings.AGENT_KV_KV_EXTRACTOR_ENABLED = False

    with pytest.raises(job_service.JobRefused, match="not enabled"):
        _open(env)

    env.acquire.assert_not_called()


def test_a_bad_adapter_is_refused_before_a_slot_with_its_reason(env):
    env.adapters.side_effect = ValidationError({"adapters": "llm: no such adapter"})

    with pytest.raises(job_service.JobRefused, match="^llm: no such adapter$"):
        _open(env)

    env.acquire.assert_not_called()


@pytest.mark.parametrize(
    "broken",
    [
        {"pages_total": 11},
        {"load_file": lambda: ContentFile(b"x" * (1024 * 1024 + 1), name="d.pdf")},
    ],
)
def test_over_a_cap_gives_the_slot_back_and_copies_nothing(env, broken):
    with pytest.raises(job_service.JobRefused, match="limit"):
        _open(env, **broken)

    env.stage.assert_not_called()
    env.release.assert_called_once()
    env.promote.assert_called_once_with("7")


def test_an_unreadable_document_gives_the_slot_back(env):
    env.load.side_effect = FileNotFoundError("gone")

    with pytest.raises(FileNotFoundError):
        _open(env)

    env.release.assert_called_once()
    env.discard.assert_not_called()


def test_a_failed_save_gives_the_slot_back_and_removes_the_copy(env):
    env.save.side_effect = RuntimeError("db")

    with pytest.raises(RuntimeError):
        _open(env)

    env.release.assert_called_once()
    env.discard.assert_called_once()


def test_the_adapter_gate_needs_only_the_organization_off_its_key():
    """`open_job` has no Agent-KV key and hands the gate a stand-in carrying
    only ``organization_id``. If the gate starts reading anything else off the
    key, this fails rather than every Multi-Stage run."""
    adapter = mock.Mock(adapter_type="LLM", is_usable=True, is_available=True)
    with mock.patch("agent_kv.execution_views._lookup_adapter", return_value=adapter):
        job_service._check_adapters(
            organization_id=ORG_PK,
            extractor="kv",
            adapters={"llm": "a"},
            options={},
        )


def test_mark_dispatched_records_the_task(env):
    job, _ = _open(env)
    task_id = uuid.uuid4()
    with mock.patch("agent_kv.dispatch._record_dispatch") as record:
        job_service.mark_dispatched(job, task_id)

    record.assert_called_once_with(job)
    assert job.task_id == task_id
    assert job.status == JobStatus.DISPATCHED
    assert job.dispatched_at is not None


def test_mark_dispatched_never_raises(env):
    """The task is already queued; raising would report a live run as failed."""
    job, _ = _open(env)
    with mock.patch(
        "agent_kv.dispatch._record_dispatch", side_effect=RuntimeError("db")
    ):
        job_service.mark_dispatched(job, uuid.uuid4())


def test_abandon_fails_the_job_and_gives_the_slot_back(env):
    job, _ = _open(env)
    with mock.patch.object(AgentKVJob, "mark_terminal") as terminal:
        job_service.abandon_job(job, "could not dispatch")

    terminal.assert_called_once_with(
        job.id, ORG_PK, JobStatus.FAILED, error="could not dispatch"
    )
    env.release.assert_called_once_with("7", str(job.id))
    env.promote.assert_called_once_with("7")


def test_abandon_gives_the_slot_back_when_the_status_write_fails(env):
    """A held slot would block the org's other jobs for the slot TTL."""
    job, _ = _open(env)
    with mock.patch.object(
        AgentKVJob, "mark_terminal", side_effect=RuntimeError("db")
    ):
        job_service.abandon_job(job, "could not dispatch")

    env.release.assert_called_once_with("7", str(job.id))
    env.promote.assert_called_once_with("7")
