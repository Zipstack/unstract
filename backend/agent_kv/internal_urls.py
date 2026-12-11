from django.db import transaction
from django.urls import path

from agent_kv.internal_views import (
    FinalizeView,
    JobLogReportView,
    StageReportView,
    SweepView,
    TTLCleanupView,
)

# `non_atomic_requests` on finalize and sweep, the two that DISPATCH: both
# promote the queue when a slot frees, and promotion cannot run inside an open
# transaction -- a worker cannot see an uncommitted row, so it picks up nothing
# while the claim is already written. Finalize is the ORDINARY promotion path,
# so under `DJANGO_ATOMIC_REQUESTS=True` this is the one that would stop the
# queue draining at all, leaving every queued job to the sweep. The flag ships
# False, so nothing hits this today; see `execution_urls.py` for why that is a
# reason to fix it rather than to leave it.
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
        transaction.non_atomic_requests(FinalizeView.as_view()),
        name="agent_kv_internal_finalize",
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
