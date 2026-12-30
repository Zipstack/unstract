import logging
import uuid

from account_v2.models import User
from django.core.validators import MinValueValidator
from django.db import DatabaseError, models, transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.utils import timezone
from utils.models.base_model import BaseModel
from utils.models.organization_mixin import DefaultOrganizationMixin

from agent_kv.constants import (
    MULTI_EXTRACTOR_NAME,
    TABLE_EXTRACTOR_NAME,
    V1_EXTRACTOR_NAME,
)

logger = logging.getLogger(__name__)


class AgentKVKey(DefaultOrganizationMixin, BaseModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=128)
    description = models.CharField(max_length=512, blank=True, default="")
    key = models.UUIDField(default=uuid.uuid4, unique=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name="agent_kv_keys_created",
    )
    modified_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name="+",
    )

    class Meta:
        db_table = "agent_kv_key"
        constraints = [
            models.UniqueConstraint(
                fields=["name", "organization"],
                name="unique_agent_kv_key_name_per_org",
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.organization})"


class JobStatus(models.TextChoices):
    PENDING = "PENDING"
    DISPATCHED = "DISPATCHED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class Funding(models.TextChoices):
    """Who pays for a job's models or OCR.

    ``PLATFORM`` is Unstract's own keys (a ``platform:<role>`` adapter id).
    ``FREE_TRIAL`` is a free-signup adapter (``AdapterInstance.is_friction_less``),
    also paid for by Unstract. ``OWN`` is the caller's own adapter.
    """

    PLATFORM = "platform"
    FREE_TRIAL = "free_trial"
    OWN = "own"


class UsageReportOutcome(models.TextChoices):
    """What the deployment's usage reporter did with a finished job."""

    SENT = "sent"
    NOT_BILLED = "not_billed"
    DEFERRED = "deferred"


class JobExtractor(models.TextChoices):
    """The extractor names a job row may record.

    `status` has had `choices` since 0001 and `extractor` was the one
    stringly-typed field without them -- so nothing but a reader's memory
    connected the column to `EXTRACTOR_ROUTES`.

    The column records which extractor RAN. Two other sets decide different
    questions and should not be read off this enum:

    * `EXTRACTOR_ROUTES` decides ROUTABILITY -- which executor and operation a
      name dispatches to. It and this enum are the same set, `{kv, table}`,
      plus `multi` here: the parent row of a multi-extractor job, which runs
      nothing and so has no route.
    * `enabled_extractors()` decides ACCEPTANCE at submit, per deployment, from
      the settings flags in `_EXTRACTOR_ENABLE_FLAGS`. That is the only one of
      the three that varies by environment.

    An earlier version of this paragraph said KV was listed here "even though
    this deployment refuses it" and that routing and this enum were
    "deliberately not the same thing". Both halves stopped being true when this
    branch routed `kv`: the sets are now identical, and refusal moved to
    `enabled_extractors()`. See `test_table_extractor_routing.py`.
    """

    KV = V1_EXTRACTOR_NAME
    TABLE = TABLE_EXTRACTOR_NAME
    #: Recorded on the PARENT of a multi-extractor job, which runs nothing
    #: itself. Not in `EXTRACTOR_ROUTES`, so it can never be dispatched.
    MULTI = MULTI_EXTRACTOR_NAME


class AgentKVJob(DefaultOrganizationMixin, BaseModel):
    TERMINAL = frozenset({JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED})

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    api_key = models.ForeignKey(
        AgentKVKey,
        on_delete=models.SET_NULL,
        null=True,
        related_name="jobs",
    )
    task_id = models.UUIDField(null=True, blank=True)
    # Which extractor this job ran. v1 dispatches exactly one per job, but
    # WHICH one is now a choice, and status/result key their payloads by it --
    # without this column a table job's output would be filed under `kv`.
    #
    # NO DEFAULT, deliberately. Migration 0002 added this column with
    # `default="kv"`, which was the historical truth at the time (the API
    # accepted exactly one extractor and it was always `kv`) and is now a
    # trap: a creation path that omits `extractor=` files a TABLE job as
    # `kv`, and `kv` is a valid key in `STAGE_NAMES_BY_EXTRACTOR`, so
    # `_status_document` hands back the KV stage list and silently drops
    # `table_extraction` from every status response. The job runs, the caller
    # is billed, and the stages array is empty with no warning logged --
    # because nothing is wrong as far as the filter can tell.
    #
    # With no default, an omission is loud instead: `""` matches no route, so
    # `dispatch_job` raises and the job terminalizes as FAILED with an error
    # the caller can see, and `_status_document` logs the unknown-extractor
    # warning. Which extractor ran is a fact about the job, not something with
    # a sensible default.
    extractor = models.CharField(max_length=32, choices=JobExtractor.choices)
    status = models.CharField(
        max_length=16,
        choices=JobStatus.choices,
        default=JobStatus.PENDING,
    )
    stage = models.CharField(max_length=32, blank=True, default="")
    stages = models.JSONField(default=dict, blank=True)
    pages_total = models.IntegerField(null=True, blank=True)
    #: Who paid for the LLM roles and for the OCR of this run, fixed at submit
    #: from the adapters it was dispatched with. ``OWN`` (the default) is also
    #: what a row predating the field reads as: nothing was platform-funded then.
    llm_funding = models.CharField(
        max_length=16, choices=Funding.choices, default=Funding.OWN
    )
    ocr_funding = models.CharField(
        max_length=16, choices=Funding.choices, default=Funding.OWN
    )
    #: The pages this job is billable for, written in the same guarded UPDATE
    #: that completes it (or that attaches a kept result to a cancelled row).
    #: NULL until then, and for FAILED rows, which are recorded and not billed.
    #: Always NULL on a multi-extractor parent: billing reads its children.
    pages_billable = models.IntegerField(null=True, blank=True)
    #: What the deployment's usage reporter did with this job (see
    #: `usage_reporting`); "" until it has. `usage_reported_at` is written with
    #: it, once: NULL is what `usage_reporting.UNREPORTED` selects on.
    usage_report = models.CharField(
        max_length=16, choices=UsageReportOutcome.choices, blank=True, default=""
    )
    usage_reported_at = models.DateTimeField(null=True, blank=True)
    #: Which adapters this run was dispatched with, by role -- four roles,
    #: ``{"llm": ..., "lite_llm": ..., "ink_llm": ..., "x2text": ...}``. Each
    #: value is either an org-validated adapter UUID or an exact
    #: ``platform:<role>`` id (an Unstract-run model).
    #:
    #: Recorded because adapter choice is now a per-request, caller-controlled,
    #: COST-BEARING decision (the `table` extractor runs on the submitter's own
    #: adapters, not operator env credentials). Without it the ids reached
    #: `executor_params` and nothing else: neither the status document nor
    #: `usage_summary` reported them, so "which model did job X use?" -- the
    #: first question in any billing dispute -- could only be answered by
    #: joining `usage_v2` on `run_id`, which the API cannot do and a customer
    #: cannot see at all.
    #:
    #: A dict with a `{}` default rather than nullable columns. `{}` means a
    #: row predating the field, not an extractor that needs no adapters.
    #:
    #: Ids only. Deliberately never `adapter_metadata` -- that is where the
    #: provider credentials live. The status document does not return this
    #: column raw: it echoes it through `echo_adapters`, which shows a
    #: configured label in place of a `platform:` id.
    adapters = models.JSONField(default=dict, blank=True)
    input_ref = models.CharField(max_length=512, blank=True, default="")
    # `input_ref` does not carry it.
    input_name = models.CharField(max_length=255, blank=True, default="")
    result_ref = models.CharField(max_length=512, blank=True, default="")
    usage_summary = models.JSONField(null=True, blank=True)
    error = models.TextField(blank=True, default="")
    dispatched_at = models.DateTimeField(null=True, blank=True)
    # When this job started waiting for a concurrency slot, for the rows whose
    # wait does NOT begin at `created_at`. A multi-extractor follower is
    # created at submit but is not waiting for a slot until its leader's OCR
    # pass ends and `dispatch_child` is refused one; before that it is waiting
    # for its leader, which is not a queue and must not be charged against the
    # queue budget. NULL therefore means "not waiting for a slot", and
    # `fail_expired_queued_jobs` reads it as exactly that -- a follower with
    # NULL here is healthy however long it has existed. A queued
    # single-extractor job keeps its `created_at` clock: it joins the queue at
    # submit, so the two are the same instant.
    queued_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    # When TTL cleanup last failed to delete one of this job's files. NULL means
    # "never attempted, or last attempt succeeded", and it is what separates
    # the two lanes run_ttl_cleanup processes: NOT NULL rows are retries, which
    # get a reserved slice of each batch, and NULL rows are new expirations,
    # which get the rest. Capping both is what stops either side starving the
    # other. See run_ttl_cleanup.
    cleanup_failed_at = models.DateTimeField(null=True, blank=True)
    # Set once this job's stored files have been destroyed on purpose: by an
    # explicit `DELETE /api/v1/agentic-extract/{job_id}` or by the TTL sweep. One-way, and
    # written UNCONDITIONALLY by both of those paths -- before the deletes are
    # attempted, and regardless of whether any individual delete succeeded.
    #
    # It exists because purge state CANNOT be inferred from `input_ref` /
    # `result_ref`, and three reverted attempts to do so are the evidence. Those
    # two columns carry three different meanings at once:
    #
    #   * blank  -- nothing was ever staged/produced, or
    #   * blank  -- it was staged/produced and then purged, or
    #   * SET    -- it was purged but the object delete FAILED, so the ref is
    #              deliberately kept as the handle `run_ttl_cleanup` retries
    #              from (see `storage.delete_job_files`).
    #
    # So neither "the ref is blank" nor "the ref is set" tells you whether the
    # caller asked for this job's data to be destroyed. This column does, and
    # it is the only thing that does.
    #
    # Two readers depend on that:
    #
    #   * `attach_result_to_cancelled` refuses to attach a late result to a
    #     purged job -- otherwise data the caller DELETEd becomes readable again.
    #   * `JobResultView` refuses to SERVE a purged job's result even when a ref
    #     survived a failed delete, which is the case a ref-based check cannot
    #     see at all.
    #
    # Deliberately NOT "the files are gone": a failed delete leaves this True
    # with the object still in the bucket and its ref still set, which is
    # exactly what lets TTL cleanup retry while the API already treats the job
    # as purged. "The caller asked for this to be destroyed" is a fact about the
    # request, so it is recorded as one instead of being re-derived later.
    files_purged = models.BooleanField(default=False)
    #: What a QUEUED job needs in order to be dispatched later, and the marker
    #: that it is queued at all. NULL on a job that was dispatched in its own
    #: request, and cleared the moment a promoter claims the job.
    #:
    #: Clearing it is also the ATOMIC CLAIM: `UPDATE ... WHERE status=PENDING
    #: AND dispatch_payload IS NOT NULL` returning 1 is what stops two
    #: concurrent promoters dispatching the same job twice. Load-bearing for
    #: correctness, not just storage.
    #:
    #: Costed deliberately: a schema may be AGENT_KV_MAX_SCHEMA_BYTES (256
    #: KiB), so one organisation at AGENT_KV_MAX_QUEUED_PER_ORG (35) can hold
    #: 8.75 MiB of mostly-identical schemas until they drain. The duplication
    #: buys a self-contained row, which a promoter running minutes after the
    #: request needs.
    dispatch_payload = models.JSONField(
        null=True,
        blank=True,
        db_comment=(
            "Schema and options for a job awaiting a concurrency slot. NULL "
            "for every job that is not queued; cleared atomically when a "
            "promoter claims the job."
        ),
    )
    #: Groups the N jobs one multi-file submit created.
    #:
    #: The "N files -> N jobs" decision is what keeps a batch from touching
    #: anything else on this row: each file keeps its own id, status, result,
    #: concurrency slot and billing attribution, and `input_ref` /
    #: `result_ref` stay the scalars the OSS<->cloud `executor_params`
    #: contract requires. This column is the only thing a batch adds, and it
    #: exists so a caller holding one handle can poll N jobs it did not keep
    #: ids for.
    #:
    #: NULL for a job submitted through the legacy single-file `file` field,
    #: whose response carries no batch handle to look it up by. Not defaulted
    #: to the job's own id: a non-NULL value here means "this job came from a
    #: batch submit", and `GET /batches/{id}` must not answer for a job whose
    #: caller was never given a batch id.
    batch_id = models.UUIDField(
        null=True,
        blank=True,
        db_comment=(
            "Groups the jobs created by one multi-file submit. NULL for a "
            "single-file submit through the legacy `file` field."
        ),
    )
    tags = models.JSONField(default=list, blank=True)
    custom_data = models.JSONField(null=True, blank=True)
    # The review queue the caller named at submit, empty when they named none.
    #
    # Stored rather than derived because it is part of the request and the
    # push happens later, at terminalize -- and because it is what a caller
    # needs back in order to call the approved-results endpoint, which is
    # keyed on the queue name rather than on this job's id.
    hitl_queue_name = models.CharField(max_length=50, blank=True, default="")
    # The queue `class` the review app assigned this job's push, recorded
    # because it is the `{class}` segment of the approved-results endpoint and
    # the caller cannot derive it. Written only when a push succeeded, so an
    # empty value means "nothing to read back", not "unknown".
    hitl_queue_class = models.CharField(max_length=64, blank=True, default="")
    # The review PACKET the caller named at submit, empty when they named
    # none. A packet groups documents reviewed together, and naming one is an
    # unconditional push: it beats both the queue name and any rules, which is
    # the precedence the API-deployment endpoint documents and enforces
    # (`DestinationConnector.handle_hitl_processing`: "packet_id takes
    # precedence - always push to packet queue").
    #
    # Short, because it is a packet's short id rather than a UUID -- the
    # validator caps it at 16 characters, which is what the enterprise app's
    # own generator produces. 32 here so a longer generator does not need a
    # migration to be accepted once the validator allows it.
    hitl_packet_id = models.CharField(
        max_length=32,
        blank=True,
        default="",
        db_comment=(
            "Review packet named at submit. Takes precedence over "
            "hitl_queue_name and hitl_rules: a packet push is unconditional. "
            "Empty when the caller named none."
        ),
    )
    # The rules that decided whether this job was pushed. Stored because the
    # decision is made at finalize, long after the request, and a reviewer
    # asking "why did this one come to me?" has nothing else to read.
    hitl_rules = models.JSONField(null=True, blank=True)
    # What those rules decided, in the words the evaluator used, e.g.
    # `matched: invoice_total.qa_status eq 'failed'`.
    #
    # Written only for a job that CARRIED rules, so a caller who named a queue
    # and no rules sees the response they saw before rules existed. How to
    # read it is `docs/agent-kv-api.md` §3d -- the decision TEXT says which
    # way it went, and field presence does not: a review app that returns no
    # queue class pushes successfully and stores a decision alone.
    #
    # Bounded because its text is built from the caller's own rule values.
    hitl_push_decision = models.CharField(max_length=512, blank=True, default="")
    # Whether the push put this job in its review queue. NULL until a push
    # was attempted, so a job that named no queue reads as it did before.
    # A queue name alone does not say it: rules can decline the job.
    hitl_pushed = models.BooleanField(null=True, default=None)

    # The review-record lifetime that governed this job, resolved from the
    # key's configuration at SUBMIT and stamped here. NULL means "whatever the
    # review app's own default is", which this repo deliberately does not
    # restate -- see `AgentKVHitlConfig.ttl_hours`.
    #
    # Stamped rather than looked up at finalize so the row explains itself: an
    # administrator who raises the TTL tomorrow has not silently changed what
    # the jobs running today were promised.
    hitl_ttl_hours = models.PositiveIntegerField(null=True, blank=True)
    webhook_url = models.URLField(max_length=1024, blank=True, default="")

    # Set on the CHILD rows of a multi-extractor job, NULL everywhere else.
    #
    # A child is an ordinary single-extractor job in every respect the
    # executor, the callback worker and the internal API can see: its own id,
    # staged input, stage reports, finalize, result, slot and TTL. What makes
    # it a child is only that the caller never addresses it -- every public
    # lookup filters `parent__isnull=True` -- and that it owns no webhook and
    # no review push; the parent does, once every child is terminal
    # (`agent_kv.multi.roll_up`).
    # Indexed by `agent_kv_job_parent_idx` in Meta, built CONCURRENTLY by
    # migration 0019, not by the FK's implicit index: that one is a plain
    # CREATE INDEX, which blocks writes to this table while it builds.
    parent = models.ForeignKey(
        "self",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="children",
        db_index=False,
    )
    # What a child needs to be dispatched LATER, by a request other than the
    # submit that accepted it: `{"schema": ..., "options": ...}`, both already
    # validated and `{{custom_data.*}}`-resolved. A follower waits for the OCR
    # leader (see `OCR_LEADER_ORDER`), so its dispatch happens in a stage
    # report or a sweep, neither of which has the request body. NULL on every
    # row that is not a child.
    dispatch_spec = models.JSONField(null=True, blank=True)

    class Meta:
        db_table = "agent_kv_job"
        indexes = [
            models.Index(fields=["organization", "status"]),
            models.Index(fields=["expires_at"]),
            # Serves BOTH of run_ttl_cleanup's lanes, each of which sorts by a
            # single column ascending behind a predicate on this index's
            # leading column:
            #   retries: WHERE cleanup_failed_at IS NOT NULL ORDER BY cleanup_failed_at
            #   fresh:   WHERE cleanup_failed_at IS NULL     ORDER BY expires_at
            # Deliberately a plain ascending index. The first version of that
            # query asked for `cleanup_failed_at ASC NULLS FIRST`, which a
            # btree index cannot serve (btree is NULLS LAST ascending), so
            # Postgres sorted every matching expired row before applying the
            # 500-row limit -- work that grew with the backlog. Splitting the
            # query removed the NULLS FIRST rather than adding a second index
            # with a non-default null order.
            models.Index(fields=["cleanup_failed_at", "expires_at"]),
            # PARTIAL, on the queue predicate. `queue_depth` counts and the
            # promoter selects FIFO on exactly these three columns, and both run
            # on every submit and every sweep tick -- on the one table in this
            # app that grows without bound. (organization, status) narrows to
            # PENDING but not to QUEUED, and with queueing a saturated
            # organisation's PENDING rows are the ones that accumulate, so the
            # index that matters is the one carrying only them.
            #
            # `created_at` is in the index so the promoter's `order_by` is
            # served by it rather than sorting the matches.
            #
            # The condition MUST stay identical to `queueing.QUEUED` --
            # `test_the_queue_index_covers_exactly_the_queue_predicate` fails
            # when it drifts, because a partial index whose predicate no longer
            # matches the query is simply never used and nothing else says so.
            models.Index(
                fields=["organization", "created_at"],
                name="agent_kv_job_queued_idx",
                condition=models.Q(
                    status=JobStatus.PENDING,
                    dispatched_at__isnull=True,
                    dispatch_payload__isnull=False,
                ),
            ),
            #
            # The expiry sweep's OTHER arm: a multi-extractor follower that
            # was offered a slot and refused one. The index above cannot serve
            # it -- its `dispatch_payload IS NOT NULL` predicate excludes
            # children, which carry `dispatch_spec` and never a payload -- and
            # the batch index cannot either, since children get no `batch_id`.
            # Without this the best plan was a BitmapOr over
            # `agent_kv_job_parent_idx`, which matches every multi-extractor
            # child row ever created, on a table retained for audit
            # indefinitely.
            #
            # `created_at` alone, NOT organisation-leading like the index
            # above: that one serves `promote_for_organization`, which filters
            # by organisation, while this sweep is installation-wide and
            # orders by `created_at` with a LIMIT. Leading with
            # `organization_id` would make it unusable for its own query.
            #
            # The condition MUST stay identical to `queueing.WAITING_FOLLOWER`
            # -- `test_the_waiting_child_index_covers_exactly_the_follower_predicate`
            # fails when it drifts, for the reason the index above gives.
            models.Index(
                fields=["created_at"],
                name="agent_kv_job_waiting_child_idx",
                condition=models.Q(
                    status=JobStatus.PENDING,
                    dispatched_at__isnull=True,
                    task_id__isnull=True,
                    parent__isnull=False,
                    queued_at__isnull=False,
                ),
            ),
            #
            # `GET /batches/{batch_id}`: equality on a UUID, so one column is
            # enough to make the lookup selective. The organisation predicate
            # the view adds for tenancy filters the handful of rows this
            # returns rather than needing to lead the index.
            # Partial: `batch_id` is NULL for every single-document submit
            # (the legacy `file` form) on the one table in this app that grows
            # without bound, and a NULL can never match the equality lookup
            # this serves. Indexing only the non-NULL rows carries the same
            # lookup at a fraction of the size.
            models.Index(
                fields=["batch_id"],
                name="agent_kv_job_batch_idx",
                condition=models.Q(batch_id__isnull=False),
            ),
            # The rules screen's field-suggestion lookup: newest completed
            # job for one key. `api_key` leads because it is the equality
            # predicate that selects the fewest rows, `status` is the second
            # equality, and `completed_at` serves the ORDER BY ... LIMIT 1 so
            # Postgres can walk the index backwards instead of sorting every
            # job the key has ever run. Without it that sort grows with the
            # key's history -- the same class of defect as d95bfea05.
            models.Index(
                fields=["api_key", "status", "completed_at"],
                name="agent_kv_job_key_status_done",
            ),
            # A multi-extractor parent's children (`job.children`), read on
            # every roll-up, and the CASCADE when a parent is deleted.
            models.Index(fields=["parent"], name="agent_kv_job_parent_idx"),
            # The dashboard: one organization's submitted jobs by creation time.
            models.Index(
                fields=["organization", "created_at"],
                name="agent_kv_job_org_created_idx",
                condition=models.Q(parent__isnull=True),
            ),
            # The page cap's count (`page_ledger.platform_pages_used`): one
            # organisation's jobs since a date, multi-extractor CHILDREN
            # INCLUDED, read under the organisation's advisory lock on every
            # platform-funded submit. The index above is partial on
            # `parent IS NULL`, so it cannot serve a count that includes the
            # children. Full, not partial: the count's other filters (funding,
            # status, dispatched_at) narrow rows the index has already found.
            # Named within Django's 30-character limit for index names.
            models.Index(
                fields=["organization", "created_at"],
                name="agent_kv_job_org_created_all",
            ),
            # The usage-report sweep's lookup (`usage_reporting.UNREPORTED`):
            # billable jobs not yet reported, oldest first. Partial, so it holds
            # only the few rows awaiting a report on the table that grows
            # without bound. The condition must match the billable and
            # unreported clauses of that predicate (it leaves out the multi
            # parent test, which the query adds: those rows have NULL
            # `pages_billable` anyway).
            models.Index(
                fields=["completed_at"],
                name="agent_kv_job_usage_unrep_idx",
                condition=models.Q(
                    pages_billable__isnull=False, usage_reported_at__isnull=True
                ),
            ),
        ]

    @property
    def is_multi(self) -> bool:
        return self.extractor == MULTI_EXTRACTOR_NAME

    @property
    def routes_to_review(self) -> bool:
        """Whether anything will push this job to human review.

        EITHER opt-in routes a copy, and a packet with no queue is a
        destination in its own right -- `push_completed_job` returns early
        only when both are empty, and `hitl_packet_id` is the
        highest-precedence of the four review sources.

        One predicate with one home, because this question was asked at four
        sites across three modules and three of them asked it as
        `hitl_queue_name` alone, so a packet-routed job was silently never
        pushed. Reading a bare `hitl_queue_name` anywhere outside this
        property is how that returns.

        Callers fetching with `.only()` must include BOTH columns.
        """
        return bool(
            (self.hitl_queue_name or "").strip() or (self.hitl_packet_id or "").strip()
        )

    @classmethod
    def mark_files_purged(cls, job_id, organization_id):
        """Record that this job's files are being destroyed; return the row as
        it is NOW.

        Two jobs in one call, and they have to be one call:

        1. Set ``files_purged`` -- UNCONDITIONALLY, before any delete is
           attempted -- and delete the job's execution log. It records the caller's intent, not the outcome, so a
           delete that fails must not leave it False (see the field's comment).
        2. Hand back the row read under ``SELECT ... FOR UPDATE``, so the caller
           deletes the files that actually exist rather than the ones its own
           earlier read saw.

        **Why the lock.** ``attach_result_to_cancelled`` can write a
        ``result_ref`` onto a CANCELLED row at any moment. Without serializing
        the two, this interleaving loses:

            purge reads the row        -> result_ref ""
            attach commits             -> result_ref set, file written
            purge sets files_purged
            purge deletes files from its STALE copy -> only the input
            purge blanks the refs it cleared

        which leaves a result file in the bucket that the purge never deleted,
        on a row whose ref it then blanked -- so TTL cleanup (whose candidate
        filter is ``input_ref > "" OR result_ref > ""``) can never reconsider
        it, and extracted customer data outlives its retention window with
        nothing pointing at it. Taking the row lock here, and taking it in
        ``attach_result_to_cancelled`` too, makes the two mutually exclusive:
        either the attach committed BEFORE this read (so its ref is in the row
        returned, and its file is deleted with everything else) or it runs
        after this commit (so it sees ``files_purged=True``, matches nothing,
        and its caller deletes the file it just wrote). There is no third
        interleaving.

        The lock is held only for the marker write -- the object-store deletes
        happen after it is released, on the row returned here. Blocking a
        concurrent attach for one UPDATE is the point; blocking it for the
        duration of a bucket round-trip is not.

        Returns the row, or ``None`` if it no longer exists (job rows are
        retained for the audit trail, so a caller that just read one can treat
        ``None`` as unreachable and fall back to its own copy).
        """
        with transaction.atomic():
            row = (
                cls.objects.select_for_update()
                .filter(id=job_id, organization_id=organization_id)
                .first()
            )
            if row is None:
                return None
            cls.objects.filter(id=job_id, organization_id=organization_id).update(
                files_purged=True
            )
            # The execution log goes with the files, under the same lock, so a
            # log report cannot land between the two (`JobLogReportView` takes
            # this lock too). The job row is kept for audit and would
            # otherwise hold its log forever.
            AgentKVJobLog.objects.filter(job_id=job_id).delete()
            row.files_purged = True
            return row

    #: Every condition a late result must still satisfy to be grafted onto a
    #: cancelled job. Declared once and used twice: by the authoritative
    #: filtered UPDATE in :meth:`attach_result_to_cancelled`, and by
    #: :meth:`can_attach_result`, which ``FinalizeView._salvage`` calls BEFORE
    #: it writes anything to object storage.
    #:
    #: One definition because the two must not drift. A pre-flight looser than
    #: the guard writes files the guard then refuses -- the orphan path. One
    #: tighter silently drops results the guard would have kept, which is the
    #: bug this whole salvage exists to fix.
    ATTACH_GUARD = {
        "status": JobStatus.CANCELLED,
        "result_ref": "",
        "files_purged": False,
    }

    @classmethod
    def can_attach_result(cls, job_id, organization_id) -> bool:
        """Whether :meth:`attach_result_to_cancelled` could succeed right now.

        Advisory, never authoritative: the row can change between this read
        and the guarded UPDATE, which is why the UPDATE keeps its own copy of
        every clause. What this buys is not correctness but restraint -- a
        callback redelivered after the result is already attached, or arriving
        for a job the caller has DELETEd, is refused before a result file is
        written for it. Those are the ordinary cases under at-least-once
        delivery, and each one used to write a file to object storage and then
        rely on a best-effort delete to take it back out again.
        """
        return cls.objects.filter(
            id=job_id, organization_id=organization_id, **cls.ATTACH_GUARD
        ).exists()

    @classmethod
    def attach_result_to_cancelled(
        cls, job_id, organization_id, *, result_ref, usage_summary=None
    ) -> bool:
        """Keep a paid-for result on a job that was CANCELLED mid-flight.

        The race this exists for: extraction completes -- OCR and LLM already
        spent and flushed by the engine -- and only then does the executor's
        final stage report land, by which time a cancel has terminalized the
        row. The executor returns success with the full output, and before this
        it went nowhere: ``FinalizeView.post`` short-circuited on the
        already-terminal row and never wrote it (the ordinary case,
        ``FinalizeView._salvage``), or wrote it and then DELETED it as an orphan
        when ``mark_terminal`` correctly declined to restatus a terminal row
        (the narrow case, ``FinalizeView._complete``). Either way the customer
        was billed for an answer that was destroyed, with ``GET result``
        reporting only ``{"success": false, "status": "cancelled"}`` and one
        INFO line.

        Deliberately NOT part of ``mark_terminal``, and deliberately unable to
        change ``status`` or ``completed_at``: the cancel stays won and stays
        visible. This adds a pointer to work that was already paid for, nothing
        more -- ``mark_terminal`` remains the only way to reach a terminal
        state. ``result_payload`` then serves the data alongside
        ``status: "cancelled"``.

        The guard is one filtered UPDATE, and every clause in it earns its place:

        * ``status=CANCELLED`` -- a COMPLETED or FAILED row already owns its
          outcome, and grafting a late callback's result onto it would either
          overwrite a real result or invent one for a run that failed.
        * ``result_ref=""`` -- idempotency under at-least-once delivery. A
          second callback matches nothing, returns False, and its caller deletes
          the file IT just wrote instead of orphaning it.
        * ``files_purged=False`` -- the purge guard. A job the caller DELETEd
          (or one the TTL sweep sent through) must never get a result back;
          doing so makes purged customer data readable again. **This cannot be
          expressed with the ref columns** -- that was attempt 1 (``result_ref``
          alone: DELETE blanks the refs and leaves exactly the row the filter
          matched) and attempt 2 (plus ``input_ref > ""``: unsound, because
          ``delete_job_files`` deliberately KEEPS a ref whose delete failed, so
          a non-blank ``input_ref`` does not prove the job was never purged).
          See the ``files_purged`` field comment.

        ``select_for_update`` around it is what stops ``mark_files_purged``
        interleaving between this guard and its write -- the full argument is in
        that method's docstring. Both sides must take the lock for either to be
        safe.

        Returns True when this call attached the result (and the caller must
        therefore keep the file), False when it did not (caller deletes it).
        """
        if not result_ref:
            return False
        from agent_kv.page_ledger import billable_pages_expr
        from agent_kv.usage_reporting import queue_report

        fields = {"result_ref": result_ref}
        if usage_summary is not None:
            fields["usage_summary"] = usage_summary
        with transaction.atomic():
            # Locked by identity only; the guard itself lives in the UPDATE
            # below so there is exactly one copy of it, in SQL.
            locked = (
                cls.objects.select_for_update()
                .filter(id=job_id, organization_id=organization_id)
                .first()
            )
            if locked is None:
                return False
            attached = cls.objects.filter(
                id=job_id, organization_id=organization_id, **cls.ATTACH_GUARD
            ).update(
                **fields,
                # Same statement as the attach: a kept result is billable.
                pages_billable=billable_pages_expr(usage_summary),
            )
            if attached:
                # In this transaction, so the report is queued with the attach.
                queue_report(job_id, organization_id)
            return bool(attached)

    @classmethod
    def mark_terminal(
        cls,
        job_id,
        organization_id,
        new_status,
        *,
        error="",
        result_ref="",
        usage_summary=None,
        require=None,
    ) -> bool:
        """The ONLY way to reach a terminal state (spec §5.4 write guard).

        Guarded UPDATE: at-least-once callbacks, cancel, and the sweep can all
        race; whoever lands first wins and everyone else no-ops.

        ``require`` adds caller-supplied filter kwargs to that same UPDATE, for
        a caller whose decision rests on MORE than "the row is not terminal".
        The sweep is the case: it picks candidates with one query and
        terminalizes them with another, and between the two a delayed dispatch
        can turn a long-PENDING row into a live DISPATCHED one. Without the
        extra clauses this would fail a running job and release its slot while
        the executor carries on spending -- and its finalize could not save the
        result, because the row is FAILED by then and only a CANCELLED row gets
        a second look. Re-stating the selection predicate in the write is what
        closes that window; it costs nothing when nothing raced.

        The `.exclude(status__in=TERMINAL)` below guards the ROW, not the
        argument -- so without the check that opens this method,
        `mark_terminal(..., JobStatus.RUNNING)` would stamp
        `status=RUNNING, completed_at=now()`: a row that reads as finished to
        every TTL/sweep query that keys off `completed_at`, is invisible to
        the terminal guard, and can never be terminalized again by anything
        that trusts `completed_at`. No caller does this today; the method is
        named for the invariant, so it enforces it rather than documenting it.
        """
        if new_status not in cls.TERMINAL:
            raise ValueError(
                f"mark_terminal called with non-terminal status {new_status!r}; "
                f"expected one of {sorted(cls.TERMINAL)}"
            )
        # `dispatch_payload` is cleared on every terminal transition. It is
        # the queue's work item, so on a terminal row it is dead weight that
        # nothing will ever read -- and it is the LARGEST column on the row,
        # carrying the caller's whole extractor schema. A queued job that is
        # cancelled or times out would otherwise keep it for the row's full
        # audit lifetime, which is the one case where the queue's own claim
        # (`update(dispatch_payload=None)`) never runs.
        fields = {
            "status": new_status,
            "completed_at": timezone.now(),
            "dispatch_payload": None,
        }
        if error:
            fields["error"] = error
        if result_ref:
            fields["result_ref"] = result_ref
        if usage_summary is not None:
            fields["usage_summary"] = usage_summary
        from agent_kv.notifications import notify_terminal
        from agent_kv.page_ledger import billable_pages_expr
        from agent_kv.usage_reporting import queue_report

        if new_status == JobStatus.COMPLETED:
            # Same statement as the status change; FAILED / CANCELLED are not billed.
            fields["pages_billable"] = billable_pages_expr(usage_summary)
        rows = cls.objects.filter(id=job_id, organization_id=organization_id)
        if require:
            rows = rows.filter(**require)
        # One transaction, so a job cannot finish and lose its notifications.
        with transaction.atomic():
            updated = rows.exclude(status__in=list(cls.TERMINAL)).update(**fields)
            if updated != 1:
                return False
            notify_terminal(job_id)
            if new_status == JobStatus.COMPLETED:
                queue_report(job_id, organization_id)
            if transaction.get_rollback():
                # `atomic` would undo the status without raising.
                raise DatabaseError(f"could not finish job {job_id}")
        return True


class JobLogLevel(models.TextChoices):
    INFO = "INFO"
    WARN = "WARN"
    ERROR = "ERROR"


class AgentKVJobLog(models.Model):
    """One line of a job's execution log.

    Read back by `GET <job_id>/logs`. Ordered by `id`, which is also the
    caller's cursor. Org scoping goes through the job, which every read and
    write looks up by job id and organization first. Deleted with the job's
    files (`JobStatusView.delete`, `run_ttl_cleanup`), since the job row
    itself is kept for audit.
    """

    LEVEL_ORDER = {JobLogLevel.INFO: 0, JobLogLevel.WARN: 1, JobLogLevel.ERROR: 2}

    id = models.BigAutoField(primary_key=True)
    job = models.ForeignKey(
        AgentKVJob, on_delete=models.CASCADE, related_name="logs", db_index=False
    )
    event_time = models.DateTimeField()
    level = models.CharField(max_length=8, choices=JobLogLevel.choices)
    stage = models.CharField(max_length=32, blank=True, default="")
    message = models.TextField()

    class Meta:
        db_table = "agent_kv_job_log"
        indexes = [models.Index(fields=["job", "id"], name="agent_kv_job_log_job_id_idx")]

    @property
    def extractor(self) -> str | None:
        """Whose run the line is from. None for one about a whole multi-extractor job."""
        return None if self.job.is_multi else self.job.extractor


class AgentKVHitlConfig(DefaultOrganizationMixin, BaseModel):
    """Standing review configuration for the Agent-KV API, per key.

    **Why not on the reserved workflow.** The review app keys its own
    `RuleEngine` and `HITLSettings` on a `Workflow`, and this API has only the
    one reserved row per organisation that exists to scope the queue. Reusing
    those tables would have meant a reserved workflow per key -- and
    `HITLQueue.workflow` is `on_delete=CASCADE`, so deleting a key would have
    destroyed every review a human had not yet finished. It would also have
    multiplied a pattern the review app's owners have not yet accepted. The
    reserved workflow stays exactly as it is: one per organisation, scoping
    only.

    **A row with no key is the organisation's default**, and a row with one
    overrides it for that key. That is why `key` is nullable rather than this
    being two models, and it is what makes "set it once for the whole org, then
    vary the noisy integration" possible without a second migration later.

    **Precedence, widest to narrowest:** organisation default, then the key's
    own row, then whatever the submit request itself carried.

    The request wins for two reasons. `hitl_queue_name` is already a
    documented submit field on `main`, so letting configuration override it
    would change the behaviour of a published one. And an integration needs
    to be able to ask for review of one batch without an administrator
    editing configuration.

    **The cost, stated rather than discovered:** a key holder can send
    a `rule_json` that never matches, or name a queue of their own, and
    escape the organisation's configured review. An organisation that wants its
    configuration binding rather than default needs a lock flag here -- one
    boolean, covering the queue name as well as the rules, deliberately not
    guessed at now.
    """

    #: Where an approved result is sent. The review app's own
    #: `SyncWithDestination` also offers `DB`, which means "the workflow's
    #: destination connector" -- and the reserved workflow has no endpoints, so
    #: there is nothing for it to name. Stored as a field rather than assumed,
    #: because the moment a second destination exists (a webhook to the job's
    #: own `webhook_url` is the obvious one) this becomes data rather than a
    #: redesign.
    SYNC_WITH_QUEUE = "Queue"
    SYNC_WITH_CHOICES = [(SYNC_WITH_QUEUE, "Queue")]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # NULL means "every key in this organisation that has no row of its own".
    key = models.ForeignKey(
        AgentKVKey,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="hitl_config",
    )
    # The queue a job from this key is pushed to when the request names none.
    # Empty means the request must name one, which is the behaviour that
    # shipped: naming a queue is the opt-in.
    hitl_queue_name = models.CharField(max_length=50, blank=True, default="")
    # The SAME document the submit request accepts, validated by the same
    # `hitl_rules` validator. One schema and one evaluator whichever side it
    # arrives from: a new metric or operator is added in one place, and a rule
    # built on this screen can be pasted into a request unchanged.
    hitl_rules = models.JSONField(null=True, blank=True)
    sync_with = models.CharField(
        max_length=50, choices=SYNC_WITH_CHOICES, default=SYNC_WITH_QUEUE
    )
    # NULL inherits the review app's own default rather than restating it here.
    # Duplicating `2160` in this repo would let the two drift with nothing
    # failing: the push would simply start stamping a different expiry.
    ttl_hours = models.PositiveIntegerField(null=True, blank=True)
    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    modified_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, related_name="+"
    )

    class Meta:
        db_table = "agent_kv_hitl_config"
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "key"],
                name="unique_agent_kv_hitl_config_per_key",
            ),
            # Postgres treats NULLs as DISTINCT in a unique index, so the
            # constraint above permits any number of rows with `key IS NULL` --
            # it would not stop a second organisation default being created,
            # and the resolver would then pick one of them arbitrarily. A
            # partial index on the NULL case is what actually enforces "one
            # default per organisation".
            models.UniqueConstraint(
                fields=["organization"],
                condition=models.Q(key__isnull=True),
                name="unique_agent_kv_hitl_config_org_default",
            ),
        ]

    def __str__(self):
        scope = self.key.name if self.key else "organization default"
        return f"Agent-KV HITL config ({scope})"


class AgentKVOrganizationRateLimit(DefaultOrganizationMixin, BaseModel):
    """Per-organisation concurrent-job ceiling for the Agent-KV API.

    **Why a row rather than the setting.** `AGENT_KV_CONCURRENT_LIMIT` is one
    integer for the whole installation, and it is set in no values file and no
    Terraform -- so every deployment has only ever run its code default, and
    raising the ceiling for one customer meant raising it for all of them via a
    deploy. A row makes that an edit.

    **An organisation with no row uses the setting**, which is why this is a
    sparse table rather than one row per organisation created up front: the
    common case stays the default, and a row exists only where someone chose a
    different number.

    `concurrent_job_limit`'s field default and `AGENT_KV_CONCURRENT_LIMIT`'s
    agree at 5 deliberately. `api_v2`'s equivalent has three defaults that
    disagree (field 5, constant 20, setting 20), so what a caller gets there
    depends on which path created their row. The field default applies only to
    a row saved without an explicit value; the setting is the fallback for
    having no row at all.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    concurrent_job_limit = models.PositiveIntegerField(
        default=5,
        validators=[MinValueValidator(1)],
        db_comment=(
            "Maximum number of Agent-KV jobs this organization may have "
            "extracting concurrently. Absent row means AGENT_KV_CONCURRENT_LIMIT."
        ),
    )

    class Meta:
        verbose_name = "Agent-KV Organization Rate Limit"
        verbose_name_plural = "Agent-KV Organization Rate Limits"
        db_table = "agent_kv_organization_rate_limit"
        constraints = [
            models.UniqueConstraint(
                fields=["organization"],
                name="unique_agent_kv_org_rate_limit",
            ),
        ]

    def __str__(self):
        return f"Agent-KV limit for {self.organization}: {self.concurrent_job_limit}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        _clear_org_limit_cache(self.organization_id)


class AgentKVOrganizationPageLimit(DefaultOrganizationMixin, BaseModel):
    """Per-organisation cap on platform-funded pages, raisable by support.

    **No row means the policy's own limit.** Like `AgentKVOrganizationRateLimit`
    this is sparse: a row exists only where support chose a different number for
    one customer, so raising a cap is an edit rather than a deploy and the
    common case stays on the policy.

    There is deliberately no cache and no cache-clearing receiver. The limit is
    read once per submit that uses platform-funded models, as one indexed
    lookup, so an edit takes effect on the next submit.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    platform_page_limit = models.PositiveIntegerField(
        validators=[MinValueValidator(1)],
        db_comment=(
            "Maximum platform-funded pages this organization may run, replacing "
            "the policy's limit. Absent row means the policy's limit."
        ),
    )

    class Meta:
        verbose_name = "Agent-KV Organization Page Limit"
        verbose_name_plural = "Agent-KV Organization Page Limits"
        db_table = "agent_kv_organization_page_limit"
        constraints = [
            models.UniqueConstraint(
                fields=["organization"],
                name="unique_agent_kv_org_page_limit",
            ),
        ]

    def __str__(self):
        return f"Agent-KV page limit for {self.organization}: {self.platform_page_limit}"


def _clear_org_limit_cache(organization_id) -> None:
    """Drop the cached ceiling for one organisation.

    Keyed on the organisation's PRIMARY KEY, not its `organization_id` slug,
    because that is what the limiter keys its Redis set and its cache on
    (`execution_views` passes `agent_kv_key.organization_id`). `api_v2` caches
    under the slug and so has to load the related row to invalidate; keying on
    the FK column means this never touches the database.

    Deferred to COMMIT. `agent_kv_set_org_limit` goes through
    `update_or_create`, which Django wraps in `transaction.atomic`, so clearing
    inline left a window in which a concurrent submit read the pre-edit row and
    wrote it back into the cache. `on_commit` fires immediately when there is
    no transaction, so the uncommitted case is unchanged.

    A value written back inside the transaction is served until its own TTL
    lapses, which is exactly as long as an operator waits for an edit they have
    already been told succeeded.
    """
    from django.core.cache import cache
    from django.db import transaction

    from agent_kv.rate_limiter import org_limit_cache_key

    key = org_limit_cache_key(str(organization_id))

    def _delete() -> None:
        # Contained, because this runs AFTER the commit. The row is already
        # durable by the time this fires, so letting a Redis failure escape
        # kills the management command with a traceback having already made the
        # change -- an operator then reads "it failed" and re-runs or escalates
        # against a row that was in fact written. django-redis raises by default
        # (this project sets no `IGNORE_EXCEPTIONS`), so a Redis outage really
        # does reach here.
        #
        # The stale ceiling this leaves is self-correcting: the key carries
        # AGENT_KV_ORG_LIMIT_CACHE_TTL_SECONDS, and a Redis that is down is not
        # serving the stale value either. Reporting it loudly is the whole fix.
        try:
            cache.delete(key)
        except Exception:
            logger.exception(
                "agent-kv could not invalidate the cached concurrency ceiling "
                "for organization %s; the row IS saved, and the old ceiling may "
                "apply for up to AGENT_KV_ORG_LIMIT_CACHE_TTL_SECONDS",
                organization_id,
            )

    transaction.on_commit(_delete)


@receiver(post_delete, sender=AgentKVOrganizationRateLimit)
def _clear_agent_kv_org_limit_cache_on_delete(sender, instance, **kwargs):
    """Deleting the row must fall the organisation back to the setting at once.

    Without this the cached override outlives the row for the whole TTL, so
    "remove the custom limit" appears to do nothing for ten minutes.
    """
    _clear_org_limit_cache(instance.organization_id)
