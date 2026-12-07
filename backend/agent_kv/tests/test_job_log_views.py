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

from datetime import UTC, datetime  # noqa: E402

from rest_framework.exceptions import PermissionDenied  # noqa: E402

from agent_kv import access, job_views  # noqa: E402
from agent_kv.job_filters import AgentKVJobLogFilter  # noqa: E402
from agent_kv.job_serializers import AgentKVJobListSerializer  # noqa: E402
from agent_kv.models import AgentKVJobLog  # noqa: E402

JOB_ID = "11111111-2222-3333-4444-555555555555"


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
    model.objects.filter.return_value.exists.return_value = value


class TestAccessGate:
    """``assert_job_accessible`` -- the only thing authorizing a job id."""

    def test_a_job_in_this_org_is_allowed(self, org, jobs):
        _exists(jobs, True)
        access.assert_job_accessible(JOB_ID)  # does not raise

    def test_a_job_in_another_org_is_refused(self, org, jobs):
        _exists(jobs, False)
        with pytest.raises(PermissionDenied):
            access.assert_job_accessible(JOB_ID)

    def test_an_unknown_id_is_refused_the_same_way(self, org, jobs):
        """Not a 404, so the response cannot be used to probe for job ids.

        Mirrors ``assert_execution_accessible``: the distinction is kept in the
        log line, not in the status code.
        """
        _exists(jobs, False)
        with pytest.raises(PermissionDenied):
            access.assert_job_accessible(JOB_ID)

    def test_no_org_context_is_refused_without_consulting_the_org_filter(self, org, jobs):
        """Fail closed, and never fall through to an unscoped `exists()`.

        A `None` organization would make `filter(organization=None)` match every
        row whose organization is NULL rather than nothing, so the guard has to
        be on the context, not on the query.
        """
        org.get_organization.return_value = None
        _exists(jobs, True)
        with pytest.raises(PermissionDenied):
            access.assert_job_accessible(JOB_ID)

    def test_the_gate_scopes_its_check_by_organization(self, org, jobs):
        _exists(jobs, True)
        access.assert_job_accessible(JOB_ID)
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
            job_views, "assert_job_accessible", side_effect=PermissionDenied
        ) as gate:
            with mock.patch.object(job_views, "AgentKVJobLog") as rows:
                with pytest.raises(PermissionDenied):
                    view.get_queryset()
        gate.assert_called_once_with(JOB_ID)
        rows.objects.filter.assert_not_called()

    def test_an_allowed_job_selects_only_that_job_s_lines(self):
        view = job_views.AgentKVJobLogViewSet()
        view.kwargs = {"pk": JOB_ID}
        with mock.patch.object(job_views, "assert_job_accessible"):
            with mock.patch.object(job_views, "AgentKVJobLog") as rows:
                view.get_queryset()
        assert rows.objects.filter.call_args.kwargs == {"job_id": JOB_ID}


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
