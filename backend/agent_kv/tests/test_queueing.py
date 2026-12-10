"""Server-side queueing: promotion, the atomic claim, and the queue bound.

The ceiling used to REFUSE the sixth concurrent submit. It now accepts it and
leaves it `PENDING` with its dispatch payload, and a promoter dispatches it
when a slot frees. These pin the parts that are not obvious from reading it:
that two promoters cannot dispatch one job twice, that a lost claim gives the
slot back, that the queue is bounded, and that the sweep's never-dispatched
phase no longer eats the queue.
"""

import os
import uuid
from datetime import timedelta
from unittest import mock

import django
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from django.conf import settings  # noqa: E402
from django.utils import timezone  # noqa: E402

import pytest  # noqa: E402

from agent_kv import execution_views as ev  # noqa: E402
from agent_kv import maintenance, queueing  # noqa: E402
from agent_kv.models import AgentKVJob, JobStatus  # noqa: E402
from agent_kv.rate_limiter import SlotDecision  # noqa: E402


def _queued_job(**kw):
    j = mock.MagicMock()
    j.id = kw.get("id", uuid.uuid4())
    j.organization_id = kw.get("organization_id", 12)
    j.extractor = "kv"
    j.adapters = {"llm": "x"}
    j.custom_data = None
    j.dispatch_payload = kw.get(
        "dispatch_payload", {"schema": {"keys": []}, "options": {"page_start": 1}}
    )
    return j


def _wire_candidates(m_objects, jobs):
    """`filter(...).order_by(...)[:n]` -> the given jobs."""
    qs = mock.MagicMock()
    qs.order_by.return_value.__getitem__.return_value = list(jobs)
    m_objects.filter.return_value = qs
    return qs


# ---------------------------------------------------------------------------
# The atomic claim. Two promoters run concurrently in normal operation -- a
# finalize-triggered one and a sweep tick -- and without the guarded UPDATE
# both would dispatch the same job, paying twice to extract one document.
# ---------------------------------------------------------------------------
@mock.patch.object(queueing, "dispatch_job")
@mock.patch.object(queueing, "AgentKVConcurrencyLimiter")
@mock.patch.object(AgentKVJob, "objects")
def test_promotion_claims_the_job_with_a_guarded_update(m_objects, m_limiter, m_dispatch):
    job = _queued_job()
    qs = _wire_candidates(m_objects, [job])
    qs.update.return_value = 1
    m_limiter.acquire_slot.return_value = SlotDecision(acquired=True)

    assert queueing.promote_for_organization(12, budget=1) == 1

    # The claim re-states the queued predicate, so a row that stopped being
    # queued between the select and here is not dispatched.
    claim_kwargs = m_objects.filter.call_args_list[-1].kwargs
    for key, value in queueing.QUEUED.items():
        assert claim_kwargs[key] == value
    assert claim_kwargs["id"] == job.id
    # Claiming IS clearing the payload: that is what makes it one statement.
    qs.update.assert_called_once_with(dispatch_payload=None)
    assert m_dispatch.called


@mock.patch.object(queueing, "dispatch_job")
@mock.patch.object(queueing, "AgentKVConcurrencyLimiter")
@mock.patch.object(AgentKVJob, "objects")
def test_a_lost_claim_gives_the_slot_straight_back(m_objects, m_limiter, m_dispatch):
    """Holding a slot for a job someone else took would shrink the
    organisation's ceiling by one for the whole six-hour slot TTL.

    The slot released here is OURS: `acquire_slot` granted it fresh, so the
    claim was lost to a cancel rather than to another promoter. The
    other-promoter case is `test_a_slot_another_promoter_holds_is_not_released`.
    """
    job = _queued_job()
    qs = _wire_candidates(m_objects, [job])
    qs.update.return_value = 0  # someone else claimed it
    m_limiter.acquire_slot.return_value = SlotDecision(acquired=True)

    assert queueing.promote_for_organization(12, budget=1) == 0

    assert not m_dispatch.called
    m_limiter.release.assert_called_once_with("12", str(job.id))


@mock.patch.object(queueing, "dispatch_job")
@mock.patch.object(queueing, "AgentKVConcurrencyLimiter")
@mock.patch.object(AgentKVJob, "objects")
def test_a_slot_another_promoter_holds_is_not_released(m_objects, m_limiter, m_dispatch):
    """The ZSET member is the job id and `ZADD` is idempotent on it, so a
    second promoter racing the same queued job adds no capacity. Releasing
    then removes the WINNER's member: its job runs and bills holding no slot,
    the organisation's count reads one low, and the next submit is admitted
    over the ceiling. It compounds.
    """
    held, free = _queued_job(), _queued_job()
    qs = _wire_candidates(m_objects, [held, free])
    qs.update.return_value = 1
    m_limiter.acquire_slot.side_effect = [
        SlotDecision(acquired=False, limit_type="already_held"),
        SlotDecision(acquired=True),
    ]

    # The second job IS promoted: another promoter holding the first says
    # nothing about capacity, so this must not stop the loop the way a
    # ceiling refusal does.
    assert queueing.promote_for_organization(12, budget=2) == 1

    assert not m_limiter.release.called
    assert [c.args[0].id for c in m_dispatch.call_args_list] == [free.id]


@mock.patch.object(queueing, "dispatch_job")
@mock.patch.object(queueing, "AgentKVConcurrencyLimiter")
@mock.patch.object(AgentKVJob, "objects")
def test_promotion_stops_at_the_first_refusal(m_objects, m_limiter, m_dispatch):
    """A refusal means there is no capacity, so the next job would be refused
    for the same reason. Walking the rest of the queue would be one Redis
    round trip per job for nothing.
    """
    jobs = [_queued_job(), _queued_job(), _queued_job()]
    qs = _wire_candidates(m_objects, jobs)
    qs.update.return_value = 1
    m_limiter.acquire_slot.side_effect = [
        SlotDecision(acquired=True),
        SlotDecision(acquired=False, limit_type="organization", limit=1),
        SlotDecision(acquired=True),
    ]

    assert queueing.promote_for_organization(12, budget=3) == 1
    assert m_limiter.acquire_slot.call_count == 2
    assert m_dispatch.call_count == 1


@mock.patch.object(queueing, "dispatch_job")
@mock.patch.object(queueing, "AgentKVConcurrencyLimiter")
@mock.patch.object(AgentKVJob, "objects")
def test_promotion_is_oldest_first(m_objects, m_limiter, m_dispatch):
    """FIFO, so a caller's first file is not starved by their latest."""
    qs = _wire_candidates(m_objects, [])
    m_limiter.acquire_slot.return_value = SlotDecision(acquired=True)

    queueing.promote_for_organization(12, budget=1)

    qs.order_by.assert_called_once_with("created_at")


@mock.patch.object(AgentKVJob, "mark_terminal")
@mock.patch.object(queueing, "dispatch_job", side_effect=RuntimeError("queue full"))
@mock.patch.object(queueing, "AgentKVConcurrencyLimiter")
@mock.patch.object(AgentKVJob, "objects")
def test_a_failed_promotion_terminalizes_and_releases(
    m_objects, m_limiter, m_dispatch, m_mark
):
    """The payload is already cleared by the claim, so the job cannot be
    promoted again -- which is right: a dispatch failure is terminal on the
    submit path too. But the slot must come back.
    """
    job = _queued_job()
    qs = _wire_candidates(m_objects, [job])
    qs.update.return_value = 1
    m_limiter.acquire_slot.return_value = SlotDecision(acquired=True)

    assert queueing.promote_for_organization(12, budget=1) == 0

    assert m_mark.called
    assert m_mark.call_args.args[2] == JobStatus.FAILED
    m_limiter.release.assert_called_once_with("12", str(job.id))


@mock.patch.object(
    queueing, "promote_for_organization", side_effect=RuntimeError("redis gone")
)
def test_promote_after_release_never_raises(m_promote):
    """It runs in finalize's `finally`. A failure to drain someone else's
    backlog must not turn a completed job into an error the caller sees.
    """
    assert queueing.promote_after_release(12) == 0


# ---------------------------------------------------------------------------
# The queue bound. Without it a batch submitted into a saturated organisation
# sits until the result TTL reaps it, with the caller told nothing.
# ---------------------------------------------------------------------------
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "objects")
def test_expired_queued_jobs_are_failed_with_their_own_reason(m_objects, m_mark):
    job = _queued_job()
    _wire_candidates(m_objects, [job])
    frozen = timezone.now()

    with mock.patch.object(timezone, "now", return_value=frozen):
        assert queueing.fail_expired_queued_jobs() == 1

    kwargs = m_objects.filter.call_args.kwargs
    assert kwargs["created_at__lt"] == frozen - timedelta(
        seconds=settings.AGENT_KV_MAX_QUEUE_WAIT_SECONDS
    )
    for key, value in queueing.QUEUED.items():
        assert kwargs[key] == value
    # Its own message, not phase 1's "never dispatched" -- which would send an
    # operator hunting for a lost dispatch that never happened.
    assert m_mark.call_args.kwargs["error"] == queueing.QUEUE_TIMEOUT_ERROR
    # Re-checked in the UPDATE: a job promoted between the select and the write
    # must not be failed out from under its executor.
    assert m_mark.call_args.kwargs["require"] == queueing.QUEUED


# ---------------------------------------------------------------------------
# The interaction that would have shipped broken.
# ---------------------------------------------------------------------------
def test_the_never_dispatched_sweep_does_not_select_queued_jobs():
    """A queued row is PENDING with no `dispatched_at` -- identical to a job
    whose dispatch was lost. Without the payload clause, phase 1 would
    force-fail every queued job one grace period after it was accepted: the
    queue would work for an hour and then start killing its own backlog.
    """
    assert maintenance._NEVER_DISPATCHED["dispatch_payload__isnull"] is True
    assert queueing.QUEUED["dispatch_payload__isnull"] is False


def test_the_two_predicates_cannot_both_match_a_row():
    """Stuck and queued must be disjoint, or the two phases fight over a job."""
    overlapping = [
        k
        for k in set(maintenance._NEVER_DISPATCHED) & set(queueing.QUEUED)
        if maintenance._NEVER_DISPATCHED[k] != queueing.QUEUED[k]
    ]
    assert overlapping == ["dispatch_payload__isnull"]


@mock.patch.object(queueing, "promote_all_organizations", return_value=0)
@mock.patch.object(queueing, "fail_expired_queued_jobs", return_value=0)
def test_the_sweep_expires_before_it_promotes(m_expire, m_promote):
    """Otherwise a tick can promote a job it is about to fail for having waited
    too long -- dispatching billable work and then terminalizing it.
    """
    order = []
    m_expire.side_effect = lambda: order.append("expire") or 0
    m_promote.side_effect = lambda: order.append("promote") or 0

    with mock.patch.object(AgentKVJob, "objects") as m_objects:
        qs = mock.MagicMock()
        qs.order_by.return_value.__getitem__.return_value = []
        qs.filter.return_value = qs
        m_objects.filter.return_value = qs
        maintenance.run_sweep()

    assert order == ["expire", "promote"]


def test_the_payload_holds_only_what_the_row_cannot_supply():
    """`extractor`, `adapters` and `custom_data` are already columns. Storing
    them here too would give one fact two sources.
    """
    payload = queueing.payload_for({"keys": []}, {"page_start": 1})
    assert set(payload) == {"schema", "options"}


def test_the_queue_wait_budget_admits_a_full_batch_draining_at_worst_case():
    """The budget must exceed how long a legitimate full batch takes to drain.

    The queue advances one job per completion, so the tail of a
    `MAX_FILES_ALLOWED`-file batch waits `ceil(MAX_FILES_ALLOWED / ceiling)`
    extraction cycles, and one agentic extraction is sanctioned up to
    `EXECUTOR_TASK_TIME_LIMIT` (3600s, `workers/sample.env`) because it runs
    LLM inference.

    At the previous value -- one hour, inherited from
    `AGENT_KV_SWEEP_GRACE_SECONDS`, an unrelated knob -- the tail of the
    feature's own headline case was failed whenever a document took longer
    than ten minutes, while capacity was draining normally.

    Fails if any of the three is changed without the others being considered.
    """
    import math

    from django.conf import settings

    from agent_kv.execution_serializers import SubmitSerializer

    per_extraction = 3600  # EXECUTOR_TASK_TIME_LIMIT
    cycles = math.ceil(SubmitSerializer.MAX_FILES_ALLOWED / 5)

    assert settings.AGENT_KV_MAX_QUEUE_WAIT_SECONDS >= cycles * per_extraction, (
        f"a full batch can legitimately need {cycles * per_extraction}s to "
        f"drain, but the budget is {settings.AGENT_KV_MAX_QUEUE_WAIT_SECONDS}s"
    )


def test_the_sweep_considers_organisations_oldest_queue_first():
    """An unordered `LIMIT` is not a fair slice.

    `promote_all_organizations` takes the first `_PROMOTE_ORG_LIMIT`
    organisations with queued work. Without an ORDER BY, Postgres may return
    any 100 of them and tends to return the same ones tick after tick, so
    past 100 backlogged organisations the unlucky remainder is never promoted
    and fails on the queue-wait budget while capacity sits free.

    Two assertions, because either alone leaves the mutant alive: that the
    production call chain orders, and that ordering that way reaches the SQL.
    """
    from django.db.models import Min

    with mock.patch.object(AgentKVJob, "objects") as m_objects, mock.patch.object(
        queueing, "promote_for_organization", return_value=0
    ):
        annotated = m_objects.filter.return_value.values.return_value.annotate
        annotated.return_value.order_by.return_value.values_list.return_value.__getitem__.return_value = []
        queueing.promote_all_organizations()

    # What the production code actually asked the database for.
    annotated.return_value.order_by.assert_called_once_with("oldest")
    assert "organization_id" in m_objects.filter.return_value.values.call_args.args
    assert set(annotated.call_args.kwargs) == {"oldest"}

    # And that ordering that way is an ORDER BY on the aggregate, not on a
    # column that happens to be named `oldest`.
    sql = str(
        AgentKVJob.objects.filter(**queueing.QUEUED)
        .values("organization_id")
        .annotate(oldest=Min("created_at"))
        .order_by("oldest")
        .query
    ).upper()
    assert "ORDER BY" in sql, "an unordered slice lets Postgres starve an org"
    assert "MIN(" in sql, "ordered by the org's oldest queued job, not by id"


def test_the_two_sweep_budgets_are_separate_constants():
    """One constant for both read as "100 promotions per tick" while
    permitting 100 organisations x 100 jobs. They are named apart so the real
    bound on a tick is visible where it is set.
    """
    assert queueing._PROMOTE_ORG_LIMIT != queueing._PROMOTE_PER_ORG_LIMIT
    assert not hasattr(queueing, "_PROMOTE_BATCH_LIMIT")


@mock.patch.object(queueing, "dispatch_job")
@mock.patch.object(queueing, "AgentKVConcurrencyLimiter")
@mock.patch.object(AgentKVJob, "objects")
def test_the_sweep_gives_each_organisation_the_per_org_budget(
    m_objects, m_limiter, m_dispatch
):
    """Not the organisation budget -- passing the wrong one of the two is the
    mistake splitting them was meant to prevent.
    """
    m_objects.filter.return_value.values.return_value.annotate.return_value.order_by.return_value.values_list.return_value.__getitem__.return_value = [
        7
    ]
    with mock.patch.object(queueing, "promote_for_organization", return_value=0) as m_p:
        queueing.promote_all_organizations()

    assert m_p.call_args.kwargs["budget"] == queueing._PROMOTE_PER_ORG_LIMIT


def test_a_terminal_transition_clears_the_dispatch_payload():
    """The queue's work item is dead weight on a terminal row, and it is the
    largest column on it -- the caller's whole extractor schema.

    The queue's own claim (`update(dispatch_payload=None)`) covers a job that
    gets promoted. A queued job that is CANCELLED or times out never runs it,
    which is exactly the case that would keep the payload for the row's full
    audit lifetime.
    """
    with mock.patch.object(AgentKVJob, "objects") as m_objects:
        chain = m_objects.filter.return_value.exclude.return_value
        chain.update.return_value = 1
        AgentKVJob.mark_terminal(uuid.uuid4(), 12, JobStatus.CANCELLED)

    assert chain.update.call_args.kwargs["dispatch_payload"] is None


def _accept(accepted_any=False, **over):
    """Run the single-document acceptance path with the slot decision stubbed.

    The refusal happens before the row is saved and before anything is
    staged, so nothing here needs a database.
    """
    from agent_kv.models import AgentKVKey

    # A real (unsaved) key: `AgentKVJob.api_key` is a FK and refuses a mock.
    key = AgentKVKey(organization_id=12)
    hitl = mock.MagicMock(queue_name="", rules=None, packet_id="", push_decision="")
    v = {
        "webhook_url": "",
        "custom_data": None,
        "tags": [],
        "extractors": [{"adapters": {}, "name": "kv"}],
    }
    v.update(over)
    return ev._accept_one_file(
        agent_kv_key=key,
        org_id="org1",
        v=v,
        entry={"adapters": {}, "name": "kv"},
        options={},
        hitl=hitl,
        spec={},
        batch_id=None,
        accepted_any=accepted_any,
    )


def test_the_kill_switch_restores_the_pre_queueing_refusal(settings):
    """`AGENT_KV_QUEUEING_ENABLED=False` must 429, not accept-then-fail.

    This is the rollback lever, and it exists because rolling the CODE back is
    lossy: the old `_NEVER_DISPATCHED` predicate has no
    `dispatch_payload__isnull` clause, so the old sweep force-fails every
    already-queued job as "never dispatched". The documented order is
    disable, drain, deploy.

    The alternatives are not levers: `AGENT_KV_MAX_QUEUE_WAIT_SECONDS=0` still
    returns 202 `"queued": true` and fails the job at the next tick, and
    raising `AGENT_KV_CONCURRENT_LIMIT` removes the ceiling rather than the
    queue.
    """
    from agent_kv.exceptions import ConcurrencyLimited

    settings.AGENT_KV_QUEUEING_ENABLED = False
    refused = SlotDecision(acquired=False, limit_type="organization")

    with mock.patch.object(
        ev.AgentKVConcurrencyLimiter, "acquire_slot", return_value=refused
    ):
        with pytest.raises(ConcurrencyLimited) as exc:
            _accept()

    assert exc.value.status_code == 429
    assert exc.value.detail.code == "org_concurrency_limit_exceeded"


def test_the_platform_ceiling_gets_its_own_code(settings):
    """The two ceilings need opposite client responses -- retry versus back
    off -- and used to be distinguishable only by the message text.
    """
    from agent_kv.exceptions import ConcurrencyLimited

    settings.AGENT_KV_QUEUEING_ENABLED = False
    refused = SlotDecision(acquired=False, limit_type="platform")

    with mock.patch.object(
        ev.AgentKVConcurrencyLimiter, "acquire_slot", return_value=refused
    ):
        with pytest.raises(ConcurrencyLimited) as exc:
            _accept()

    assert exc.value.detail.code == "platform_concurrency_limit_exceeded"


def test_a_refusal_mid_batch_does_not_429_the_whole_request(settings):
    """A batch with an already-accepted file reports this file's error and
    keeps the rest, exactly as the limiter-unavailable branch beside it does.
    """
    settings.AGENT_KV_QUEUEING_ENABLED = False
    refused = SlotDecision(acquired=False, limit_type="organization")

    with mock.patch.object(
        ev.AgentKVConcurrencyLimiter, "acquire_slot", return_value=refused
    ):
        outcome = _accept(accepted_any=True)

    assert outcome["queued"] is False
    assert "concurrent job limit" in outcome["error"]


def test_queueing_is_on_by_default():
    """The switch is the rollback, not the feature's gate: a deployment that
    sets nothing gets queueing.
    """
    assert settings.AGENT_KV_QUEUEING_ENABLED is True
