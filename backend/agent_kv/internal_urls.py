from django.urls import path

from agent_kv.internal_views import (
    FinalizeView,
    JobLogReportView,
    StageReportView,
    SweepView,
    TTLCleanupView,
    WebhookTargetView,
)

urlpatterns = [
    path(
        "jobs/<uuid:job_id>/stage/",
        StageReportView.as_view(),
        name="agent_kv_internal_stage",
    ),
    path(
        "jobs/<uuid:job_id>/logs/",
        JobLogReportView.as_view(),
        name="agent_kv_internal_logs",
    ),
    path(
        "jobs/<uuid:job_id>/finalize/",
        FinalizeView.as_view(),
        name="agent_kv_internal_finalize",
    ),
    path(
        "jobs/<uuid:job_id>/webhook-target/",
        WebhookTargetView.as_view(),
        name="agent_kv_internal_webhook_target",
    ),
    path(
        "sweep/",
        SweepView.as_view(),
        name="agent_kv_internal_sweep",
    ),
    path(
        "ttl-cleanup/",
        TTLCleanupView.as_view(),
        name="agent_kv_internal_ttl_cleanup",
    ),
]
