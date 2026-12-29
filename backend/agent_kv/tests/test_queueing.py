"""Server-side queueing: promotion, the atomic claim, and the queue bound.

The ceiling used to REFUSE the sixth concurrent submit. It now accepts it and
leaves it `PENDING` with its dispatch payload, and a promoter dispatches it
when a slot frees. These pin the parts that are not obvious from reading it:
that two promoters cannot dispatch one job twice, that a lost claim gives the
slot back, that the queue is bounded, and that the sweep's never-dispatched
phase no longer eats the queue.
"""

import contextlib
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
from django.db.models.functions import Coalesce  # noqa: E402
from django.test import override_settings  # noqa: E402
from django.utils import timezone  # noqa: E402

import pytest  # noqa: E402

from agent_kv import execution_views as ev  # noqa: E402
from agent_kv import queue_bounds  # noqa: E402
from agent_kv import maintenance, multi, queueing  # noqa: E402
from agent_kv.models import AgentKVJob, JobStatus  # noqa: E402
from agent_kv.rate_limiter import SlotDecision  # noqa: E402


@pytest.fixture(autouse=True)
def _org_ceiling_from_settings():
    """Resolve every organisation's ceiling to the installation default.

    `queue_has_room` and `fail_expired_queued_jobs` now derive their bounds
    from the ORGANISATION's ceiling, because an `AgentKVOrganizationRateLimit`
    row may lower it -- so both read `_org_limit`, which queries that row.
    These tests mock `AgentKVJob.objects` but have no database, so the
    collaborator is declared here rather than left to hit one.

    Declaring it at the default is what keeps the tests below testing what
    they were written to test. The per-org behaviour this replaced them for
    has its own tests, which set a DIFFERENT ceiling on purpose -- see
    `test_the_bounds_follow_a_per_org_ceiling`.
    """
    with mock.patch(
        "agent_kv.queueing._org_limit",
        side_effect=lambda org_id, **kw: settings.AGENT_KV_CONCURRENT_LIMIT,
    ) as m:
        yield m


@contextlib.contextmanager
def _terminal_write_without_a_database():
    """`mark_terminal` opens a transaction and notifies (main, #2653).

    The tests below mock `AgentKVJob.objects` and have no database, so the real
    `atomic()` raises before the UPDATE they are asserting on ever runs.
    Stubbing the three collaborators keeps the assertion on the write itself
    rather than giving this whole file a database it does not otherwise need --
    the notification behaviour has its own suite, against a real one.
    """
    with (
        mock.patch(
            "agent_kv.models.transaction.atomic", lambda: contextlib.nullcontext()
        ),
        mock.patch("agent_kv.models.transaction.get_rollback", return_value=False),
        mock.patch("agent_kv.notifications.notify_terminal"),
    ):
        yield


def _queued_job(**kw):
    j = mock.MagicMock()
    j.id = kw.get("id", uuid.uuid4())
    j.organization_id = kw.get("organization_id", 12)
    j.extractor = "kv"
    j.is_multi = False
    j.adapters = {"llm": "x"}
    j.custom_data = None
    j.dispatch_payload = kw.get(
        "dispatch_payload", {"schema": {"keys": []}, "options": {"page_start": 1}}
    )
    # A REAL timestamp, not a MagicMock: `fail_expired_queued_jobs` compares it
    # against this organisation's own budget, and a MagicMock comparison is
    # truthy, so every job would read as still-waiting and the expiry tests
    # would pass against a sweep that failed nothing. Default is far past any
    # budget, which is what these fakes are for; pass `created_at` to place a
    # job inside one.
    j.created_at = kw.get(
        "created_at", timezone.now() - timedelta(seconds=365 * 24 * 3600)
    )
    # Real for the same reason, and NULL by default because that is what a
    # queued single-extractor job carries: it joined the queue at submit, so
    # `created_at` is already its "waiting since". Only a follower refused a
    # slot has this set, and left as a MagicMock it would shadow `created_at`
    # in that comparison and read as still-waiting for every shape.
    j.queued_at = kw.get("queued_at", None)
    # Real for the same reason -- `expires_at < now` against a MagicMock
    # raises TypeError, and these fakes drove ten such failures.
    #
    # Future by default, and NOT derived from `created_at`, deliberately: the
    # default `created_at` is a year old so that the WAIT-BUDGET arm fires,
    # and a row that old would really be past its 7-day TTL, which would send
    # every one of these tests down the TTL branch instead. The two clocks are
    # set independently here so each test exercises the arm it is about; the
    # TTL arm has its own tests
    # (`test_a_ttl_expired_queued_job_is_failed_even_under_the_master_stop`).
    j.expires_at = kw.get(
        "expires_at", timezone.now() + timedelta(seconds=365 * 24 * 3600)
    )
    return j


def _wire_candidates(m_objects, jobs):
    """`filter(...).exclude(...).order_by(...)[:n]` -> the given jobs.

    The `exclude` is the expiry guard, and it is in BOTH chains -- the select
    and the claim -- so it returns the same queryset either way and every
    assertion below still reads off `qs`.
    `test_an_expired_row_is_excluded_from_both_the_select_and_the_claim` is
    what pins what it excludes.
    """
    qs = mock.MagicMock()
    qs.exclude.return_value = qs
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
    # Claiming IS clearing the payload AND stamping the dispatch: that is what
    # makes it one statement, and the stamp is what keeps the claimed row from
    # matching `maintenance._NEVER_DISPATCHED` until `_record_dispatch` runs.
    qs.update.assert_called_once()
    claim = qs.update.call_args.kwargs
    assert claim["dispatch_payload"] is None
    assert claim["dispatched_at"] is not None
    assert set(claim) == {"dispatch_payload", "dispatched_at"}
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
def test_a_job_terminalized_before_its_enqueue_gives_the_slot_back(
    m_objects, m_limiter, m_dispatch
):
    """`dispatch_job` returning False is a cancel that won the race.

    The claim above stamps `dispatched_at` BEFORE dispatching, and
    `_never_dispatched` reads that column -- so the cancel concluded a
    dispatch was in flight and left the release to a finalize. Nothing was
    enqueued, so no finalize ever comes: this loop is the only thing that can
    free the slot before the six-hour TTL.

    Fails if the promoter treats a no-op return as a dispatch.
    """
    job = _queued_job()
    qs = _wire_candidates(m_objects, [job])
    qs.update.return_value = 1
    m_limiter.acquire_slot.return_value = SlotDecision(acquired=True)
    m_dispatch.return_value = False

    # Not counted: `promoted` is what the sweep reports as queue progress.
    assert queueing.promote_for_organization(12, budget=1) == 0

    assert m_dispatch.called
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


@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(queueing, "dispatch_terminal_webhook")
@mock.patch.object(queueing, "dispatch_job", side_effect=RuntimeError("queue full"))
@mock.patch.object(queueing, "AgentKVConcurrencyLimiter")
@mock.patch.object(AgentKVJob, "objects")
def test_a_failed_promotion_sends_the_terminal_webhook(
    m_objects, m_limiter, m_dispatch, m_hook, m_mark
):
    """This call terminalized the job, so this call owes the terminal POST.

    The caller already holds a 202 for it and, if they are webhook-driven, is
    not polling. The dispatch never reached a worker, so nothing downstream
    will send it either -- the notification exists only here.
    """
    job = _queued_job()
    qs = _wire_candidates(m_objects, [job])
    qs.update.return_value = 1
    m_limiter.acquire_slot.return_value = SlotDecision(acquired=True)

    assert queueing.promote_for_organization(12, budget=1) == 0

    m_hook.assert_called_once_with(job, "failed")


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
def _wire_expiry(m_objects, rows, org_id=12):
    """Route `fail_expired_queued_jobs`'s three selects onto scripted results.

    In order: the global TTL select, the organisation select inside
    `_over_budget_rows`, and that organisation's own rows at its own cutoff.
    The TTL select returns nothing, so every row here arrives by the budget
    arm -- which is what makes the `QUEUE_TIMEOUT_ERROR` assertions meaningful.
    `filter(id=...)` is `_drop_staged_input`'s and is not one of the three.
    """
    predicates = []

    def route(*args, **kwargs):
        qs = mock.MagicMock()
        # The budget arms are `filter(...).exclude(id__in=...)...`: the TTL arm's
        # rows are excluded there, so the chain has to come back to `qs` or the
        # scripted result below is attached to the wrong mock.
        qs.exclude.return_value = qs
        if kwargs:
            return qs
        predicates.append(args)
        if len(predicates) == 1:
            qs.order_by.return_value.__getitem__.return_value = []
        elif len(predicates) == 2:
            (
                qs.values.return_value.annotate.return_value.order_by.return_value.values_list.return_value.__getitem__.return_value
            ) = [org_id]
        else:
            qs.order_by.return_value.__getitem__.return_value = list(rows)
        return qs

    m_objects.filter.side_effect = route


@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "objects")
def test_expired_queued_jobs_are_failed_with_their_own_reason(m_objects, m_mark):
    job = _queued_job()
    _wire_expiry(m_objects, rows=[job])
    frozen = timezone.now()

    with mock.patch.object(timezone, "now", return_value=frozen):
        assert queueing.fail_expired_queued_jobs() == 1

    # call_args_list[0], not call_args: `_drop_staged_input` calls
    # `filter(id=...)` afterwards, so `call_args` is ITS kwargs and this
    # assertion read a KeyError rather than the cutoff it names.
    # The NARROWEST budget any organisation could have, not the installation
    # setting: a rate-limit row lowering a tenant's ceiling RAISES that
    # tenant's budget, so selecting on the installation value would fail jobs
    # that were draining normally. Each candidate is re-checked against its
    # own budget in the loop -- see `test_a_low_ceiling_org_is_not_expired_early`.
    cutoff = frozen - timedelta(
        seconds=min(
            settings.AGENT_KV_MAX_QUEUE_WAIT_SECONDS,
            queue_bounds.wait_budget_seconds(queue_bounds.MAX_FILES_PER_SUBMIT),
        )
    )
    # The whole predicate is one positional `Q`, and BOTH arms are asserted
    # with the clock each one carries. They are different columns on purpose:
    # a queued job joined the queue at `created_at`, while a follower was
    # merely waiting for its leader until the refusal stamped `queued_at`.
    # Charging a follower from `created_at` billed its leader's OCR pass
    # against the queue budget and terminalized healthy jobs mid-run.
    from django.db.models import Q

    # TWO queries, not one four-arm predicate. The TTL arm is global -- it
    # needs no per-organisation lookup and the master stop does not remove it.
    # The budget arms are selected PER ORGANISATION against that
    # organisation's own cutoff, because one global slice taken at the
    # narrowest budget fills with rows that are inside their own and are then
    # skipped, so a few slow-ceiling tenants can starve the phase entirely.
    (ttl_predicate,) = m_objects.filter.call_args_list[0].args
    assert ttl_predicate == (
        Q(**queueing.QUEUED, expires_at__lt=frozen)
        | Q(**queueing.WAITING_FOLLOWER, expires_at__lt=frozen)
    )
    # The narrowest budget still decides which organisations are worth a
    # lookup, and both arms carry the clock each one needs: a queued job
    # joined the queue at `created_at`, a follower only once a refusal stamped
    # `queued_at`. Charging a follower from `created_at` billed its leader's
    # OCR pass against the queue budget and terminalized healthy jobs mid-run.
    (org_predicate,) = m_objects.filter.call_args_list[1].args
    assert org_predicate == (
        Q(**queueing.QUEUED, created_at__lt=cutoff)
        | Q(**queueing.WAITING_FOLLOWER, queued_at__lt=cutoff)
    )
    # Then that organisation's own rows, at ITS budget -- here the same figure,
    # since the test organisation has no rate-limit row.
    (row_predicate,) = m_objects.filter.call_args_list[2].args
    assert row_predicate == (
        Q(organization_id=12)
        & (
            Q(**queueing.QUEUED, created_at__lt=cutoff)
            | Q(**queueing.WAITING_FOLLOWER, queued_at__lt=cutoff)
        )
    )
    # Its own message, not phase 1's "never dispatched" -- which would send an
    # operator hunting for a lost dispatch that never happened.
    assert m_mark.call_args.kwargs["error"] == queueing.QUEUE_TIMEOUT_ERROR
    # Re-checked in the UPDATE: a job promoted between the select and the write
    # must not be failed out from under its executor.
    # The row under test carries a `dispatch_payload`, so it is the queued arm
    # that must be re-checked. A follower gets `WAITING_FOLLOWER` instead --
    # passing `QUEUED` there asserts a payload a child never has, matches zero
    # rows, and the follower is re-read every tick and never failed.
    assert m_mark.call_args.kwargs["require"] == queueing.QUEUED


# ---------------------------------------------------------------------------
# Lazy follower slots. A follower does nothing until its OCR leader finishes,
# so it takes its slot at dispatch rather than at submit.
# ---------------------------------------------------------------------------
@mock.patch.object(multi, "dispatch_job")
@mock.patch.object(multi, "AgentKVConcurrencyLimiter")
@mock.patch.object(AgentKVJob, "objects")
def test_a_follower_refused_a_slot_gives_its_claim_back(m_objects, m_limiter, m_dispatch):
    """Otherwise the follower is stranded, silently and permanently.

    `_release_followers` and `sweep_waiting_followers` both select on
    `task_id IS NULL`. The claim writes a `task_id`; if a refused slot leaves
    it written, the row stops matching the only two things that would ever
    retry it, and `_waiting_child_excluded` keeps the abandoned sweep off it
    while its parent is live.

    Fails if the claim is not rolled back.
    """
    parent = mock.Mock(id=uuid.uuid4(), hitl_queue_name="", hitl_packet_id="")
    # `expires_at` is set on every real row at creation, and `dispatch_child`
    # reads it to refuse a follower whose result window has closed. These
    # followers are inside theirs.
    child = mock.Mock(
        id=uuid.uuid4(),
        organization_id=12,
        dispatch_spec={},
        expires_at=timezone.now() + timedelta(days=7),
    )
    m_objects.filter.return_value.update.return_value = 1  # the claim lands
    m_limiter.acquire_slot.return_value = SlotDecision(acquired=False)

    assert multi.dispatch_child(child, parent=parent) is False

    assert not m_dispatch.called
    # The LAST update is the rollback, and it is guarded on our own claim so a
    # concurrent winner's id is never cleared.
    update_kwargs = m_objects.filter.return_value.update.call_args.kwargs
    assert set(update_kwargs) == {"task_id", "queued_at"}
    assert update_kwargs["task_id"] is None
    # The refusal is also what starts this follower's wait-budget clock, and
    # `Coalesce` keeps the FIRST refusal's stamp: every release and every
    # sweep tick retries a starved follower, so overwriting it each time would
    # reset the budget and put the bound permanently out of reach.
    stamp = update_kwargs["queued_at"]
    assert isinstance(stamp, Coalesce)
    assert stamp.source_expressions[0].name == "queued_at"
    assert m_objects.filter.call_args.kwargs["id"] == child.id
    assert "task_id" in m_objects.filter.call_args.kwargs


@mock.patch.object(multi, "dispatch_job", return_value=False)
@mock.patch.object(multi, "AgentKVConcurrencyLimiter")
@mock.patch.object(AgentKVJob, "objects")
def test_a_child_whose_enqueue_did_not_land_gives_its_slot_back(
    m_objects, m_limiter, m_dispatch
):
    """`dispatch_job` answers False when the row went terminal between the
    claim and the enqueue, so nothing ran and nothing will call back.

    THIS call took the slot, so this call hands it back -- the cancel that
    terminalized the row ran before the acquisition and had nothing to
    release. Ignoring the answer instead leaks a slot per cancelled child and
    counts a child that never ran as dispatched.
    """
    parent = mock.Mock(id=uuid.uuid4(), hitl_queue_name="", hitl_packet_id="")
    # `expires_at` is set on every real row at creation, and `dispatch_child`
    # reads it to refuse a follower whose result window has closed. These
    # followers are inside theirs.
    child = mock.Mock(
        id=uuid.uuid4(),
        organization_id=12,
        dispatch_spec={},
        expires_at=timezone.now() + timedelta(days=7),
    )
    m_objects.filter.return_value.update.return_value = 1  # the claim lands
    m_limiter.acquire_slot.return_value = SlotDecision(acquired=True)

    assert multi.dispatch_child(child, parent=parent) is False

    m_limiter.release.assert_called_once_with(
        str(child.organization_id), str(child.id)
    )


@mock.patch.object(multi, "dispatch_job")
@mock.patch.object(multi, "AgentKVConcurrencyLimiter")
@mock.patch.object(AgentKVJob, "objects")
def test_a_leader_whose_slot_the_caller_holds_is_not_acquired_twice(
    m_objects, m_limiter, m_dispatch
):
    """The submit path takes the leader's slot before it stages anything, so a
    saturated organisation is refused before any work is done. Acquiring again
    here would run the ceiling check against a slot this job already holds.

    Fails if `slot_held` stops being honoured.
    """
    parent = mock.Mock(id=uuid.uuid4(), hitl_queue_name="", hitl_packet_id="")
    # `expires_at` is set on every real row at creation, and `dispatch_child`
    # reads it to refuse a follower whose result window has closed. These
    # followers are inside theirs.
    child = mock.Mock(
        id=uuid.uuid4(),
        organization_id=12,
        dispatch_spec={},
        expires_at=timezone.now() + timedelta(days=7),
    )
    m_objects.filter.return_value.update.return_value = 1
    m_dispatch.return_value = True

    assert multi.dispatch_child(child, parent=parent, slot_held=True) is True

    assert not m_limiter.acquire_slot.called
    assert m_dispatch.called


@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "objects")
def test_an_expired_follower_is_rechecked_under_the_arm_that_selected_it(
    m_objects, m_mark
):
    """A follower carries `dispatch_spec`, never `dispatch_payload`.

    `require=QUEUED` asserts a payload it does not have, so the guarded UPDATE
    matches zero rows: the follower is read on every tick, failed on none, and
    waits for a slot forever while the caller is told nothing. The whole point
    of bounding a lazily-slotted follower's wait is lost silently.

    Fails if the `require=` is not chosen per row.
    """
    follower = _queued_job(dispatch_payload=None)
    _wire_candidates(m_objects, [follower])

    assert queueing.fail_expired_queued_jobs() == 1

    assert m_mark.call_args.kwargs["require"] == queueing.WAITING_FOLLOWER
    assert m_mark.call_args.kwargs["require"] != queueing.QUEUED


def test_the_waiting_follower_predicate_cannot_match_an_ordinary_queued_job():
    """The two expiry arms must stay disjoint.

    A queued job carries a `dispatch_payload` and a follower never does, so the
    arm that selected a row is the one its UPDATE re-checks. Were they
    overlapping, `fail_expired_queued_jobs` could select a row under one and
    re-check it under the other, which matches nothing and fails it never.
    """
    assert queueing.WAITING_FOLLOWER["parent__isnull"] is False
    assert queueing.WAITING_FOLLOWER["task_id__isnull"] is True
    # The distinguishing column, and the one the `require=` choice reads.
    assert "dispatch_payload__isnull" not in queueing.WAITING_FOLLOWER
    assert queueing.QUEUED["dispatch_payload__isnull"] is False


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

    Fails if `MAX_FILES_ALLOWED` or the extraction constant moves without the
    other being considered.
    """
    import math

    from django.conf import settings

    from agent_kv.execution_serializers import SubmitSerializer

    # THE LOAD-BEARING ASSERTION, and the only independent copy of the executor
    # limit in the backend.
    #
    # Everything below it is an IDENTITY, which is why this line has to exist.
    # `AGENT_KV_MAX_QUEUE_WAIT_SECONDS` is `wait_budget_seconds(ceiling)` =
    # `ceil(32 / ceiling) * WORST_CASE_EXTRACTION_SECONDS`, so reading the
    # constant for `per_extraction` below makes both sides `cycles * W` for
    # every W -- and reading the ceiling from settings makes the ceiling axis an
    # identity too. The inequality then holds at every value of both and pins
    # neither. Only this line fails when the constant drifts from the executor
    # limit it is supposed to track.
    assert queue_bounds._WORST_CASE_DEFAULT_SECONDS == 3600, (
        "WORST_CASE_EXTRACTION_SECONDS must track EXECUTOR_TASK_TIME_LIMIT "
        "(3600s, workers/sample.env). Lowering it shortens every queue wait "
        "budget below what one sanctioned extraction may take, so the tail of a "
        "full batch is FAILED and its documents deleted while capacity drains "
        "normally."
    )

    per_extraction = queue_bounds.WORST_CASE_EXTRACTION_SECONDS
    # The live cap is the serializer's, not `queue_bounds`' restatement of it:
    # this fails at 48 and 64 files.
    cycles = math.ceil(
        SubmitSerializer.MAX_FILES_ALLOWED / settings.AGENT_KV_CONCURRENT_LIMIT
    )

    assert settings.AGENT_KV_MAX_QUEUE_WAIT_SECONDS >= cycles * per_extraction, (
        f"a full batch can legitimately need {cycles * per_extraction}s to "
        f"drain, but the budget is {settings.AGENT_KV_MAX_QUEUE_WAIT_SECONDS}s"
    )
    # The two constants must agree about the batch size as well -- `queue_bounds`
    # restates `MAX_FILES_ALLOWED` because importing the serializer would import
    # Django into the settings module.
    assert queue_bounds.MAX_FILES_PER_SUBMIT == SubmitSerializer.MAX_FILES_ALLOWED


@pytest.mark.parametrize("failing", ["queue_expired", "promoted"])
def test_the_sweep_keeps_its_counts_when_a_late_phase_fails(failing):
    """`run_sweep`'s return value is the only record of what earlier phases did.

    A transient failure in phase 4 or 5 propagating out of `run_sweep` makes
    `SweepView` answer 500 and discards the dict -- so the rows the earlier
    phases already terminalized and the slots they already released are
    counted and then lost before any caller sees them.

    Parametrized over WHICH of the two fails, because they are guarded
    separately: a patch with a bare `return_value` cannot raise, so it pins
    neither `try/except`. Phase 0 carries a non-zero count so that "the
    earlier phases survived" asserts a VALUE -- checking the keys are merely
    present passes just as well on a dict of zeros.
    """
    counts = {"queue_expired": 7, "promoted": 4}
    boom = RuntimeError("statement cancelled")
    survivor = "promoted" if failing == "queue_expired" else "queue_expired"

    with (
        mock.patch.object(multi, "sweep_waiting_followers", return_value=3),
        mock.patch.object(
            queueing,
            "fail_expired_queued_jobs",
            side_effect=boom if failing == "queue_expired" else None,
            return_value=counts["queue_expired"],
        ),
        mock.patch.object(
            queueing,
            "promote_all_organizations",
            side_effect=boom if failing == "promoted" else None,
            return_value=counts["promoted"],
        ),
        mock.patch.object(AgentKVJob, "objects") as m_objects,
    ):
        qs = mock.MagicMock()
        qs.order_by.return_value.__getitem__.return_value = []
        qs.filter.return_value = qs
        m_objects.filter.return_value = qs
        out = maintenance.run_sweep()

    assert out[failing] == 0, "the failing phase took the tick's counts with it"
    assert out[survivor] == counts[survivor], (
        "the other late phase was skipped; the two are guarded separately"
    )
    assert out["followers_dispatched"] == 3, (
        "phase 0's count was discarded by a later phase's failure"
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
    with (
        mock.patch.object(AgentKVJob, "objects") as m_objects,
        _terminal_write_without_a_database(),
    ):
        chain = m_objects.filter.return_value.exclude.return_value
        chain.update.return_value = 1
        AgentKVJob.mark_terminal(uuid.uuid4(), 12, JobStatus.CANCELLED)

    assert chain.update.call_args.kwargs["dispatch_payload"] is None


def _accept(accepted_any=False, spec=None, entry=None, **over):
    """Run the single-document acceptance path with the slot decision stubbed.

    Most callers exercise a refusal, which happens before the row is saved and
    before anything is staged, so nothing here needs a database -- and for those
    the default empty `spec` is never read. Pass `spec` to reach PAST that point
    (an already-uploaded document and no presigned URL is the cheap way in);
    stub `stage_input` and `save` as well, since those do touch the world, and
    pass `entry` with a `keys` member for the queued branch, which reads it.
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
        entry=entry if entry is not None else {"adapters": {}, "name": "kv"},
        options={},
        hitl=hitl,
        spec=spec if spec is not None else {},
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


def test_the_queue_has_a_depth_bound_not_just_a_wait_bound(settings):
    """`AGENT_KV_MAX_QUEUE_WAIT_SECONDS` bounds how LONG one job waits;
    nothing bounded how MANY wait.

    Accepting a job is not free: the document is staged to object storage and
    the schema persisted on the row, for work that may never run. And the
    batch body reports 202 whatever the backlog depth, so a caller submitting
    in a loop got no signal to stop. This refusal is that signal.
    """
    settings.AGENT_KV_MAX_QUEUED_PER_ORG = 3

    with mock.patch.object(queueing, "queue_depth", return_value=3):
        assert queueing.queue_has_room(12) == (False, 3)
    with mock.patch.object(queueing, "queue_depth", return_value=2):
        assert queueing.queue_has_room(12) == (True, 3)


def test_a_zero_depth_bound_disables_it(settings):
    """Unlike the per-org CONCURRENCY ceiling, `0` here cannot mean "refuse
    everything": a submit that gets a slot never joins the queue at all, so
    there is no first-job case for `0` to break. It disables the bound, as it
    does for the platform ceiling.
    """
    settings.AGENT_KV_MAX_QUEUED_PER_ORG = 0

    with mock.patch.object(queueing, "queue_depth", return_value=10**6) as m_depth:
        assert queueing.queue_has_room(12) == (True, 0)
    # And it does not even ask: the count is a query that would change nothing.
    assert not m_depth.called


def test_the_depth_is_counted_per_organisation():
    """The ceiling the queue waits on is per organisation, so one tenant's
    backlog must not refuse another tenant's submit.
    """
    with mock.patch.object(AgentKVJob, "objects") as m_objects:
        queueing.queue_depth(77)

    assert m_objects.filter.call_args.kwargs["organization_id"] == 77
    # And it counts only jobs that are actually WAITING.
    for key, value in queueing.QUEUED.items():
        assert m_objects.filter.call_args.kwargs[key] == value


def test_a_full_queue_refuses_the_submit_rather_than_accepting_it(settings):
    from agent_kv.exceptions import QueueFull

    settings.AGENT_KV_QUEUEING_ENABLED = True
    settings.AGENT_KV_MAX_QUEUED_PER_ORG = 3
    queued = SlotDecision(acquired=False, limit_type="organization")

    with mock.patch.object(
        ev.AgentKVConcurrencyLimiter, "acquire_slot", return_value=queued
    ), mock.patch.object(ev, "queue_has_room", return_value=(False, 3)):
        with pytest.raises(QueueFull):
            _accept()


def test_a_full_queue_mid_batch_reports_the_file_and_keeps_the_rest(settings):
    """Consistent with the two refusal branches beside it: a batch with an
    already-accepted file is not turned into a whole-request 429.
    """
    settings.AGENT_KV_QUEUEING_ENABLED = True
    queued = SlotDecision(acquired=False, limit_type="organization")

    with mock.patch.object(
        ev.AgentKVConcurrencyLimiter, "acquire_slot", return_value=queued
    ), mock.patch.object(ev, "queue_has_room", return_value=(False, 3)):
        outcome = _accept(accepted_any=True)

    assert outcome["queued"] is False
    assert "waiting for a concurrency slot" in outcome["error"]
    # THE NUMBER, not just the sentence. `queue_has_room` is stubbed to return
    # the bound 3, and the refusal must quote THAT -- the organisation's derived
    # bound -- rather than `settings.AGENT_KV_MAX_QUEUED_PER_ORG`, which a
    # rate-limit row may have moved away from and which would contradict the
    # refusal the caller just received. Asserting only the fixed suffix passed
    # identically against the installation default.
    assert "3 jobs waiting" in outcome["error"]


def test_a_job_that_gets_a_slot_is_not_charged_a_depth_query(settings):
    """The check is on the about-to-queue path only. A submit that gets a slot
    never joins the queue, so asking the database for a count would be a
    SELECT on every submit that changes no outcome.
    """
    settings.AGENT_KV_QUEUEING_ENABLED = True
    granted = SlotDecision(acquired=True)

    with mock.patch.object(
        ev.AgentKVConcurrencyLimiter, "acquire_slot", return_value=granted
    ), mock.patch.object(ev, "queue_has_room") as m_room, mock.patch.object(
        ev, "stage_input", side_effect=RuntimeError("stop before the database")
    ):
        # Staging is stubbed to fail, which the view handles itself; what this
        # test is about is the call that must NOT have happened before it.
        _accept()

    assert not m_room.called


@mock.patch.object(queueing, "delete_job_files", return_value=["input_ref"])
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "objects")
def test_a_timed_out_job_has_its_document_dropped(m_objects, m_mark, m_delete):
    """A job failed on the wait budget will never run, so its staged document
    is dead weight the moment FAILED is written. `run_ttl_cleanup` would
    otherwise hold it for the full AGENT_KV_RESULT_TTL_DAYS (7).
    """
    job = _queued_job()
    m_objects.filter.return_value.order_by.return_value.__getitem__.return_value = [job]

    assert queueing.fail_expired_queued_jobs() == 1

    m_delete.assert_called_once_with(job)
    # Blanked only because the delete was CONFIRMED.
    assert m_objects.filter.return_value.update.call_args.kwargs["input_ref"] == ""


@mock.patch.object(queueing, "delete_job_files", return_value=[])
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "objects")
def test_an_unconfirmed_delete_leaves_the_ref_alone(m_objects, m_mark, m_delete):
    """TTL cleanup selects candidates by `input_ref > "" OR result_ref > ""`,
    so blanking a ref whose delete FAILED drops the row out of the candidate
    set permanently and leaves the object in the bucket with nothing pointing
    at it.
    """
    job = _queued_job()
    m_objects.filter.return_value.order_by.return_value.__getitem__.return_value = [job]

    queueing.fail_expired_queued_jobs()

    assert not m_objects.filter.return_value.update.called


@mock.patch.object(queueing, "delete_job_files", side_effect=RuntimeError("bucket"))
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "objects")
def test_a_storage_failure_does_not_stop_the_expiry_sweep(
    m_objects, m_mark, m_delete, caplog
):
    """The job is still FAILED and the caller still learns why. TTL cleanup
    is the backstop for the object, so this must not abort the phase and
    leave later jobs queued forever.
    """
    import logging

    jobs = [_queued_job(), _queued_job()]
    m_objects.filter.return_value.order_by.return_value.__getitem__.return_value = jobs

    with caplog.at_level(logging.ERROR, logger=queueing.logger.name):
        assert queueing.fail_expired_queued_jobs() == 2

    assert "TTL cleanup remains the backstop" in caplog.text


def test_the_documented_429_codes_are_the_ones_the_code_raises():
    """`docs/agent-kv-api.md` §13 tells clients which `code` to branch on,
    and the whole point of splitting these was that they need opposite
    responses -- retry soon, back off, or stop submitting. A table that drifts
    from the exceptions sends a client to a branch that never fires.
    """
    import pathlib

    from agent_kv import exceptions as exc

    documented = (
        pathlib.Path(__file__).resolve().parents[3] / "docs" / "agent-kv-api.md"
    ).read_text()

    for cls in (exc.KeyRateLimited, exc.LimiterUnavailable, exc.QueueFull):
        assert cls.status_code == 429, cls.__name__
        assert f"`{cls.default_code}`" in documented, (
            f"{cls.__name__}.default_code={cls.default_code!r} is not in the "
            f"behaviour-changes table"
        )

    # `ConcurrencyLimited` is raised with a per-ceiling code rather than its
    # own default, so both forms are checked by name.
    assert exc.ConcurrencyLimited.status_code == 429
    # Full code strings. `"org_"` was satisfied by four unrelated `{org_id}`
    # path templates in the same document -- and by the wrong row itself -- so
    # it could not distinguish the row it was written to pin.
    for code in ("org_concurrency_limit_exceeded", "platform_concurrency_limit_exceeded"):
        assert code in documented


def test_the_queue_depth_bound_agrees_with_the_wait_budget():
    """The two bounds answer the same question, so they must use the same
    arithmetic.

    The queue advances one job per completion, so in
    AGENT_KV_MAX_QUEUE_WAIT_SECONDS at most `ceiling * (wait / worst-case
    extraction)` jobs can be promoted. A depth bound above that admits work the
    budget then fails hours later -- each job having already committed its
    document to object storage -- while the system drains normally. At 200
    against a 25200s budget that was ~165 of 192 for a caller doing exactly
    what the setting's own comment sanctioned.

    Floored at one full submit, so the documented maximum is never refused for
    depth.
    """
    from agent_kv.execution_serializers import SubmitSerializer

    # Reading the constant makes this an IDENTITY on the extraction axis, same
    # as the sibling test above -- the sibling carries the one assertion that
    # actually pins the constant, and this test does not duplicate it.
    worst_case_extraction_seconds = queue_bounds.WORST_CASE_EXTRACTION_SECONDS
    drainable = settings.AGENT_KV_CONCURRENT_LIMIT * (
        settings.AGENT_KV_MAX_QUEUE_WAIT_SECONDS // worst_case_extraction_seconds
    )

    assert settings.AGENT_KV_MAX_QUEUED_PER_ORG <= max(
        SubmitSerializer.MAX_FILES_ALLOWED, drainable
    )
    assert settings.AGENT_KV_MAX_QUEUED_PER_ORG >= SubmitSerializer.MAX_FILES_ALLOWED


def test_the_queue_index_covers_exactly_the_queue_predicate():
    """`agent_kv_job_queued_idx` must stay identical to `queueing.QUEUED`.

    A PARTIAL index whose predicate no longer matches the query is simply never
    used -- the planner falls back to a scan, no error is raised, and nothing
    reports it. The only symptom is that promotion gets slower as the backlog it
    is draining grows, on the one table in this app that grows without bound. So
    the drift has to be caught here.

    Both halves are asserted: the index is not narrower than the query (which
    would make it unusable) and not wider (which would make it carry rows the
    promoter never looks at, on every write).
    """
    from agent_kv.models import AgentKVJob

    index = next(
        i for i in AgentKVJob._meta.indexes if i.name == "agent_kv_job_queued_idx"
    )

    # `Q(**QUEUED)` is what the promoter's `.filter(**QUEUED)` builds, so
    # comparing the deconstructed children compares the two predicates
    # themselves rather than two spellings of them.
    from django.db.models import Q

    assert set(index.condition.children) == set(Q(**queueing.QUEUED).children)

    # And the ordering the promoter asks for is served by the index rather than
    # sorted after the fact.
    assert index.fields == ["organization", "created_at"]


def test_the_waiting_child_index_covers_exactly_the_follower_predicate():
    """`agent_kv_job_waiting_child_idx` must stay identical to
    `queueing.WAITING_FOLLOWER`.

    The expiry sweep grew this second arm and ran it unindexed on the table
    this PR indexes everywhere else. Nothing existing covers it: the queued
    partial index excludes followers by `dispatch_payload IS NOT NULL` (a
    child carries `dispatch_spec` and never a payload) and the batch index
    excludes them because children get no `batch_id`, so the best plan was a
    BitmapOr over `agent_kv_job_parent_idx` -- every multi-extractor child row
    ever created, on a table retained for audit indefinitely.

    Same silence as the sibling above: a partial index whose predicate drifts
    from the query is never used, the planner falls back to a scan, and
    nothing reports it.
    """
    from agent_kv.models import AgentKVJob

    index = next(
        i
        for i in AgentKVJob._meta.indexes
        if i.name == "agent_kv_job_waiting_child_idx"
    )

    from django.db.models import Q

    assert set(index.condition.children) == set(
        Q(**queueing.WAITING_FOLLOWER).children
    )
    # `created_at` alone, and deliberately NOT organisation-leading: this
    # sweep is installation-wide and orders by `created_at` with a LIMIT, so
    # an organisation-leading key would make the index unusable here.
    assert index.fields == ["created_at"]


@mock.patch.object(queueing, "_drop_staged_input")
@mock.patch.object(queueing, "dispatch_terminal_webhook")
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "objects")
def test_a_queue_expiry_sends_the_terminal_webhook(m_objects, m_mark, m_hook, m_drop):
    """Docs §8 promises ONE terminal POST per job, and a webhook-driven caller
    does not poll.

    This is the path with no caller watching: the job was accepted with a 202
    and then failed by a sweep tick hours later. Without the POST it reaches
    FAILED in silence and the caller's only remaining signal is the result TTL.
    """
    job = _queued_job()
    _wire_candidates(m_objects, [job])

    assert queueing.fail_expired_queued_jobs() == 1

    m_hook.assert_called_once_with(job, "failed")


@mock.patch.object(queueing, "_drop_staged_input")
@mock.patch.object(queueing, "dispatch_terminal_webhook")
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=False)
@mock.patch.object(AgentKVJob, "objects")
def test_a_job_promoted_mid_sweep_gets_no_expiry_webhook(
    m_objects, m_mark, m_hook, m_drop
):
    """`require=QUEUED` lost the race, so this job is still running.

    Telling its caller it FAILED would be a lie, and it is the terminal POST --
    there is no second one to correct it.
    """
    _wire_candidates(m_objects, [_queued_job()])

    assert queueing.fail_expired_queued_jobs() == 0

    m_hook.assert_not_called()
    m_drop.assert_not_called()


# ---------------------------------------------------------------------------
# The per-org bounds. These vary the ROW's ceiling, not the setting -- which is
# the whole point: the two invariant tests above read
# `settings.AGENT_KV_CONCURRENT_LIMIT` on both sides, so they agree with the
# code at every value of the SETTING and cannot see a row that overrides it.
# That is how the queue came to admit 35 jobs to a tenant that could drain 7.
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "ceiling,expected_wait_cycles,expected_depth",
    [
        (1, 32, 32),  # 32 cycles to drain a full batch; depth floored at one batch
        (2, 16, 32),
        (5, 8, 32),  # the installation default, capped by the default pool of 4
        (10, 8, 32),  # above the pool: the bounds stop moving with the ceiling
    ],
)
def test_the_bounds_follow_a_per_org_ceiling(
    _org_ceiling_from_settings, ceiling, expected_wait_cycles, expected_depth
):
    """A row that lowers the ceiling must lengthen the budget and tighten depth.

    Lowering a tenant's ceiling RAISES its wait budget -- fewer slots means a
    longer legitimate drain -- and LOWERS what it may queue, because fewer
    slots drain fewer jobs inside that budget. Reading the installation
    settings gets the first relationship backwards and the second too loose at
    the same time.

    Both relationships hold only BELOW the executor pool, which is the rate
    the queue actually drains at (`queue_bounds.drain_rate`). The last two
    cases are above the default pool of 4 and so produce identical bounds: a
    ceiling the pool cannot deliver buys nothing, and pretending otherwise is
    what admitted a tail the budget then failed.
    """
    _org_ceiling_from_settings.side_effect = lambda org_id, **kw: ceiling
    wait, depth = queueing._org_queue_bounds("org-with-a-row")
    assert wait == expected_wait_cycles * queue_bounds.WORST_CASE_EXTRACTION_SECONDS
    assert depth == expected_depth
    # The relationship the finding turned on: what is admitted must not exceed
    # what the budget can drain, at EVERY ceiling.
    drainable = queue_bounds.drain_rate(ceiling) * (
        wait // queue_bounds.WORST_CASE_EXTRACTION_SECONDS
    )
    assert depth <= max(queue_bounds.MAX_FILES_PER_SUBMIT, drainable)


def test_a_pinned_setting_wins_over_the_per_org_derivation(_org_ceiling_from_settings):
    """An explicitly configured value is the operator's decision, installation-wide.

    Detected two ways: the `*_PINNED` flags `settings/base.py` records from
    `os.environ`, then a comparison against what the installation ceiling would
    derive -- for a value the flags cannot see, because `override_settings` and
    a `cloud.py` assignment set no environment variable. Without the
    comparison, `AGENT_KV_MAX_QUEUED_PER_ORG=0` ("disable the bound") assigned
    in `cloud.py` would be re-derived straight back into force.
    """
    _org_ceiling_from_settings.side_effect = lambda org_id, **kw: 1
    with override_settings(AGENT_KV_MAX_QUEUED_PER_ORG=0):
        assert queueing._org_queue_bounds("x")[1] == 0


def test_the_pinned_flag_is_honoured_at_exactly_the_derived_figure(
    _org_ceiling_from_settings,
):
    """The flag is the ONLY thing that catches a pin at the derived default.

    The comparison fallback cannot: a bound pinned to exactly the figure the
    installation derives compares equal and reads as "not configured". That is
    the LIKELY pin, because `sample.env` carries those numbers commented out
    and pinning begins by uncommenting one.

    Fails if either `getattr` in `_org_queue_bounds` is dropped -- the half the
    comparison-only test above cannot reach.
    """
    _org_ceiling_from_settings.side_effect = lambda org_id, **kw: 1
    # The pool is lifted clear of both ceilings here. This test is about the
    # `*_PINNED` flag, and at the default pool of 4 the two derivations below
    # both floor at one full submit and compare EQUAL -- which would make the
    # discriminating assertion vacuous for a reason that has nothing to do
    # with pinning. `drain_rate` has its own tests for the cap.
    with mock.patch.object(queue_bounds, "EXECUTOR_POOL_CONCURRENCY", 64):
        derived_depth = queue_bounds.max_queued(settings.AGENT_KV_CONCURRENT_LIMIT)
        # Unpinned, this same value is re-derived per organisation and comes
        # back DIFFERENT -- which is what makes the assertion below
        # discriminating.
        with override_settings(AGENT_KV_MAX_QUEUED_PER_ORG=derived_depth):
            assert queueing._org_queue_bounds("x")[1] != derived_depth
        with override_settings(
            AGENT_KV_MAX_QUEUED_PER_ORG=derived_depth,
            AGENT_KV_MAX_QUEUED_PER_ORG_PINNED=True,
        ):
            assert queueing._org_queue_bounds("x")[1] == derived_depth


def test_a_pinned_wait_is_raised_to_cover_the_depth_it_admits(
    _org_ceiling_from_settings,
):
    """Admitting a depth the wait cannot drain is what destroys documents.

    `max_queued` floors at one full submit so a documented-maximum batch is
    never refused for depth -- and for a throttled tenant that floor exceeds
    what a pinned wait can drain. Pinning the wait to its own documented
    default, which is the action `sample.env` steers an operator into, admitted
    32 against 7 drainable at a ceiling of 1, and `fail_expired_queued_jobs`
    then wrote FAILED on the other 25 and DELETED their staged documents.

    Fails if the drain invariant in `_org_queue_bounds` is removed.
    """
    _org_ceiling_from_settings.side_effect = lambda org_id, **kw: 1
    with override_settings(AGENT_KV_MAX_QUEUE_WAIT_SECONDS=900):
        wait, depth = queueing._org_queue_bounds("x")
    # The pin is not honoured as-is, deliberately: it would admit `depth`
    # against nothing drainable.
    assert wait >= queue_bounds.drain_seconds(depth, 1), (
        f"admitted {depth} jobs against a {wait}s budget, which drains "
        f"{1 * (wait // queue_bounds.WORST_CASE_EXTRACTION_SECONDS)}"
    )
    assert wait > 900


def test_a_wait_pinned_in_the_environment_still_gets_the_drain_invariant(
    _org_ceiling_from_settings,
):
    """The state env pinning actually produces, which `override_settings` cannot.

    `settings/base.py` derives the depth default from the wait IN FORCE, so
    pinning only `AGENT_KV_MAX_QUEUE_WAIT_SECONDS` moves that default off
    `max_queued(installation)` -- 32 rather than 35 at the installation
    ceiling. Comparing the depth against that one figure read an unpinned depth
    as pinned; both bounds then looked explicit, `_org_queue_bounds` returned
    before the drain invariant, and a 32-file batch was admitted against 5
    drainable at a ceiling of 5, leaving `fail_expired_queued_jobs` to write
    FAILED on the tail and DELETE those documents.

    The sibling test above cannot reach this state. `override_settings` sets no
    environment variable, so `_PINNED` stays False and the depth stays at the
    unpinned-derived 35 -- which still reads as derived, so the early return is
    never taken there and the invariant runs whether or not it is detected.

    Fails if `depth_is_derived` compares against only one derivation.
    """
    pinned_wait = 3600
    installation = settings.AGENT_KV_CONCURRENT_LIMIT
    # The pool is lifted clear of the ceiling here, for the reason the sibling
    # test above gives: at the default pool of 4 both derivations floor at one
    # full submit, and the divergence this test needs is the ceiling's, not the
    # pool's.
    with mock.patch.object(queue_bounds, "EXECUTOR_POOL_CONCURRENCY", 64):
        # Exactly what `settings/base.py` computes once the environment pins
        # the wait.
        derived_depth = queue_bounds.max_queued(installation, wait_seconds=pinned_wait)
        assert derived_depth != queue_bounds.max_queued(installation), (
            "vacuous unless pinning the wait moves the depth default off the "
            "installation derivation -- that divergence is the whole defect"
        )

        _org_ceiling_from_settings.side_effect = lambda org_id, **kw: 5
        with override_settings(
            AGENT_KV_MAX_QUEUE_WAIT_SECONDS=pinned_wait,
            # Env pinning sets this; `override_settings` on its own does not,
            # which is why the flag has to be stated here to reproduce a
            # deployment.
            AGENT_KV_MAX_QUEUE_WAIT_SECONDS_PINNED=True,
            AGENT_KV_MAX_QUEUED_PER_ORG=derived_depth,
            AGENT_KV_MAX_QUEUED_PER_ORG_PINNED=False,
        ):
            wait, depth = queueing._org_queue_bounds("x")

        assert wait >= queue_bounds.drain_seconds(depth, 5), (
            f"admitted {depth} jobs against a {wait}s budget, which drains "
            f"{queue_bounds.drain_rate(5) * (wait // queue_bounds.WORST_CASE_EXTRACTION_SECONDS)}"
        )


def test_the_wait_budget_is_clamped_to_the_result_ttl(
    _org_ceiling_from_settings,
):
    """A budget longer than the TTL promises what storage has already deleted.

    The drain invariant raises `wait` to whatever the admitted depth needs,
    with no upper bound, and the promoter's filter carries no `expires_at`
    clause. So the tail of a deep backlog was promoted, dispatched and BILLED
    after its own `expires_at`, and every `GET /{job_id}/result` for it 404s.

    Reachable at the shipped defaults: `AGENT_KV_MAX_QUEUED_PER_ORG=200`
    against a ceiling of 1 needs 720000s to drain -- 8.33 days, past the
    7-day `AGENT_KV_RESULT_TTL_DAYS`.

    Fails if the clamp is removed, and the depth assertion fails if the clamp
    lands without bringing a DERIVED depth down with it, which would leave the
    drain invariant violated in the other direction.
    """
    _org_ceiling_from_settings.side_effect = lambda org_id, **kw: 1
    ttl_days = 7
    with override_settings(
        AGENT_KV_RESULT_TTL_DAYS=ttl_days,
        AGENT_KV_MAX_QUEUED_PER_ORG=200,
        AGENT_KV_MAX_QUEUED_PER_ORG_PINNED=True,
        AGENT_KV_MAX_QUEUED_PER_ORG_PINNED_IS_UNSET=False,
    ):
        unclamped = queue_bounds.drain_seconds(200, 1)
        assert unclamped > ttl_days * 86400, (
            "vacuous unless the depth really does need longer than the TTL to "
            "drain -- that excess is the whole defect"
        )
        wait, depth = queueing._org_queue_bounds("x")

    assert wait <= ttl_days * 86400
    # A pinned depth is left alone: the pair is the operator's and it is
    # visible, and the expiry sweep's TTL arm is what stops the tail outliving
    # its own result.
    assert depth == 200


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("7200", 7200),
        ("1800", 1800),
        ("", 3600),
        ("not-a-number", 3600),
        ("0", 3600),
        ("-5", 3600),
    ],
)
def test_the_worst_case_follows_the_executor_limit_it_credits(raw, expected):
    """Hard-coded at 3600 while five texts credited it to this variable.

    An operator who raised `EXECUTOR_TASK_TIME_LIMIT` got every queue wait
    budget silently disagreeing with it, so a sanctioned extraction could
    outlive the budget and the tail of a batch was FAILED with its documents
    deleted while capacity drained normally.

    The junk/zero/negative cases return the default rather than raising: this
    is evaluated while `settings/base.py` is still loading, and taking the
    whole backend down over a malformed optional tuning variable is the worse
    failure.
    """
    with mock.patch.dict(os.environ, {"EXECUTOR_TASK_TIME_LIMIT": raw}, clear=False):
        assert queue_bounds._worst_case_seconds() == expected


def test_the_budget_moves_with_the_executor_limit():
    """The constant following the variable is only useful if the DERIVATION
    does -- both bounds read it, so both have to move."""
    with mock.patch.object(queue_bounds, "WORST_CASE_EXTRACTION_SECONDS", 7200):
        # 8 cycles, not 7: at the default pool of 4 a ceiling of 5 drains four
        # at a time -- see `queue_bounds.drain_rate`.
        assert queue_bounds.wait_budget_seconds(5) == 8 * 7200
        assert queue_bounds.drain_seconds(10, 5) == 3 * 7200


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("8", 8),
        ("1", 1),
        ("", 4),
        ("not-a-number", 4),
        ("0", 4),
        ("-5", 4),
    ],
)
def test_the_pool_concurrency_is_read_from_the_environment(raw, expected):
    """`WORKER_PG_QUEUE_CONSUMER_CONCURRENCY` is what drains the queue.

    Hard-coding the pool would put both bounds back on a rate the deployment
    may not run at, which is the defect `drain_rate` exists for. Junk, zero and
    negative return the default rather than raising, for the reason
    `_worst_case_seconds` gives: this is evaluated while `settings/base.py` is
    still loading.
    """
    with mock.patch.dict(
        os.environ, {"WORKER_PG_QUEUE_CONSUMER_CONCURRENCY": raw}, clear=False
    ):
        assert queue_bounds._pool_concurrency() == expected


def test_the_two_environment_constants_are_wired_to_their_readers():
    """The readers above are only reached through these two assignments.

    Mutating `_pool_concurrency`/`_worst_case_seconds` internals is killed by
    the tests above while `EXECUTOR_POOL_CONCURRENCY = _pool_concurrency()`
    and `WORST_CASE_EXTRACTION_SECONDS = _worst_case_seconds()` could each be
    replaced by a literal and nothing would fail -- which is exactly the
    regression this module was changed to fix, surviving as an untested line.

    Reloads the module under a set environment rather than asserting on the
    values already imported, because the assignment runs once at import.
    """
    import importlib

    try:
        with mock.patch.dict(
            os.environ,
            {
                "WORKER_PG_QUEUE_CONSUMER_CONCURRENCY": "9",
                "EXECUTOR_TASK_TIME_LIMIT": "900",
            },
            clear=False,
        ):
            reloaded = importlib.reload(queue_bounds)
            assert reloaded.EXECUTOR_POOL_CONCURRENCY == 9
            assert reloaded.WORST_CASE_EXTRACTION_SECONDS == 900
            # And the derivation reaches both: 32 files at a rate of 9 is 4
            # cycles of 900s.
            assert reloaded.wait_budget_seconds(32) == 4 * 900
    finally:
        # OUTSIDE the environment patch, deliberately: reloading while it is
        # still applied re-reads the patched values and leaves them in the
        # module every other test in this file holds, which fails two unrelated
        # expiry tests with no hint of where the value came from.
        importlib.reload(queue_bounds)


@pytest.mark.parametrize(
    "ceiling,pool,expected",
    [
        (5, 4, 4),  # the pool binds: a ceiling it cannot deliver buys nothing
        (3, 4, 3),  # the ceiling binds
        (4, 4, 4),
        (0, 4, 1),  # floored, so `drain_seconds` cannot divide by zero
        (-2, 4, 1),
        (5, 0, 1),  # a pool of 0 cannot drain; floored rather than raising
    ],
)
def test_the_drain_rate_is_the_lower_of_the_ceiling_and_the_pool(
    ceiling, pool, expected
):
    """Both bounds divide by this, so getting it wrong fails draining jobs.

    Taking the ceiling alone admitted a 32-file batch at the default ceiling
    of 5 against a budget of 7 cycles while the default pool of 4 needs 8 --
    the tail was FAILED and its staged documents deleted.
    """
    with mock.patch.object(queue_bounds, "EXECUTOR_POOL_CONCURRENCY", pool):
        assert queue_bounds.drain_rate(ceiling) == expected


@pytest.mark.parametrize("ceiling", [1, 2, 3, 4, 5, 8, 10, 32, 100])
def test_what_is_admitted_always_drains_inside_the_budget(ceiling):
    """The invariant both bounds exist to hold, at every ceiling.

    Asserted as a relationship rather than against a table of figures: a table
    agrees with whatever arithmetic produced it, and the defect was arithmetic
    that was internally consistent and wrong about the rate.
    """
    budget = queue_bounds.wait_budget_seconds(ceiling)
    depth = queue_bounds.max_queued(ceiling)
    assert queue_bounds.drain_seconds(depth, ceiling) <= budget, (
        f"ceiling {ceiling}: admits {depth} jobs against a {budget}s budget, "
        f"which drains {queue_bounds.drain_seconds(depth, ceiling)}s worth"
    )


# ---------------------------------------------------------------------------
# The follower-first preference is also a CYCLE: it calls `dispatch_child`,
# whose own failure paths release and hand on. One transient enqueue failure
# therefore walked the organisation's waiting followers and failed each in
# turn, inside the first failure's own stack, with their leaders already
# billed. `offer_to_followers=False` is what closes it.
# ---------------------------------------------------------------------------
@mock.patch("agent_kv.multi.release_followers_for_organization", return_value=1)
@mock.patch.object(queueing, "promote_for_organization", return_value=0)
@mock.patch.object(queueing, "_global_limit", return_value=0)
def test_a_release_may_be_handed_on_without_offering_it_to_a_follower(
    m_limit, m_promote, m_followers
):
    """Both directions, because the flag is only meaningful if the default is not.

    The default MUST still reach followers: a follower's leader has already
    run and been billed, so starving it discards paid work, which is the
    reason the preference exists at all.
    """
    assert queueing.promote_after_release("org") == 1
    m_followers.assert_called_once()
    m_promote.assert_not_called()

    m_followers.reset_mock()
    queueing.promote_after_release("org", offer_to_followers=False)
    m_followers.assert_not_called()
    # Still handed on -- to the queue, which cannot re-enter `dispatch_child`.
    m_promote.assert_called_once()


def test_a_child_dispatch_failure_hands_its_slot_on_without_re_entering():
    """The wiring line, not just the flag.

    `promote_after_release` honouring `offer_to_followers` is useless if the
    one caller on a dispatch-failure path does not pass it, and a test of the
    flag alone leaves that line free to be dropped.
    """
    from agent_kv import multi

    with mock.patch.object(queueing, "promote_after_release") as m:
        multi._promote_after_release(uuid.uuid4())
    assert m.call_args.kwargs.get("offer_to_followers") is False, (
        "a release from inside a dispatch failure re-enters dispatch_child"
    )


@mock.patch("agent_kv.multi.release_followers_for_organization", return_value=0)
@mock.patch.object(queueing, "promote_for_organization")
@mock.patch.object(queueing, "_global_limit", return_value=10)
@mock.patch.object(AgentKVJob, "objects")
def test_a_freed_platform_slot_promotes_another_organisation(
    m_objects, m_limit, m_promote, m_followers
):
    """A slot the PLATFORM ceiling was holding belongs to whoever is waiting.

    Every call site passes the finalizing job's own organisation, which is
    right when the per-org ceiling refused the queue. When the platform cap is
    the binding constraint the slot is platform capacity: a tenant sitting
    under its own ceiling and blocked only by that cap was never promoted by
    any release at all, so its queue moved solely on the sweep -- which is not
    scheduled in this repo.
    """
    mine, other = uuid.uuid4(), uuid.uuid4()
    # Nothing queued for the releasing org; one other org is waiting.
    m_promote.side_effect = [0, 1]
    (
        m_objects.filter.return_value.exclude.return_value.values.return_value.annotate.return_value.order_by.return_value.values_list.return_value
    ) = [other]

    assert queueing.promote_after_release(mine) == 1

    # Tried its own queue first, then handed the slot on.
    assert [c.args[0] for c in m_promote.call_args_list] == [mine, other]
    # One slot freed, one promotion: this is a hand-on, not a drain.
    assert m_promote.call_args_list[-1].kwargs["budget"] == 1
    # The releasing org is excluded from the cross-org read: the caller has
    # already tried it and learned it has nothing queued.
    assert m_objects.filter.return_value.exclude.call_args.kwargs == {
        "organization_id": mine
    }


@mock.patch("agent_kv.multi.release_followers_for_organization", return_value=0)
@mock.patch.object(queueing, "promote_for_organization", return_value=0)
@mock.patch.object(queueing, "_global_limit", return_value=0)
@mock.patch.object(AgentKVJob, "objects")
def test_no_platform_ceiling_means_no_cross_organisation_promotion(
    m_objects, m_limit, m_promote, m_followers
):
    """`0` means no platform cap, so it cannot have been the binding
    constraint and there is no platform slot to hand anywhere.

    Without this guard every finalize on a default install -- where
    `AGENT_KV_GLOBAL_CONCURRENT_LIMIT` defaults to 0 -- would run an extra
    grouped aggregate over the whole queue, in request, to learn nothing.
    """
    queueing.promote_after_release(uuid.uuid4())

    assert m_promote.call_count == 1, "it went looking for another org's queue"
    assert not m_objects.filter.return_value.exclude.called


@mock.patch("agent_kv.multi.release_followers_for_organization", return_value=0)
@mock.patch.object(queueing, "promote_for_organization", return_value=1)
@mock.patch.object(queueing, "_global_limit", return_value=10)
@mock.patch.object(AgentKVJob, "objects")
def test_an_organisation_that_used_the_slot_does_not_also_hand_it_on(
    m_objects, m_limit, m_promote, m_followers
):
    """Otherwise one freed slot promotes two jobs and the ceiling is breached."""
    assert queueing.promote_after_release(uuid.uuid4()) == 1

    assert m_promote.call_count == 1
    assert not m_objects.filter.return_value.exclude.called


def test_a_derived_depth_never_needs_the_clamp(
    _org_ceiling_from_settings,
):
    """Why the clamp does not touch the depth, asserted rather than claimed.

    The derived pair is self-consistent at one full batch's drain whatever the
    ceiling: `wait_budget_seconds` IS `drain_seconds(MAX_FILES_PER_SUBMIT, c)`
    and `max_queued` floors at that same batch. So a derived depth drains in
    32 cycles -- 115200s, 1.33 days -- which is inside the 7-day TTL with room
    to spare, and lowering the depth under the clamp would be dead code.

    Fails if either derivation stops agreeing, which is the assumption the
    clamp's comment rests on.
    """
    for ceiling in (1, 2, 5, 10):
        _org_ceiling_from_settings.side_effect = lambda org_id, _c=ceiling, **kw: _c
        with override_settings(AGENT_KV_RESULT_TTL_DAYS=7):
            wait, depth = queueing._org_queue_bounds("x")
        assert queue_bounds.drain_seconds(depth, ceiling) <= 7 * 86400, ceiling
        assert wait < 7 * 86400, ceiling


def test_the_bounds_follow_the_platform_ceiling_when_it_is_the_binding_one(
    _org_ceiling_from_settings,
):
    """Both bounds are a statement about drain rate, so the platform cap counts.

    Reading only the per-org ceiling budgeted every tenant as though it owned
    that ceiling outright: with a platform limit of 2 and a tenant at 10, the
    tenant was budgeted for 10 concurrent extractions while its real share was
    at most 2, so the expiry failed a backlog that was draining as configured.

    Fails if `_org_queue_bounds` stops consulting `_global_limit`.
    """
    _org_ceiling_from_settings.side_effect = lambda org_id, **kw: 10
    with mock.patch("agent_kv.queueing._global_limit", return_value=0):
        unbound = queueing._org_queue_bounds("x")[0]
    with mock.patch("agent_kv.queueing._global_limit", return_value=2):
        bound = queueing._org_queue_bounds("x")[0]
    # Fewer effective slots means a LONGER legitimate drain, so the budget rises.
    assert bound > unbound
    assert bound == queue_bounds.wait_budget_seconds(2)


@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "objects")
def test_a_low_ceiling_org_is_not_expired_early(
    m_objects, m_mark, _org_ceiling_from_settings
):
    """A job inside ITS OWN budget must survive the sweep.

    At a row ceiling of 1 the budget is 32h. A job 8h old is well past the
    installation's 7h budget and nowhere near its own, and failing it is the
    exact defect: the caller is told "waited too long for a free concurrency
    slot" while the queue drains precisely as designed, and its document has
    already been committed to object storage.
    """
    _org_ceiling_from_settings.side_effect = lambda org_id, **kw: 1
    frozen = timezone.now()
    young = _queued_job(created_at=frozen - timedelta(hours=8))
    old = _queued_job(created_at=frozen - timedelta(hours=40))
    _wire_candidates(m_objects, [young, old])

    with mock.patch.object(timezone, "now", return_value=frozen):
        assert queueing.fail_expired_queued_jobs() == 1

    failed_ids = {c.args[0] for c in m_mark.call_args_list}
    assert failed_ids == {old.id}, "only the job past its OWN budget may fail"


@mock.patch.object(queueing, "dispatch_job")
@mock.patch.object(queueing, "AgentKVConcurrencyLimiter")
@mock.patch.object(AgentKVJob, "objects")
def test_the_claim_leaves_no_window_matching_the_never_dispatched_sweep(
    m_objects, m_limiter, m_dispatch
):
    """The claimed row must not look like a job that was never dispatched.

    `maintenance._NEVER_DISPATCHED` is PENDING + `dispatched_at` NULL +
    `dispatch_payload` NULL. Clearing the payload alone produced exactly that
    shape, and a promoted job has by construction already spent the sweep's
    grace waiting in the queue -- so a tick landing between the claim and
    `_record_dispatch` force-failed it as "Job was never dispatched" while its
    executor was running and billing.
    """
    job = _queued_job()
    qs = _wire_candidates(m_objects, [job])
    qs.update.return_value = 1
    m_limiter.acquire_slot.return_value = SlotDecision(acquired=True)

    queueing.promote_for_organization(12, budget=1)

    claim = qs.update.call_args.kwargs
    assert claim["dispatch_payload"] is None
    assert claim.get("dispatched_at") is not None, (
        "the claim must stamp dispatched_at, or the row matches "
        "_NEVER_DISPATCHED until _record_dispatch runs"
    )
    # Proven against the real predicate rather than a restatement of it.
    from agent_kv.maintenance import _NEVER_DISPATCHED

    assert _NEVER_DISPATCHED["dispatched_at__isnull"] is True
    assert claim["dispatched_at"] is not None


# ---------------------------------------------------------------------------
# The dispatch-failure path, driven end to end through `promote_for_organization`
# against a row that actually EVALUATES the guarded UPDATE's filter.
#
# Every other test on this path patches `mark_terminal` to a fixed return value,
# and that is why the defect below survived review and a 1,115-test suite: a
# `MagicMock` auto-creates whatever it is asked for, so a mocked `mark_terminal`
# returns truthy no matter what filter the caller composed. It can express "the
# update matched" and "the update did not match", but not "the filter the caller
# passed can never match the row the caller itself just wrote" -- which was
# happening on EVERY dispatch failure, not under a race.
#
# Testing `mark_terminal` directly is not enough either: that pins the method's
# semantics while leaving the call site free to pass anything. The fake below
# therefore carries ONE mutable row from the claim into the terminalize, so the
# contradiction between them is what the test observes.
# ---------------------------------------------------------------------------
class _Row:
    """One row plus just enough queryset to evaluate filters against it."""

    def __init__(self, **columns):
        self.columns = columns
        self.updates: list[dict] = []

    def _matches(self, kwargs) -> bool:
        for key, expected in kwargs.items():
            if key.endswith("__isnull"):
                actual = self.columns.get(key[: -len("__isnull")]) is None
            else:
                actual = self.columns.get(key)
            if actual != expected:
                return False
        return True


class _Qs:
    """A queryset bound to one row, narrowing as filters are applied."""

    def __init__(self, row, matched=True):
        self.row = row
        self.matched = matched

    def filter(self, **kwargs):
        return _Qs(self.row, self.matched and self.row._matches(kwargs))

    def exclude(self, **kwargs):
        matched = self.matched
        for key, value in kwargs.items():
            if key.endswith("__in"):
                if self.row.columns.get(key[: -len("__in")]) in value:
                    matched = False
            elif key.endswith("__lt"):
                # Django's NULL semantics, which the expiry guard depends on:
                # `NULL < x` is unknown, so a row with no `expires_at` is NOT
                # excluded and is still promoted.
                actual = self.row.columns.get(key[: -len("__lt")])
                if actual is not None and actual < value:
                    matched = False
            else:
                raise AssertionError(f"_Qs.exclude does not model {key}")
        return _Qs(self.row, matched)

    def update(self, **fields):
        if not self.matched:
            return 0
        self.row.columns.update(fields)
        self.row.updates.append(fields)
        return 1


def _wire_one_real_row(m_objects, job, row):
    """Route `AgentKVJob.objects.filter(...)` by call shape onto one row.

    Three callers, told apart by their kwargs: the candidate select (an org and
    the QUEUED shape, no id), the claim (an id and the QUEUED shape), and
    `mark_terminal` (an id and an organization_id).
    """

    def route(**kwargs):
        if "id" not in kwargs:
            qs = mock.MagicMock()
            # The expiry guard sits between `filter` and `order_by` in both
            # chains; returning the same queryset keeps either shape working.
            qs.exclude.return_value = qs
            qs.order_by.return_value.__getitem__.return_value = [job]
            return qs
        return _Qs(row).filter(**kwargs)

    m_objects.filter.side_effect = route


@mock.patch.object(queueing, "dispatch_terminal_webhook")
@mock.patch.object(queueing, "dispatch_job", side_effect=RuntimeError("broker down"))
@mock.patch.object(queueing, "AgentKVConcurrencyLimiter")
@mock.patch.object(AgentKVJob, "objects")
def test_a_failed_dispatch_terminalizes_the_job_it_just_claimed(
    m_objects, m_limiter, m_dispatch, m_hook, settings
):
    """The job reaches FAILED and its caller is told, on the state the claim left.

    The claim sets `dispatch_payload` NULL and stamps `dispatched_at`. Passing
    `require=QUEUED` to the terminalize then asserts the inverse of BOTH --
    `dispatched_at IS NULL` and `dispatch_payload IS NOT NULL` -- so the UPDATE
    matched zero rows every time, the job was never failed, the `failed` webhook
    was never sent, and the row it left (PENDING with a `dispatched_at`) is
    selected by no sweep phase: phase 1 wants `dispatched_at IS NULL`, phase 3
    wants CANCELLED, and `fail_expired_queued_jobs` wants a payload. The job and
    its staged document stranded permanently, and `run_ttl_cleanup` reaps only
    TERMINAL rows, so the document was never reclaimed either.
    """
    settings.AGENT_KV_EXTRACTION_ENABLED = True
    settings.AGENT_KV_QUEUEING_ENABLED = True
    m_limiter.acquire_slot.return_value = SlotDecision(acquired=True)

    job = _queued_job()
    row = _Row(
        id=job.id,
        organization_id=job.organization_id,
        status=JobStatus.PENDING,
        dispatched_at=None,
        dispatch_payload={"schema": {}},
    )
    _wire_one_real_row(m_objects, job, row)

    with _terminal_write_without_a_database():
        assert queueing.promote_for_organization(job.organization_id, budget=1) == 0

    # The claim landed, so the row is past the QUEUED shape...
    assert row.columns["dispatched_at"] is not None
    assert row.columns["dispatch_payload"] is None
    # ...and the terminalize still matched it.
    assert row.columns["status"] == JobStatus.FAILED
    m_hook.assert_called_once_with(job, "failed")
    m_limiter.release.assert_called()


def test_the_queued_shape_is_unsatisfiable_once_the_claim_has_run():
    """The guard for the test above -- it has to be able to FAIL.

    A test asserting only the fixed behaviour would pass just as well against a
    fake that ignored its filters. This pins that the fake really discriminates:
    on the post-claim row, a `require=QUEUED` terminalize matches nothing. If
    this ever returns True, the fake has stopped evaluating filters and the test
    above has stopped testing anything.
    """
    row = _Row(
        id=1,
        organization_id=12,
        status=JobStatus.PENDING,
        dispatched_at=timezone.now(),
        dispatch_payload=None,
    )

    with (
        mock.patch.object(AgentKVJob, "objects") as m_objects,
        _terminal_write_without_a_database(),
    ):
        m_objects.filter.side_effect = lambda **kw: _Qs(row).filter(**kw)
        assert (
            AgentKVJob.mark_terminal(
                1, 12, JobStatus.FAILED, error="x", require=queueing.QUEUED
            )
            is False
        )

    assert row.updates == []


@mock.patch.object(queueing, "dispatch_job")
@mock.patch.object(queueing, "AgentKVConcurrencyLimiter")
@mock.patch.object(AgentKVJob, "objects")
def test_the_master_stop_stops_the_queued_backlog_too(
    m_objects, m_limiter, m_dispatch, settings
):
    """`AGENT_KV_EXTRACTION_ENABLED=false` has to stop PROMOTION, not just submits.

    Honoured only in `enabled_extractors()` -- i.e. at submit validation -- it
    refused new work while up to `AGENT_KV_MAX_QUEUED_PER_ORG` already-queued
    jobs PER ORGANISATION kept being promoted, dispatched and billed, one slot
    at a time, for as long as they took to drain. An operator reaches for this
    lever because spend is running away, so the backlog is exactly the state it
    has to cover. Not dispatching is the whole assertion.
    """
    settings.AGENT_KV_EXTRACTION_ENABLED = False
    settings.AGENT_KV_QUEUEING_ENABLED = True
    m_limiter.acquire_slot.return_value = SlotDecision(acquired=True)
    _wire_candidates(m_objects, [_queued_job()])

    assert queueing.promote_for_organization(12, budget=5) == 0

    m_dispatch.assert_not_called()
    # And no slot was taken: the stop is ahead of the claim, so a queued row is
    # left exactly as it was and resumes when the flag goes back to true.
    m_limiter.acquire_slot.assert_not_called()
    m_objects.filter.assert_not_called()


@mock.patch.object(queueing, "_drop_staged_input")
@mock.patch.object(queueing, "dispatch_terminal_webhook")
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "objects")
def test_the_master_stop_stops_the_budget_arms_but_never_the_ttl_arm(
    m_objects, m_mark, m_hook, m_drop, settings
):
    """Freezing promotion while the budget expiry ran destroyed what the freeze
    preserved -- but freezing the WHOLE phase stranded the documents instead.

    `promote_for_organization` returns 0 under the stop and leaves the rows
    QUEUED with their payloads, which is what `sample.env` and the API
    reference promise -- turn the flag back on and they resume. The budget
    arms' clock is `created_at` and it does not stop while the flag is off, so
    leaving them running held each row in place while its budget ran out
    underneath it, and then this phase wrote FAILED and `_drop_staged_input`
    DELETED the staged document. The operator reached for the lever to stop
    spend and it destroyed the documents instead.

    Gating the whole function was the first fix and it went too far: a row
    past its own `expires_at` was then reclaimable by nothing at all, since
    `run_ttl_cleanup` only sees TERMINAL rows. So the TTL arm stays in the
    query under the stop and the budget arms leave it.

    Asserted on the PREDICATE rather than the outcome, because that is where
    the protection now lives: this module's suite runs without a database, so
    the wired `filter` returns its candidates whatever the query said. A row
    inside its TTL cannot be SELECTED under the stop, which is the guarantee
    the outcome assertions used to stand for.

    Fails if the flag check in `fail_expired_queued_jobs` is removed, and
    equally if it is widened back over the whole function.
    """
    settings.AGENT_KV_EXTRACTION_ENABLED = False
    _wire_candidates(m_objects, [])

    assert queueing.fail_expired_queued_jobs() == 0

    from django.db.models import Q

    (predicate,) = m_objects.filter.call_args_list[0].args
    rendered = str(predicate)
    # The TTL arm survives the stop; neither wait-budget clock appears at all.
    assert "expires_at__lt" in rendered
    assert "created_at__lt" not in rendered
    assert "queued_at__lt" not in rendered
    assert predicate == (
        Q(**queueing.QUEUED, expires_at__lt=mock.ANY)
        | Q(**queueing.WAITING_FOLLOWER, expires_at__lt=mock.ANY)
    )
    m_mark.assert_not_called()
    m_hook.assert_not_called()
    # The one that is irreversible.
    m_drop.assert_not_called()


@mock.patch.object(queueing, "_drop_staged_input")
@mock.patch.object(queueing, "dispatch_terminal_webhook")
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "objects")
def test_a_ttl_expired_queued_job_is_failed_even_under_the_master_stop(
    m_objects, m_mark, m_hook, m_drop, settings
):
    """Its result is unreadable whatever the operator does next.

    The runbook sanctions leaving the stop on indefinitely and calls that
    reversible. Past `AGENT_KV_RESULT_TTL_DAYS` it is not: the result is gone
    when the lever lifts, and until this arm existed the row stayed PENDING,
    which `run_ttl_cleanup` does not select -- so the customer's staged
    document was retained past the stated window with nothing able to reclaim
    it. The retention promise is not the operator's to suspend.

    The error is its OWN, not the wait-budget one: this job never waited too
    long for a slot, so `QUEUE_TIMEOUT_ERROR` would send a caller looking for
    saturation that never happened.
    """
    settings.AGENT_KV_EXTRACTION_ENABLED = False
    past = timezone.now() - timedelta(seconds=60)
    # Inside its wait budget, so ONLY the TTL arm can account for this.
    job = _queued_job(expires_at=past, created_at=timezone.now())
    _wire_candidates(m_objects, [job])

    assert queueing.fail_expired_queued_jobs() == 1

    _, kwargs = m_mark.call_args
    assert kwargs["error"] == queueing.QUEUE_EXPIRED_ERROR
    assert kwargs["error"] != queueing.QUEUE_TIMEOUT_ERROR
    m_drop.assert_called_once()


@mock.patch.object(queueing, "dispatch_job", side_effect=RuntimeError("boom"))
@mock.patch.object(queueing, "AgentKVConcurrencyLimiter")
@mock.patch.object(AgentKVJob, "objects")
def test_a_dispatch_failure_releases_the_slot_even_if_the_status_write_raises(
    m_objects, m_limiter, m_dispatch, settings
):
    """The release must not sit behind a write that can raise.

    `mark_terminal` is a bare queryset UPDATE and raises on a database error --
    a dropped connection or a cancelled statement, which is the company a
    failed dispatch keeps. With the release after it the exception escaped
    before it ran, and this function's callers swallow exceptions, so the
    organisation silently held a slot against a job that will never run until
    `SLOT_TTL_SECONDS` (6h). On a ceiling of 5 that is 20% of the tenant's
    capacity, and occurrences correlate: a wobble that fails N dispatches
    strands N slots.

    The sibling guard on the claim failure 40 lines up already had this
    ordering, and its comment states the rule.

    Fails if the release is moved back below `mark_terminal`.
    """
    settings.AGENT_KV_EXTRACTION_ENABLED = True
    settings.AGENT_KV_QUEUEING_ENABLED = True
    m_limiter.acquire_slot.return_value = SlotDecision(acquired=True)

    job = _queued_job()
    # A real row, so the CLAIM lands and the dispatch is actually reached --
    # a bare `objects` mock makes `claimed != 1` and the loop skips past it.
    row = _Row(
        id=job.id,
        organization_id=job.organization_id,
        status=JobStatus.PENDING,
        dispatched_at=None,
        dispatch_payload={"schema": {}},
    )
    _wire_one_real_row(m_objects, job, row)

    with mock.patch.object(
        AgentKVJob, "mark_terminal", side_effect=RuntimeError("connection lost")
    ):
        with pytest.raises(RuntimeError):
            queueing.promote_for_organization(job.organization_id, budget=1)

    m_limiter.release.assert_called_once_with(str(job.organization_id), str(job.id))


def test_a_newly_queued_job_is_promoted_once_immediately(settings):
    """A job can land QUEUED with every slot already FREE, and no release coming.

    The slot was refused back at `acquire_slot`, but the row that makes this job
    visible to a promoter is written AFTER a presigned fetch (up to
    `presigned._BATCH_DEADLINE_SECONDS`) and a staging write. Every in-flight
    job for the organisation can finalize inside that interval, and each
    `promote_after_release` then finds an empty queue -- so the row lands with
    the organisation idle. Promotion is driven only by releases and the sweep,
    and the sweep is not scheduled in this repo, so the job sat until its wait
    budget failed it hours later with its document already staged.
    """
    settings.AGENT_KV_QUEUEING_ENABLED = True
    queued = SlotDecision(acquired=False, limit_type="organization")

    with mock.patch.object(
        ev.AgentKVConcurrencyLimiter, "acquire_slot", return_value=queued
    ), mock.patch.object(ev, "queue_has_room", return_value=(True, 35)), mock.patch.object(
        # The post-save admission re-count; this test's queue has room.
        ev, "queued_ahead_of", return_value=0
    ), mock.patch.object(
        ev, "stage_input", return_value="ref"
    ), mock.patch.object(
        ev.queueing, "payload_for", return_value={}
    ), mock.patch.object(
        ev.AgentKVJob, "save"
    ), mock.patch.object(
        ev, "promote_after_release"
    ) as m_promote:
        out = _accept(
            spec={
                "upload": mock.MagicMock(),
                "url": "",
                "pages_total": 1,
                "pages_selected": 1,
            },
            entry={"adapters": {}, "name": "kv", "keys": {}},
        )

    assert out["queued"] is True
    assert out["error"] is None
    m_promote.assert_called_once()


@mock.patch.object(queueing, "_drop_staged_input")
@mock.patch.object(queueing, "dispatch_terminal_webhook")
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "objects")
def test_an_unresolvable_ceiling_leaves_a_queued_job_alone(
    m_objects, m_mark, m_hook, m_drop
):
    """A lookup failure must not be allowed to FAIL a job and delete its document.

    The fallback is the INSTALLATION ceiling, and a row that lowers a tenant's
    ceiling RAISES its wait budget -- fewer slots means a longer legitimate
    drain. So on a Redis or database hiccup a ceiling-1 tenant's 32h budget
    silently became the default 7h, and jobs still draining normally inside it
    were written FAILED with their documents deleted. There is no undo, and
    nothing in the outcome showed that a fallback had been used.
    """
    _wire_candidates(m_objects, [_queued_job()])

    # Driven through the REAL `_org_queue_bounds`, failing `_org_limit` only in
    # STRICT mode. Stubbing `_org_queue_bounds` wholesale pinned the `except`
    # and not the `strict=True` that makes an exception reachable at all, so
    # deleting that kwarg left this test green: `_org_limit` defaults to
    # non-strict, swallows the failure, and returns the installation ceiling --
    # the silent fallback whose consequence this docstring describes.
    def _ceiling(org_id, **kw):
        if kw.get("strict"):
            raise RuntimeError("redis down")
        return settings.AGENT_KV_CONCURRENT_LIMIT

    with mock.patch("agent_kv.queueing._org_limit", side_effect=_ceiling) as m_limit:
        assert queueing.fail_expired_queued_jobs() == 0
        # The call really did ask for strict, which is what makes the raise
        # above reachable -- and is the half a wholesale stub cannot see.
        assert m_limit.call_args.kwargs.get("strict") is True

    m_mark.assert_not_called()
    m_hook.assert_not_called()
    m_drop.assert_not_called()


@mock.patch.object(ev, "promote_after_release")
@mock.patch.object(ev, "AgentKVConcurrencyLimiter")
def test_an_abandoned_submit_drains_the_queue_behind_it(m_limiter, m_promote):
    """Every release in the module promotes after it; this one did not.

    Promotion is driven by exactly two things: a release event and the sweep.
    An organisation whose LAST in-flight job abandoned here was left holding
    free capacity, a queued backlog, and no further release event to trigger a
    promotion -- and `run_sweep` is not scheduled in this repo, so on a
    self-hosted install that state is permanent, not merely delayed.

    Fails if `promote_after_release` is removed from `_abandon_job`.
    """
    job = _queued_job()

    ev._abandon_job(job, "12", "staging failed", job_saved=False)

    m_limiter.release.assert_called_once_with("12", str(job.id))
    m_promote.assert_called_once_with(job.organization_id)


@mock.patch.object(ev, "promote_after_release")
@mock.patch.object(ev, "AgentKVConcurrencyLimiter")
def test_an_abandoned_submit_still_drains_when_the_status_write_raises(
    m_limiter, m_promote
):
    """The containment around `mark_terminal` is what keeps the rest reachable.

    This runs on the submit error path, where a dropped connection is the
    realistic failure, and it runs PER FILE of a batch. An escape here would
    take the whole submit down to clean up one row -- losing the `job_id`s of
    documents already staged, dispatched and billed -- and would skip the
    promotion below it, which is the half the sweep does not reconcile.

    Fails if the `try/except` around `mark_terminal` is removed, and fails if
    the promotion is moved inside it.
    """
    job = _queued_job()

    with mock.patch.object(
        AgentKVJob, "mark_terminal", side_effect=RuntimeError("connection lost")
    ):
        # No `pytest.raises`: not raising IS the assertion.
        ev._abandon_job(job, "12", "insert failed", job_saved=True)

    m_limiter.release.assert_called_once_with("12", str(job.id))
    # And the drain still happened, downstream of the contained failure.
    m_promote.assert_called_once_with(job.organization_id)


# ---------------------------------------------------------------------------
# Three ways a promoter or the expiry phase leaves capacity or work stranded.
# ---------------------------------------------------------------------------
@mock.patch.object(queueing, "dispatch_job")
@mock.patch.object(queueing, "AgentKVConcurrencyLimiter")
@mock.patch.object(AgentKVJob, "objects")
def test_a_queued_job_past_its_retention_window_is_not_promoted(
    m_objects, m_limiter, m_dispatch, settings
):
    """`expires_at` is the retention window, and `JobResultView` refuses a result
    past it -- so promoting such a row spends an extraction the caller can never
    fetch, and the staged document may already be gone. A queued row can reach it
    while the master stop holds promotion, and a completion landing between that
    moment and the next expiry tick is what would promote it.
    """
    settings.AGENT_KV_EXTRACTION_ENABLED = True
    m_limiter.acquire_slot.return_value = SlotDecision(acquired=True)
    job = _queued_job()
    row = _Row(
        id=job.id,
        organization_id=job.organization_id,
        status=JobStatus.PENDING,
        dispatched_at=None,
        dispatch_payload={"schema": {}},
        expires_at=timezone.now() - timedelta(seconds=1),
    )
    _wire_one_real_row(m_objects, job, row)

    assert queueing.promote_for_organization(job.organization_id, budget=1) == 0

    # The claim matched nothing, so nothing was dispatched and nothing billed.
    assert row.columns["dispatch_payload"] == {"schema": {}}
    assert not m_dispatch.called


@mock.patch.object(queueing, "dispatch_job")
@mock.patch.object(queueing, "AgentKVConcurrencyLimiter")
@mock.patch.object(AgentKVJob, "objects")
def test_a_job_with_no_expiry_is_still_promoted(
    m_objects, m_limiter, m_dispatch, settings
):
    """The guard above is `exclude(expires_at__lt=...)`, and SQL `NULL < x` is not
    true -- so a row with no stamped window is not excluded by it. Were it an
    `expires_at__gte` filter instead, every such row would silently stop being
    promoted.
    """
    settings.AGENT_KV_EXTRACTION_ENABLED = True
    m_limiter.acquire_slot.return_value = SlotDecision(acquired=True)
    job = _queued_job()
    row = _Row(
        id=job.id,
        organization_id=job.organization_id,
        status=JobStatus.PENDING,
        dispatched_at=None,
        dispatch_payload={"schema": {}},
        expires_at=None,
    )
    _wire_one_real_row(m_objects, job, row)

    assert queueing.promote_for_organization(job.organization_id, budget=1) == 1
    assert m_dispatch.called


@mock.patch.object(queueing, "promote_for_organization")
@mock.patch.object(AgentKVJob, "objects")
def test_a_freed_platform_slot_is_offered_past_a_saturated_organisation(
    m_objects, m_promote
):
    """A zero from one organisation means IT is at its ceiling, not that the
    platform is. Stopping at the longest-waiting one left the slot just freed idle
    until the next sweep tick whenever that organisation was itself saturated.
    """
    qs = mock.MagicMock()
    (
        qs.exclude.return_value.values.return_value.annotate.return_value.order_by.return_value.values_list.return_value.__getitem__.return_value
    ) = [11, 22, 33]
    m_objects.filter.return_value = qs
    # The first has no room; the second does.
    m_promote.side_effect = [0, 1, 0]

    assert queueing._promote_another_organization(99) == 1

    assert [c.args[0] for c in m_promote.call_args_list] == [11, 22]
    # One slot was freed, so one job is promoted -- never a drain of someone
    # else's backlog on a terminal request path.
    assert all(c.kwargs["budget"] == 1 for c in m_promote.call_args_list)


@mock.patch.object(queueing, "_org_queue_bounds")
@mock.patch.object(AgentKVJob, "objects")
def test_one_organisations_unresolvable_budget_does_not_stop_the_others(
    m_objects, m_bounds
):
    """The budget lookup is per organisation, so a failure says nothing about any
    single job -- and must not cost the other organisations their tick. Before the
    per-organisation select this was a per-ROW skip inside one global slice, so a
    failing lookup burned a slice entry per row and the phase could make no
    progress at all.
    """
    now = timezone.now()
    job = _queued_job()
    calls = []

    def route(*args, **kwargs):
        qs = mock.MagicMock()
        qs.exclude.return_value = qs  # `.exclude(id__in=...)`, as above
        calls.append(args)
        if len(calls) == 1:
            (
                qs.values.return_value.annotate.return_value.order_by.return_value.values_list.return_value.__getitem__.return_value
            ) = [11, 22]
        else:
            qs.order_by.return_value.__getitem__.return_value = [job]
        return qs

    m_objects.filter.side_effect = route
    m_bounds.side_effect = [RuntimeError("redis down"), (7200, 32)]

    rows = queueing._over_budget_rows(now, 100)

    assert rows == [job]
    # Organisation 11 was skipped whole and 22 was still asked.
    assert [c.args[0] for c in m_bounds.call_args_list] == [11, 22]
    assert all(c.kwargs["strict"] is True for c in m_bounds.call_args_list)


@mock.patch.object(queueing, "_org_queue_bounds", return_value=(7200, 32))
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "objects")
def test_a_row_the_ttl_arm_holds_is_not_counted_again_by_the_budget_arm(
    m_objects, m_mark, m_bounds
):
    """A row past BOTH its retention window and its budget satisfies both arms.
    Counted twice it spends two of the tick's `_EXPIRE_BATCH_LIMIT` positions on
    one job, so a tick that looks full has terminalized half as many rows and the
    rest wait a tick for nothing.
    """
    ttl_row = _queued_job()
    excludes = []

    def route(*args, **kwargs):
        qs = mock.MagicMock()
        qs.exclude.side_effect = lambda **kw: (excludes.append(kw), qs)[1]
        if kwargs:
            return qs
        if not hasattr(route, "n"):
            route.n = 0
        route.n += 1
        if route.n == 1:
            qs.order_by.return_value.__getitem__.return_value = [ttl_row]
        elif route.n == 2:
            (
                qs.values.return_value.annotate.return_value.order_by.return_value.values_list.return_value.__getitem__.return_value
            ) = [12]
        else:
            qs.order_by.return_value.__getitem__.return_value = []
        return qs

    m_objects.filter.side_effect = route

    with mock.patch.object(timezone, "now", return_value=timezone.now()):
        queueing.fail_expired_queued_jobs()

    # Both budget-arm queries -- the organisation select and that
    # organisation's rows -- exclude the TTL row and nothing else. Excluding in
    # only one still spends the position: the org select alone leaves the row
    # re-selected, the row select alone leaves an emptied organisation holding
    # a slice.
    assert len(excludes) == 2, excludes
    assert all(list(kw["id__in"]) == [ttl_row.id] for kw in excludes), excludes


def test_a_submit_that_lost_the_depth_race_is_refused_after_its_row_lands():
    """`queue_has_room` counts before the row exists, so every concurrent submit
    arriving at a nearly full queue reads the same count and all of them pass.
    The bound is then exceeded by however many were in flight, and the excess is
    staged documents the wait budget fails hours later -- the exact harm the
    bound was added to prevent, reached through the one path that does not go
    near it.

    Re-asked after the row lands, counting the rows AHEAD of this one so the
    answer is stable: a plain re-count would tell every racer the queue is over
    and they would all back out of a queue that had room for some.
    """
    with mock.patch.object(
        ev.AgentKVConcurrencyLimiter,
        "acquire_slot",
        return_value=SlotDecision(acquired=False, limit_type="organization"),
    ), mock.patch.object(
        ev, "queue_has_room", return_value=(True, 2)
    ), mock.patch.object(
        # Two already queued ahead of this row, at a bound of two: the count
        # the pre-check could not have seen.
        ev,
        "queued_ahead_of",
        return_value=2,
    ), mock.patch.object(
        ev, "stage_input", return_value="ref"
    ), mock.patch.object(
        ev.queueing, "payload_for", return_value={}
    ), mock.patch.object(
        ev.AgentKVJob, "save"
    ), mock.patch.object(
        ev.AgentKVJob, "mark_terminal", return_value=True
    ) as m_mark, mock.patch.object(
        ev, "promote_after_release"
    ) as m_promote:
        out = _accept(
            accepted_any=True,  # a batch: the refusal rides in this file's entry

            spec={
                "upload": mock.MagicMock(),
                "url": "",
                "pages_total": 1,
                "pages_selected": 1,
            },
            entry={"adapters": {}, "name": "kv", "keys": {}},
        )

    assert out["queued"] is False
    assert "waiting for a concurrency slot" in out["error"]
    # The row LANDED before it was refused, so it has to be terminalized --
    # left PENDING it would be a queue entry past the bound, which is the
    # defect rather than the fix.
    m_mark.assert_called_once()
    assert m_mark.call_args.args[2] == JobStatus.FAILED
    # The slot released by `_abandon_job` is offered on, as it is after every
    # other release. The promotion to NOT make is this file's own, which
    # `queued is False` above already says did not happen.
    m_promote.assert_called_once_with(12)


def test_a_refusal_that_lost_the_row_to_a_promoter_does_not_fail_a_running_job():
    """A lost admission claim must leave the job and its slot alone.

    See `_accept_one_file`. Fails if the guard is dropped: the release fires
    on a job this request no longer owns.
    """
    with mock.patch.object(
        ev.AgentKVConcurrencyLimiter,
        "acquire_slot",
        return_value=SlotDecision(acquired=False, limit_type="organization"),
    ), mock.patch.object(
        ev.AgentKVConcurrencyLimiter, "release"
    ) as m_release, mock.patch.object(
        ev, "queue_has_room", return_value=(True, 2)
    ), mock.patch.object(
        ev, "queued_ahead_of", return_value=2
    ), mock.patch.object(
        ev, "stage_input", return_value="ref"
    ), mock.patch.object(
        ev.queueing, "payload_for", return_value={}
    ), mock.patch.object(
        ev.AgentKVJob, "save"
    ), mock.patch.object(
        # The guarded UPDATE matching zero rows IS the promoter having won.
        ev.AgentKVJob,
        "mark_terminal",
        return_value=False,
    ) as m_mark:
        out = _accept(
            accepted_any=True,
            spec={
                "upload": mock.MagicMock(),
                "url": "",
                "pages_total": 1,
                "pages_selected": 1,
            },
            entry={"adapters": {}, "name": "kv", "keys": {}},
        )

    # The refusal was attempted, and guarded on the promoter's own predicate.
    assert m_mark.call_args.kwargs["require"] == queueing.QUEUED

    # THE LOAD-BEARING ASSERTION: the slot under this job id is the promoter's.
    m_release.assert_not_called()

    # And the caller is told what is true: the job is dispatched, not refused.
    assert out["error"] is None
    assert out["queued"] is False


def test_a_refusal_whose_status_write_fails_does_not_abort_the_batch():
    """A failed refusal write must preserve earlier batch handles, and the job.

    See `_accept_one_file`.
    """
    with mock.patch.object(
        ev.AgentKVConcurrencyLimiter,
        "acquire_slot",
        return_value=SlotDecision(acquired=False, limit_type="organization"),
    ), mock.patch.object(
        ev, "queue_has_room", return_value=(True, 2)
    ), mock.patch.object(
        ev, "queued_ahead_of", return_value=2
    ), mock.patch.object(
        ev, "stage_input", return_value="ref"
    ), mock.patch.object(
        ev.queueing, "payload_for", return_value={}
    ), mock.patch.object(
        ev.AgentKVJob, "save"
    ), mock.patch.object(
        ev.AgentKVJob, "mark_terminal", side_effect=RuntimeError("connection lost")
    ), mock.patch.object(
        ev, "promote_after_release"
    ):
        out = _accept(
            accepted_any=True,  # files already dispatched in this batch
            spec={
                "upload": mock.MagicMock(),
                "url": "",
                "pages_total": 1,
                "pages_selected": 1,
            },
            entry={"adapters": {}, "name": "kv", "keys": {}},
        )

    # The row is still QUEUED, so a promoter can dispatch it. Reporting the
    # refusal would bill the document twice, once here and once on the retry.
    assert out["error"] is None
    assert out["queued"] is True


def test_work_paused_by_the_master_stop_is_not_expired_on_resume():
    """Gating the budget arms on the stop froze nothing: both wait clocks kept
    running underneath, so the FIRST tick after an operator turned extraction
    back on found every paused job past its budget and did what this phase does
    -- wrote FAILED and DELETED the staged document. `sample.env` calls the stop
    reversible, and this module's own comment promised these rows resume.

    Driven through `fail_expired_queued_jobs` rather than `_over_budget_rows`,
    because the mark is written on one call and read on another through a cache
    that need not preserve a Python type -- which is where this first broke.
    """
    job = _queued_job()

    with override_settings(AGENT_KV_EXTRACTION_ENABLED=False):
        with mock.patch.object(AgentKVJob, "objects") as m_objects:
            _wire_expiry(m_objects, rows=[job])
            assert queueing.fail_expired_queued_jobs() == 0

    # Extraction back on, same tick's worth of rows: the pause does not count.
    with mock.patch.object(AgentKVJob, "mark_terminal", return_value=True) as m_mark:
        with mock.patch.object(AgentKVJob, "objects") as m_objects:
            _wire_expiry(m_objects, rows=[job])
            assert queueing.fail_expired_queued_jobs() == 0
    m_mark.assert_not_called()

    # And it is a pause, not an amnesty: once the mark is older than the
    # budget the arms run again, or a stop nobody ever lifts would be a
    # permanent stay of execution.
    from django.core.cache import cache

    cache.set(queueing._STOP_SEEN_KEY, (timezone.now() - timedelta(days=30)).timestamp())
    with mock.patch.object(AgentKVJob, "mark_terminal", return_value=True):
        with mock.patch.object(AgentKVJob, "objects") as m_objects:
            _wire_expiry(m_objects, rows=[job])
            assert queueing.fail_expired_queued_jobs() == 1


def test_a_re_count_that_fails_admits_the_file_instead_of_losing_the_batch():
    """`queued_ahead_of` runs OUTSIDE `_accept_one_file`'s try, beside
    `queue_has_room`, which is non-raising for exactly this reason: an
    exception here aborts a batch whose earlier files are already staged,
    dispatched and billed, and the caller gets a 500 carrying none of their
    handles. Admitting is the right failure: this file's upload is paid for
    too, and the advisory check already passed.
    """
    with mock.patch.object(AgentKVJob, "objects") as m_objects:
        m_objects.filter.side_effect = RuntimeError("statement cancelled")
        assert queueing.queued_ahead_of(12, timezone.now()) is None


def test_a_cache_outage_does_not_stop_the_retention_arm():
    """The TTL arm is deliberately ungated -- a row past `expires_at` holds a
    customer document past the window the docs state, and `run_ttl_cleanup`
    cannot reclaim it because that phase wants TERMINAL rows. Reading the
    pause mark happens first, so a cache that raises took the one phase that
    can reclaim those rows down with it.
    """
    job = _queued_job()
    job.expires_at = timezone.now() - timedelta(days=1)

    def route(*args, **kwargs):
        qs = mock.MagicMock()
        qs.exclude.return_value = qs
        qs.order_by.return_value.__getitem__.return_value = [job]
        return qs

    with mock.patch("django.core.cache.cache.get", side_effect=RuntimeError("redis")):
        with mock.patch.object(AgentKVJob, "mark_terminal", return_value=True) as m_mark:
            with mock.patch.object(queueing, "_drop_staged_input"):
                with mock.patch.object(queueing, "dispatch_terminal_webhook"):
                    with mock.patch.object(AgentKVJob, "objects") as m_objects:
                        m_objects.filter.side_effect = route
                        assert queueing.fail_expired_queued_jobs() == 1

    assert m_mark.call_args.kwargs["error"] == queueing.QUEUE_EXPIRED_ERROR


# A re-count that could not answer must ADMIT, not refuse: the helper returns
# None on a lookup failure and the wiring has to honour it, or a transient
# database error throws away an upload the caller has already paid for.
def test_a_submit_whose_re_count_fails_is_queued_not_refused():
    settings.AGENT_KV_QUEUEING_ENABLED = True
    queued = SlotDecision(acquired=False, limit_type="organization")

    with mock.patch.object(
        ev.AgentKVConcurrencyLimiter, "acquire_slot", return_value=queued
    ), mock.patch.object(
        ev, "queue_has_room", return_value=(True, 1)
    ), mock.patch.object(
        ev, "queued_ahead_of", return_value=None
    ), mock.patch.object(
        ev, "stage_input", return_value="ref"
    ), mock.patch.object(
        ev.queueing, "payload_for", return_value={}
    ), mock.patch.object(
        ev.AgentKVJob, "save"
    ), mock.patch.object(
        ev, "promote_after_release"
    ):
        out = _accept(
            spec={
                "upload": mock.MagicMock(),
                "url": "",
                "pages_total": 1,
                "pages_selected": 1,
            },
            entry={"adapters": {}, "name": "kv", "keys": {}},
        )

    assert out["queued"] is True
    assert out["error"] is None
