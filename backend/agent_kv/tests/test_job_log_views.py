"""The session-authenticated job/log surface the Logs screen calls.

Mocked at the ORM, like the rest of this suite. What these pin is the view's
contract -- what the access gate refuses, what the level filter means, what
ordering a caller can ask for -- not Django's ability to run a query.

Two of them do touch the real models, and deliberately: ``get_org_path`` and
DRF's ordering defaults are both pure introspection, need no database, and are
exactly the places where a silent change would cost a cross-tenant leak or an
unreadable log.
"""

import os
from unittest import mock

import django
import pytest
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from datetime import UTC, datetime, timedelta  # noqa: E402

from django.db.models import Q  # noqa: E402
from django.utils import timezone  # noqa: E402
from rest_framework.exceptions import NotFound, PermissionDenied  # noqa: E402

from agent_kv import access, job_log, job_views  # noqa: E402
from agent_kv.job_filters import AgentKVJobLogFilter  # noqa: E402
from agent_kv.job_serializers import AgentKVJobListSerializer  # noqa: E402
from agent_kv.models import AgentKVJob, AgentKVJobLog  # noqa: E402

JOB_ID = "11111111-2222-3333-4444-555555555555"

# Must equal `RETENTION_CODE` in
# frontend/src/components/logging/agent-kv-job-logs/AgentKvJobLogs.jsx.
RETENTION_CODE = "log_not_retained"


@pytest.fixture
def org():
    with mock.patch.object(access, "UserContext") as ctx:
        ctx.get_organization.return_value = mock.Mock(name="org")
        ctx.get_organization_identifier.return_value = "acme"
        yield ctx


@pytest.fixture
def jobs():
    with mock.patch.object(access, "AgentKVJob") as model:
        yield model


def _exists(model, value):
    """Make the gate's lookup find a job, or not.

    The gate reads `.first()`; `.exists()` is consulted only for the log line
    that distinguishes "unknown" from "not yours", so both are set.
    """
    model.objects.filter.return_value.first.return_value = (
        mock.Mock(name="job") if value else None
    )
    model.objects.filter.return_value.exists.return_value = value


class TestAccessGate:
    """``get_accessible_job`` -- the only thing authorizing a job id."""

    def test_a_job_in_this_org_is_allowed(self, org, jobs):
        _exists(jobs, True)
        assert access.get_accessible_job(JOB_ID) is not None

    def test_a_job_in_another_org_is_refused(self, org, jobs):
        _exists(jobs, False)
        with pytest.raises(PermissionDenied):
            access.get_accessible_job(JOB_ID)

    def test_an_unknown_id_is_refused_the_same_way(self, org, jobs):
        """Not a 404, so the response cannot be used to probe for job ids.

        Mirrors ``assert_execution_accessible``: the distinction is kept in the
        log line, not in the status code.
        """
        _exists(jobs, False)
        with pytest.raises(PermissionDenied):
            access.get_accessible_job(JOB_ID)

    def test_no_org_context_is_refused_without_consulting_the_org_filter(self, org, jobs):
        """Fail closed, and never fall through to an unscoped `exists()`.

        A `None` organization would make `filter(organization=None)` match every
        row whose organization is NULL rather than nothing, so the guard has to
        be on the context, not on the query.
        """
        org.get_organization.return_value = None
        _exists(jobs, True)
        with pytest.raises(PermissionDenied):
            access.get_accessible_job(JOB_ID)

    def test_the_gate_scopes_its_check_by_organization(self, org, jobs):
        _exists(jobs, True)
        access.get_accessible_job(JOB_ID)
        assert jobs.objects.filter.call_args.kwargs == {
            "pk": JOB_ID,
            "organization": org.get_organization.return_value,
        }


class TestLogQuerysetIsGated:
    def test_the_gate_runs_before_any_row_is_selected(self):
        """The gate is not advisory: it raises out of ``get_queryset`` itself.

        A gate called after the queryset was built, or in a method the router
        can reach around, would answer another org's id with an empty page.
        """
        view = job_views.AgentKVJobLogViewSet()
        view.kwargs = {"pk": JOB_ID}
        with mock.patch.object(
            job_views, "get_accessible_job", side_effect=PermissionDenied
        ) as gate:
            with mock.patch.object(job_log, "AgentKVJobLog") as rows:
                with pytest.raises(PermissionDenied):
                    view.get_queryset()
        gate.assert_called_once_with(JOB_ID)
        rows.objects.filter.assert_not_called()

    def test_retention_is_checked_before_any_row_is_selected(self):
        """An expired job's lines are refused while its rows still exist.

        Cleanup deletes a job's log with its files, but it runs separately and
        in capped batches -- so "the rows will be gone" is not the same as
        "the rows are gone", and ownership alone would serve a log the public
        endpoint refuses for the same job.
        """
        view = job_views.AgentKVJobLogViewSet()
        view.kwargs = {"pk": JOB_ID}
        with mock.patch.object(job_views, "get_accessible_job"):
            with mock.patch.object(
                job_views, "assert_logs_retained", side_effect=NotFound
            ) as retained:
                with mock.patch.object(job_log, "AgentKVJobLog") as rows:
                    with pytest.raises(NotFound):
                        view.get_queryset()
        retained.assert_called_once()
        rows.objects.filter.assert_not_called()

    def test_an_allowed_job_selects_only_that_job_s_lines(self):
        view = job_views.AgentKVJobLogViewSet()
        view.kwargs = {"pk": JOB_ID}
        job = AgentKVJob(id=JOB_ID, extractor="kv")
        with mock.patch.object(job_views, "get_accessible_job", return_value=job):
            with mock.patch.object(job_views, "assert_logs_retained"):
                with mock.patch.object(job_log, "AgentKVJobLog") as rows:
                    view.get_queryset()
        assert rows.objects.filter.call_args.kwargs == {"job": job}

    def test_a_multi_extractor_job_selects_its_children_s_lines(self):
        """And its own, which say what happened to the job as a whole."""
        view = job_views.AgentKVJobLogViewSet()
        view.kwargs = {"pk": JOB_ID}
        job = AgentKVJob(id=JOB_ID, extractor="multi")
        with mock.patch.object(job_views, "get_accessible_job", return_value=job):
            with mock.patch.object(job_views, "assert_logs_retained"):
                with mock.patch.object(job_log, "AgentKVJobLog") as rows:
                    view.get_queryset()
        assert rows.objects.filter.call_args.args == (
            Q(job__parent_id=JOB_ID) | Q(job=job),
        )


class TestOrgScopingOfLogRows:
    def test_the_discovered_org_path_for_a_log_row_is_through_its_job(self):
        """``AgentKVJobLog`` has no ``organization`` of its own.

        ``OrganizationFilterBackend`` finds the path by BFS over FK fields and
        fails CLOSED when it finds none, so a reorder that broke this would
        empty the Logs tab rather than leak -- but it would also be silent.
        This is the assertion that makes it loud.
        """
        from utils.models.org_path_discovery import get_org_path

        assert get_org_path(AgentKVJobLog) == "job__organization"

    def test_the_log_viewset_does_not_opt_out_of_org_filtering(self):
        """``skip_org_filter`` on this view would publish every org's logs."""
        from utils.filters.organization_filter import SKIP_ORG_FILTER

        assert getattr(job_views.AgentKVJobLogViewSet, SKIP_ORG_FILTER, False) is False
        assert getattr(job_views.AgentKVJobViewSet, SKIP_ORG_FILTER, False) is False

    def test_neither_viewset_overrides_the_default_filter_backends(self):
        """Overriding them drops ``OrganizationFilterBackend`` -- the backend's
        own docstring says viewsets MUST NOT, and the cost of doing it is a
        cross-tenant leak rather than a broken filter.
        """
        assert "filter_backends" not in vars(job_views.AgentKVJobLogViewSet)
        assert "filter_backends" not in vars(job_views.AgentKVJobViewSet)


class TestLevelFilterIsAMinimum:
    @pytest.mark.parametrize(
        "asked,expected",
        [
            ("INFO", {"INFO", "WARN", "ERROR"}),
            ("WARN", {"WARN", "ERROR"}),
            ("ERROR", {"ERROR"}),
        ],
    )
    def test_level_means_this_level_and_worse(self, asked, expected):
        """Same meaning as the public endpoint's ``level``.

        An equality match would answer the same question differently on the two
        surfaces: filtering to WARN would hide the ERROR that explains the run.
        """
        queryset = mock.Mock()
        AgentKVJobLogFilter().filter_min_level(queryset, "level", asked)
        assert set(queryset.filter.call_args.kwargs["level__in"]) == expected


class TestLogOrderingIsFixed:
    def test_a_caller_cannot_reorder_the_log(self):
        """``ordering_fields = []`` is the whole mechanism, so assert it holds.

        Unset, DRF reads ``None`` as "default to the serializer's fields" and a
        caller could sort by ``level`` or ``message``. This asserts the empty
        list through DRF's own resolution rather than by reading the attribute.
        """
        from utils.filters.ordering_filter import DeterministicOrderingFilter

        view = job_views.AgentKVJobLogViewSet()
        queryset = AgentKVJobLog.objects.all()
        request = mock.Mock()
        request.query_params = {"ordering": "level"}

        ordering = DeterministicOrderingFilter().get_ordering(request, queryset, view)

        assert ordering == ["id"]

    def test_the_default_order_is_oldest_first(self):
        assert job_views.AgentKVJobLogViewSet.ordering == ["id"]


class TestExecutionTime:
    def _seconds(self, dispatched, completed):
        job = mock.Mock(dispatched_at=dispatched, completed_at=completed)
        return AgentKVJobListSerializer().get_execution_time(job)

    def test_a_finished_job_reports_dispatch_to_completion(self):
        start = datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC)
        end = datetime(2026, 12, 7, 10, 2, 30, tzinfo=UTC)
        assert self._seconds(start, end) == 150.0

    def test_a_running_job_reports_nothing_rather_than_a_partial_figure(self):
        """The column is sortable; a live-ticking value reorders the table under
        the reader on every refresh.
        """
        start = datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC)
        assert self._seconds(start, None) is None

    def test_a_job_that_never_dispatched_reports_nothing(self):
        """Not zero, and not its queue wait.

        Measuring from ``created_at`` would report a job that sat behind the
        concurrency limit as having RUN for the time it spent waiting.
        """
        end = datetime(2026, 12, 7, 10, 2, 30, tzinfo=UTC)
        assert self._seconds(None, end) is None


class TestRetention:
    """``assert_logs_retained`` -- the same test the public endpoint applies.

    The public ``JobLogsView`` refuses a purged or expired job before reading
    its log. Repeating it here is not belt-and-braces: cleanup runs separately
    and in capped batches, so there is a window where an expired job still has
    lines, and a retention rule that holds on one surface and not the other is
    not a retention rule.
    """

    def _job(self, *, purged=False, expires_at=None):
        return mock.Mock(files_purged=purged, expires_at=expires_at)

    def test_a_live_job_is_served(self):
        future = timezone.now() + timedelta(hours=1)
        access.assert_logs_retained(self._job(expires_at=future))

    def test_a_job_with_no_expiry_is_served(self):
        """`expires_at` is nullable, and NULL means "no TTL set", not "expired"."""
        access.assert_logs_retained(self._job(expires_at=None))

    def test_an_expired_job_is_refused(self):
        past = timezone.now() - timedelta(seconds=1)
        with pytest.raises(NotFound) as refusal:
            access.assert_logs_retained(self._job(expires_at=past))
        assert refusal.value.detail.code == RETENTION_CODE

    def test_a_purged_job_is_refused_even_before_its_ttl(self):
        """`DELETE` purges immediately, and keeps a future `expires_at`."""
        future = timezone.now() + timedelta(hours=1)
        with pytest.raises(NotFound) as refusal:
            access.assert_logs_retained(self._job(purged=True, expires_at=future))
        assert refusal.value.detail.code == RETENTION_CODE

    def test_the_refusal_is_distinguishable_from_every_other_404(self):
        """The Logs screen keys on this code, so a rename here is a silent break.

        A bare `NotFound` is ambiguous on this route: DRF's pagination raises one
        for a page past the end, and an id that is not a UUID misses the
        `<uuid:pk>` converter and gets Django's. The screen absorbs ONLY this
        code and reports every other 404; dropping the kwarg would restore the
        bug of telling a reader their files were deleted when the real fault was
        a stale page number -- and without this assertion, nothing on either
        side of the wire would fail.
        """
        past = timezone.now() - timedelta(seconds=1)
        with pytest.raises(NotFound) as refusal:
            access.assert_logs_retained(self._job(expires_at=past))
        # Not the DRF default, which is what every other NotFound carries.
        assert refusal.value.detail.code != "not_found"
        # The literal the frontend compares against (AgentKvJobLogs.jsx).
        assert refusal.value.detail.code == "log_not_retained"
