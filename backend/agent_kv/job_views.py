"""Session-authenticated read surface for Agent-KV jobs and their logs.

**Why this exists next to ``execution_views.py`` rather than reusing it.** The
public ``GET /api/v1/agentic-extract/{job_id}/logs`` sets
``authentication_classes = []`` and gates on ``@AgentKVKeyValidator
.validate_api_key``: it wants the caller's Agent-KV key as a bearer token. A
browser session does not have one, and putting a customer's extraction key into
frontend code to read a log is not an option. So the Logs screen needs an
org-scoped, cookie-authenticated pair of endpoints, which is all these are.

**Why not a fifth ``execution_entity``.** ``ExecutionFilter.Meta.model`` is
``WorkflowExecution`` and the four entities resolve through ``entity_condition``
on a workflow relation. ``AgentKVJob`` has no FK to ``Workflow`` or
``WorkflowExecution`` -- it hangs off ``AgentKVKey`` and ``organization`` -- so
there is no join that would make it a fifth choice on that filter. The Logs
screen therefore switches base URL per tab and this serves the one tab.

Read-only on purpose: job rows are written by submit and the finalize callback,
log rows by the worker through the internal endpoint. Nothing here should offer
a write.
"""

import logging

from django.db.models.query import QuerySet
from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.versioning import URLPathVersioning
from utils.pagination import CustomPagination

from agent_kv import job_log
from agent_kv.access import assert_logs_retained, get_accessible_job
from agent_kv.job_filters import AgentKVJobFilter, AgentKVJobLogFilter
from agent_kv.job_serializers import AgentKVJobListSerializer, AgentKVJobLogSerializer
from agent_kv.models import AgentKVJob

logger = logging.getLogger(__name__)


class AgentKVJobViewSet(viewsets.ReadOnlyModelViewSet):
    """Jobs in the current organization, newest first.

    ``IsAuthenticated`` alone, deliberately **not** ``IsOrganizationAdmin`` as
    the key viewset uses. A key grants extraction and is a credential; a job log
    carries step names, reason codes, counts and timings and never document
    content, so it is the same class of thing as the existing Logs screen and
    is gated the same way. Requiring admin would mean nobody doing QA or support
    could read a failing job without being handed an admin role.
    """

    versioning_class = URLPathVersioning
    permission_classes = [IsAuthenticated]
    serializer_class = AgentKVJobListSerializer
    pagination_class = CustomPagination
    filterset_class = AgentKVJobFilter
    ordering_fields = ["created_at", "completed_at", "status"]
    ordering = ["-created_at"]

    def get_queryset(self) -> QuerySet:
        # No explicit org filter: the global ``OrganizationFilterBackend`` scopes
        # this by ``organization``, the model's own FK. ``select_related`` because
        # the serializer reads ``api_key.name`` on every row.
        # Parents and single-extractor jobs only: a multi-extractor job's
        # children are its runs, not jobs anyone submitted, and listing them
        # would show one submission as three rows.
        return AgentKVJob.objects.select_related("api_key").filter(parent__isnull=True)


class AgentKVJobLogViewSet(viewsets.ReadOnlyModelViewSet):
    """One job's log lines, oldest first.

    ``ordering`` is fixed to ``seq``: a log read in any other order is not a
    log. Narrowing is done with ``level`` and ``after`` instead, which is also
    how the public endpoint does it.

    ``ordering_fields = []`` is what fixes it, and the empty list is load-bearing
    rather than tidy. Leaving the attribute unset does **not** mean "no client
    ordering" -- DRF reads ``ordering_fields = None`` as "default to the
    serializer's fields", so a caller could sort the log by ``level`` or
    ``message``. An empty list is the only value that rejects every ``?ordering=``
    term and falls back to this view's own ``ordering``.
    """

    versioning_class = URLPathVersioning
    permission_classes = [IsAuthenticated]
    serializer_class = AgentKVJobLogSerializer
    pagination_class = CustomPagination
    filterset_class = AgentKVJobLogFilter
    ordering_fields: list[str] = []
    ordering = ["id"]

    def get_queryset(self) -> QuerySet:
        job_id = self.kwargs.get("pk")

        # The job id in the URL is all that addresses these lines, so it is what
        # gets authorized -- without this another org's id would answer 200 with
        # an empty page, which reads as "this job produced no logs".
        job = get_accessible_job(job_id)
        # Ownership is not the whole test. Cleanup deletes a job's log with its
        # files, but it runs separately and in capped batches, so an expired job
        # can still HAVE lines; serving them would make this route hand back a
        # log the public endpoint refuses for the same job.
        assert_logs_retained(job)

        # ``AgentKVJobLog`` has no ``organization`` of its own;
        # ``OrganizationFilterBackend`` discovers ``job__organization`` by BFS
        # and fails closed if it ever cannot. ``test_job_log_views`` pins that
        # discovered path so a field reorder cannot quietly change it.
        # A multi-extractor job's lines are its children's (`job_log.lines_of`).
        return job_log.lines_of(job).select_related("job")
