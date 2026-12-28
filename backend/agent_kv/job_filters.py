"""Filters for the session-authenticated ``agent-kv/jobs/`` routes.

Shaped on ``workflow_manager.execution.filter.ExecutionFilter`` because the
Logs screen sends the same query parameters for every tab: the date range comes
from one shared ``RangePicker`` and the id search from one shared column
filter, so a tab whose backend spelled either differently would silently ignore
the control the user just used.
"""

from django_filters import rest_framework as filters

from agent_kv.models import AgentKVJob, AgentKVJobLog, JobExtractor, JobStatus


class AgentKVJobFilter(filters.FilterSet):
    id = filters.UUIDFilter()
    # Lookup with query params: created_at_after, created_at_before -- the
    # names the Logs screen's RangePicker already sends.
    created_at = filters.DateTimeFromToRangeFilter()
    status = filters.MultipleChoiceFilter(field_name="status", choices=JobStatus.choices)
    extractor = filters.ChoiceFilter(choices=JobExtractor.choices)

    class Meta:
        model = AgentKVJob
        fields = []


class AgentKVJobLogFilter(filters.FilterSet):
    """``level`` is a MINIMUM, not an equality match.

    The public endpoint's ``level`` means "this level and worse", and a reader
    who filters to WARN on one surface and gets only WARN on the other has been
    handed a different answer to the same question. ``after`` is likewise the
    public endpoint's cursor, so a client can page either surface the same way.
    """

    level = filters.ChoiceFilter(
        choices=[(name, name) for name in AgentKVJobLog.LEVEL_ORDER],
        method="filter_min_level",
    )
    after = filters.NumberFilter(field_name="id", lookup_expr="gt")

    class Meta:
        model = AgentKVJobLog
        fields = []

    def filter_min_level(self, queryset, name, value):
        floor = AgentKVJobLog.LEVEL_ORDER[value]
        return queryset.filter(
            level__in=[
                level
                for level, rank in AgentKVJobLog.LEVEL_ORDER.items()
                if rank >= floor
            ]
        )
