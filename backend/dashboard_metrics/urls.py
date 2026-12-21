"""URL configuration for Dashboard Metrics API."""

from django.urls import path
from rest_framework.urlpatterns import format_suffix_patterns

from .views import DashboardMetricsViewSet

# ViewSet action mappings
metrics_list = DashboardMetricsViewSet.as_view({"get": "list"})
metrics_detail = DashboardMetricsViewSet.as_view({"get": "retrieve"})
metrics_summary = DashboardMetricsViewSet.as_view({"get": "summary"})
metrics_series = DashboardMetricsViewSet.as_view({"get": "series"})
metrics_overview = DashboardMetricsViewSet.as_view({"get": "overview"})
metrics_live_summary = DashboardMetricsViewSet.as_view({"get": "live_summary"})
metrics_live_series = DashboardMetricsViewSet.as_view({"get": "live_series"})
metrics_health = DashboardMetricsViewSet.as_view({"get": "health"})
metrics_recent_activity = DashboardMetricsViewSet.as_view({"get": "recent_activity"})
metrics_attention = DashboardMetricsViewSet.as_view({"get": "attention"})
metrics_attribution = DashboardMetricsViewSet.as_view({"get": "attribution"})
metrics_superextract = DashboardMetricsViewSet.as_view({"get": "superextract"})
metrics_workflow_token_usage = DashboardMetricsViewSet.as_view(
    {"get": "workflow_token_usage"}
)
metrics_page_totals = DashboardMetricsViewSet.as_view({"get": "page_totals"})

urlpatterns = format_suffix_patterns(
    [
        # Main list endpoint
        path("", metrics_list, name="metrics-list"),
        # Summary statistics
        path("summary/", metrics_summary, name="metrics-summary"),
        # Time series data
        path("series/", metrics_series, name="metrics-series"),
        # Quick overview (last 7 days)
        path("overview/", metrics_overview, name="metrics-overview"),
        # Live data from source tables
        path("live-summary/", metrics_live_summary, name="metrics-live-summary"),
        path("live-series/", metrics_live_series, name="metrics-live-series"),
        # Recent activity (real-time processing events)
        path("recent-activity/", metrics_recent_activity, name="metrics-recent-activity"),
        # Per-workflow LLM token usage breakdown
        path(
            "workflow-token-usage/",
            metrics_workflow_token_usage,
            name="metrics-workflow-token-usage",
        ),
        # Pages from workflow runs and from Prompt Studio
        path("page-totals/", metrics_page_totals, name="metrics-page-totals"),
        # SuperExtract usage
        path("superextract/", metrics_superextract, name="metrics-superextract"),
        # Dashboard attention feed and failure attribution (PB-T14)
        path("attention/", metrics_attention, name="metrics-attention"),
        path("attribution/", metrics_attribution, name="metrics-attribution"),
        # Health check endpoint
        path("health/", metrics_health, name="metrics-health"),
        # Individual metric detail
        path("<uuid:pk>/", metrics_detail, name="metrics-detail"),
    ]
)
