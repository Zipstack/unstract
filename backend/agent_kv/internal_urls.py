from django.db import transaction
from django.urls import path

from agent_kv.internal_views import (
    FinalizeView,
    JobLogReportView,
    StageReportView,
    SweepView,
    TTLCleanupView,
    UsageReportView,
)

# `non_atomic_requests` on finalize, sweep and stage, the three that DISPATCH:
# each promotes when a slot frees, and promotion cannot run inside an open
# transaction -- a worker cannot see an uncommitted row, so it picks up nothing
# while the claim is already written. Finalize is the ORDINARY promotion path,
# so under `DJANGO_ATOMIC_REQUESTS=True` this is the one that would stop the
# queue draining at all, leaving every queued job to the sweep. The flag ships
# False, so nothing hits this today; see `execution_urls.py` for why that is a
# reason to fix it rather than to leave it.
#
# Stage is the one that does not LOOK like a dispatcher: it stores a progress
# report. But the OCR leader's `document_processing` report is what releases
# every other extractor of a multi-extractor job -- `on_child_stage` ->
# `release_followers` -> `dispatch_child` -> `dispatch_job` -- so a
# multi-extractor job would stall at its leader's OCR with the followers'
# claims written and no executor able to read them.
urlpatterns = [
    path(
        "jobs/<uuid:job_id>/stage/",
        transaction.non_atomic_requests(StageReportView.as_view()),
        name="agent_kv_internal_stage",
    ),
    path(
        "jobs/<uuid:job_id>/logs/",
        JobLogReportView.as_view(),
        name="agent_kv_internal_logs",
    ),
    path(
        "jobs/<uuid:job_id>/finalize/",
        transaction.non_atomic_requests(FinalizeView.as_view()),
        name="agent_kv_internal_finalize",
    ),
    # Calls the deployment's reporter (a network call): no ambient transaction
    # around it.
    path(
        "jobs/<uuid:job_id>/report-usage/",
        transaction.non_atomic_requests(UsageReportView.as_view()),
        name="agent_kv_internal_report_usage",
    ),
    path(
        "sweep/",
        transaction.non_atomic_requests(SweepView.as_view()),
        name="agent_kv_internal_sweep",
    ),
    path(
        "ttl-cleanup/",
        TTLCleanupView.as_view(),
        name="agent_kv_internal_ttl_cleanup",
    ),
]
