"""Public Agent-KV execution routes.

``ValidateView`` is **deliberately not routed here**, and this is the full
rationale -- ``ValidateView``'s own docstring points at this file for it.

It compiles a `kv` keys schema through
``unstract.agent_kv_schema.compile_schema`` and does nothing else; the `table`
extractor's ``keys`` is ``{"target_table": ...}``, validated by
``TableKeysSerializer`` at submit.

The original reason was that `kv` was refused at submit, so advertising schema
validation for it would have been an incoherent contract. That reason is spent:
`kv` is routable now. What keeps the view unrouted is a different and narrower
decision -- publishing it adds a new public, rate-limited, key-authenticated
surface, which is a choice to make on its own merits rather than one that rides
along with enabling an extractor.

The view class and the schema package both stay in the tree. Deleting them
would force a content merge in the files the branch carrying the KV engine
rewrites most; leaving them makes restoring this endpoint one line.
"""

from django.db import transaction
from django.urls import path

from agent_kv.execution_views import (
    BatchStatusView,
    JobCancelView,
    JobLogsView,
    JobResultView,
    JobStatusView,
    SubmitView,
)

urlpatterns = [
    # `non_atomic_requests` on every view that can DISPATCH. Three do: submit,
    # and -- since queueing -- status and cancel, both of which call
    # `promote_after_release` when they free a slot. Dispatch inside an open
    # transaction cannot work: a worker cannot see a row that is not committed,
    # so it picks up nothing while the claim is already written, and the job
    # sits until the sweep reconciles it.
    #
    # The sync-wait case below is the sharpest version of the same problem, and
    # is why the flag was first added here.
    #
    # A sync-wait submit
    # (`timeout` > 0) polls for the job to terminalize while still inside the
    # request. Under `DJANGO_ATOMIC_REQUESTS=True` the whole view runs in one
    # transaction, so neither the job row nor the queue insert is COMMITTED
    # while that poll runs -- no worker can see work that is not yet visible,
    # so the job cannot start, and every positive `timeout` burns its full
    # duration and then returns 202. The caller is not told; they just never
    # get the inline result the flag was supposed to give them.
    #
    # The flag defaults to False and ships False (`charts/unstract-platform/
    # values.yaml`), so nothing hits this today -- this keeps the view correct
    # if an operator ever turns it on, rather than leaving a silent
    # degradation behind a config switch. The same precondition is already
    # documented for the RPC path in `pg_queue/executor_rpc.py`
    # (`wait_for_result`): dispatch must not be called inside an open
    # transaction. This view needs nothing from an implicit transaction --
    # the job insert is one statement and every terminal write is its own
    # guarded UPDATE.
    path(
        "",
        transaction.non_atomic_requests(SubmitView.as_view()),
        name="agent_kv_submit",
    ),
    # BEFORE the `<uuid:job_id>` pattern is irrelevant to matching -- `batches`
    # is not a UUID, so the converter rejects it either way -- but it keeps the
    # batch route next to the submit that mints the id.
    path(
        "batches/<uuid:batch_id>",
        BatchStatusView.as_view(),
        name="agent_kv_batch_status",
    ),
    path(
        "<uuid:job_id>",
        transaction.non_atomic_requests(JobStatusView.as_view()),
        name="agent_kv_status",
    ),
    path("<uuid:job_id>/result", JobResultView.as_view(), name="agent_kv_result"),
    path(
        "<uuid:job_id>/cancel",
        transaction.non_atomic_requests(JobCancelView.as_view()),
        name="agent_kv_cancel",
    ),
    path("<uuid:job_id>/logs", JobLogsView.as_view(), name="agent_kv_logs"),
]
