"""Unit tests for Agent-KV terminal callback tasks (spec §5.3).

Mirrors ``tests/test_ide_callback.py``'s style: task functions are called
directly (bypassing Celery task machinery) since we're testing callback
logic, not Celery routing. ``_get_api_client`` and ``send_webhook`` are
mocked at the ``ide_callback.agent_kv_tasks`` import site.
"""

import logging
from unittest.mock import MagicMock, patch

import pytest

_PATCH_GET_CLIENT = "ide_callback.agent_kv_tasks._get_api_client"
_PATCH_SEND_WEBHOOK = "ide_callback.agent_kv_tasks.send_webhook"
_PATCH_ASYNC_RESULT = "celery.result.AsyncResult"

_UNKNOWN = "Executor failed without an error message"
_CRASHED = "The job failed because of an internal error."


@pytest.fixture
def mock_api():
    """A mocked InternalAPIClient whose agent_kv_finalize succeeds with a webhook."""
    api = MagicMock()
    api.agent_kv_finalize.return_value = {
        "finalized": True,
        "webhook_url": "https://example.com/hook",
        "status": "completed",
    }
    return api


@pytest.fixture
def cb_kwargs():
    """Standard callback_kwargs, matching agent_kv.dispatch.dispatch_job's shape."""
    return {"job_id": "job-1", "org_id": "org-1"}


# ---------------------------------------------------------------------------
# agent_kv_complete
# ---------------------------------------------------------------------------


class TestAgentKvComplete:
    def _call(self, result_dict, callback_kwargs=None):
        from ide_callback.agent_kv_tasks import agent_kv_complete

        return agent_kv_complete(result_dict, callback_kwargs)

    @patch(_PATCH_SEND_WEBHOOK)
    @patch(_PATCH_GET_CLIENT)
    def test_success_path_finalizes_true_with_engine_result(
        self, mock_get_client, mock_send_webhook, mock_api, cb_kwargs
    ):
        mock_get_client.return_value = mock_api
        result_dict = {
            "success": True,
            "data": {
                "output": {"field_1": "value_1"},
                "usage_summary": {"total_tokens": 42},
            },
            "error": None,
        }

        result = self._call(result_dict, cb_kwargs)

        mock_api.agent_kv_finalize.assert_called_once_with(
            "job-1",
            "org-1",
            success=True,
            result={"field_1": "value_1"},
            usage_summary={"total_tokens": 42},
        )
        assert result == {"job_id": "job-1", "finalized": True}

    @patch(_PATCH_SEND_WEBHOOK)
    @patch(_PATCH_GET_CLIENT)
    def test_missing_output_and_usage_summary_default_to_empty(
        self, mock_get_client, mock_send_webhook, mock_api, cb_kwargs
    ):
        mock_get_client.return_value = mock_api
        result_dict = {"success": True, "data": {}, "error": None}

        self._call(result_dict, cb_kwargs)

        mock_api.agent_kv_finalize.assert_called_once_with(
            "job-1", "org-1", success=True, result={}, usage_summary=None
        )

    @patch(_PATCH_SEND_WEBHOOK)
    @patch(_PATCH_GET_CLIENT)
    def test_a_failure_forwards_the_salvaged_extraction(
        self, mock_get_client, mock_send_webhook, mock_api, cb_kwargs
    ):
        """A failed run can still carry an extraction, and it must reach the
        backend.

        The `kv` engine fails a job whose `calculations` run failed, while the
        extraction itself succeeded and was already billed, so the executor
        hands the record over rather than destroying it. This arm used to call
        finalize with `error` alone, which undid that one hop later and left
        the customer paying for an answer they could not read back.

        Note the shape: on the FAILURE path `data` is the salvaged engine
        fields FLAT, not `{"output": ...}` as on the success path, so it is
        forwarded whole rather than unwrapped.

        This is `agent_kv_complete` only. `agent_kv_error` -- the error link,
        taken when the executor RAISED -- has no structured result to forward
        and still sends `error` alone.
        """
        mock_get_client.return_value = mock_api
        salvage = {
            "success": False,
            "error": "executor failed: calculation execution timed out",
            "record": {"invoice_number": "INV-9"},
            "normalized_record": {"invoice_number": "INV-9"},
            "keys": [{"key_path": "invoice_number", "qa_status": "passed"}],
        }
        result_dict = {
            "success": False,
            "data": salvage,
            "error": "executor failed: calculation execution timed out",
        }

        self._call(result_dict, cb_kwargs)

        mock_api.agent_kv_finalize.assert_called_once_with(
            "job-1",
            "org-1",
            success=False,
            error="executor failed: calculation execution timed out",
            result=salvage,
        )

    @patch(_PATCH_SEND_WEBHOOK)
    @patch(_PATCH_GET_CLIENT)
    def test_executor_reported_failure_finalizes_false_with_error(
        self, mock_get_client, mock_send_webhook, mock_api, cb_kwargs
    ):
        mock_get_client.return_value = mock_api
        result_dict = {"success": False, "data": None, "error": "boom"}

        self._call(result_dict, cb_kwargs)

        mock_api.agent_kv_finalize.assert_called_once_with(
            "job-1", "org-1", success=False, error="boom", result={}
        )

    @patch(_PATCH_SEND_WEBHOOK)
    @patch(_PATCH_GET_CLIENT)
    def test_a_crash_the_orchestrator_caught_is_logged_not_stored(
        self, mock_get_client, mock_send_webhook, mock_api, cb_kwargs, caplog
    ):
        from unstract.sdk1.execution.context import ExecutionContext
        from unstract.sdk1.execution.orchestrator import ExecutionOrchestrator

        mock_get_client.return_value = mock_api
        executor = MagicMock()
        executor.execute.side_effect = OSError("/app/private/path")
        context = ExecutionContext(
            executor_name="x", operation="y", run_id="r", execution_source="api"
        )
        with patch(
            "unstract.sdk1.execution.orchestrator.ExecutorRegistry.get",
            return_value=executor,
        ):
            result = ExecutionOrchestrator().execute(context).to_dict()

        self._call(result, cb_kwargs)

        mock_api.agent_kv_finalize.assert_called_once_with(
            "job-1", "org-1", success=False, error=_CRASHED, result={}
        )
        assert "error=OSError: /app/private/path" in caplog.text

    @patch(_PATCH_SEND_WEBHOOK)
    @patch(_PATCH_GET_CLIENT)
    def test_executor_failure_with_no_error_message_uses_fallback(
        self, mock_get_client, mock_send_webhook, mock_api, cb_kwargs
    ):
        mock_get_client.return_value = mock_api
        result_dict = {"success": False, "data": None, "error": None}

        self._call(result_dict, cb_kwargs)

        mock_api.agent_kv_finalize.assert_called_once_with(
            "job-1", "org-1", success=False, error=_UNKNOWN, result={}
        )

    @patch(_PATCH_SEND_WEBHOOK)
    @patch(_PATCH_GET_CLIENT)
    def test_none_callback_kwargs_uses_empty_defaults(
        self, mock_get_client, mock_send_webhook, mock_api
    ):
        mock_get_client.return_value = mock_api
        result_dict = {"success": True, "data": {"output": {}}, "error": None}

        result = self._call(result_dict, None)

        mock_api.agent_kv_finalize.assert_called_once_with(
            "", "", success=True, result={}, usage_summary=None
        )
        assert result["job_id"] == ""

    @patch(_PATCH_SEND_WEBHOOK)
    @patch(_PATCH_GET_CLIENT)
    def test_returns_finalized_false_when_finalize_says_so(
        self, mock_get_client, mock_send_webhook, cb_kwargs
    ):
        """A duplicate/late callback: the backend reports finalized=False."""
        api = MagicMock()
        api.agent_kv_finalize.return_value = {
            "finalized": False,
            "webhook_url": "",
            "status": "completed",
        }
        mock_get_client.return_value = api
        result_dict = {"success": True, "data": {"output": {}}, "error": None}

        result = self._call(result_dict, cb_kwargs)

        assert result == {"job_id": "job-1", "finalized": False}

    @patch(_PATCH_SEND_WEBHOOK)
    @patch(_PATCH_GET_CLIENT)
    def test_finalize_raising_is_logged_and_reraised(
        self, mock_get_client, mock_send_webhook, cb_kwargs, caplog
    ):
        """agent_kv_complete mirrors ide_index_complete: log, then re-raise."""
        import logging

        api = MagicMock()
        api.agent_kv_finalize.side_effect = RuntimeError("backend unreachable")
        mock_get_client.return_value = api
        result_dict = {"success": True, "data": {"output": {}}, "error": None}

        with caplog.at_level(logging.ERROR, logger="ide_callback.agent_kv_tasks"):
            with pytest.raises(RuntimeError, match="backend unreachable"):
                self._call(result_dict, cb_kwargs)

        assert "agent_kv_complete callback failed" in caplog.text
        mock_send_webhook.assert_not_called()


# ---------------------------------------------------------------------------
# agent_kv_error
# ---------------------------------------------------------------------------


class TestAgentKvError:
    def _call(self, failed_task_id, callback_kwargs=None):
        from ide_callback.agent_kv_tasks import agent_kv_error

        return agent_kv_error(failed_task_id, callback_kwargs)

    @patch(_PATCH_SEND_WEBHOOK)
    @patch(_PATCH_GET_CLIENT)
    def test_error_link_logs_the_result_backend_error_and_stores_a_generic_one(
        self, mock_get_client, mock_send_webhook, mock_api, cb_kwargs, caplog
    ):
        mock_get_client.return_value = mock_api
        mock_async_result = MagicMock()
        mock_async_result.result = RuntimeError("executor crashed")

        with patch(_PATCH_ASYNC_RESULT, return_value=mock_async_result):
            result = self._call("failed-task-1", cb_kwargs)

        mock_api.agent_kv_finalize.assert_called_once_with(
            "job-1", "org-1", success=False, error=_CRASHED
        )
        assert "error=executor crashed" in caplog.text
        assert result == {"job_id": "job-1", "finalized": True}

    @patch(_PATCH_SEND_WEBHOOK)
    @patch(_PATCH_GET_CLIENT)
    def test_error_link_falls_back_when_no_result_available(
        self, mock_get_client, mock_send_webhook, mock_api, cb_kwargs, caplog
    ):
        mock_get_client.return_value = mock_api
        mock_async_result = MagicMock()
        mock_async_result.result = None

        with patch(_PATCH_ASYNC_RESULT, return_value=mock_async_result):
            self._call("failed-task-2", cb_kwargs)

        assert f"error={_UNKNOWN}" in caplog.text

        mock_api.agent_kv_finalize.assert_called_once_with(
            "job-1", "org-1", success=False, error=_CRASHED
        )

    @patch(_PATCH_SEND_WEBHOOK)
    @patch(_PATCH_GET_CLIENT)
    def test_error_link_falls_back_when_lookup_raises(
        self, mock_get_client, mock_send_webhook, mock_api, cb_kwargs
    ):
        mock_get_client.return_value = mock_api

        with patch(_PATCH_ASYNC_RESULT, side_effect=RuntimeError("backend down")):
            self._call("failed-task-3", cb_kwargs)

        mock_api.agent_kv_finalize.assert_called_once_with(
            "job-1", "org-1", success=False, error=_CRASHED
        )

    @patch(_PATCH_SEND_WEBHOOK)
    @patch(_PATCH_GET_CLIENT)
    def test_a_swallowed_lookup_failure_is_logged_with_its_traceback(
        self, mock_get_client, mock_send_webhook, mock_api, cb_kwargs, caplog
    ):
        """The handler was a bare `except Exception: pass`.

        `test_error_link_falls_back_when_lookup_raises` above asserts only the
        `_UNKNOWN` fallback -- which the bare `pass` also produced, so that test
        is byte-identical before and after the fix and cannot detect it.

        What actually changed is that the cause is now recoverable. The common
        case is a kombu deserialization failure: the executor raised a
        cloud-plugin exception class that this OSS image cannot import, so the
        result backend HAS the error and this process cannot read it.

        `exc_info` is asserted, not just the message: without the traceback the
        log says a lookup failed but not what failed, which for an unimportable
        exception class is the entire diagnosis.
        """
        with caplog.at_level(logging.WARNING):
            with patch(_PATCH_ASYNC_RESULT, side_effect=RuntimeError("backend down")):
                self._call("failed-task-3b", cb_kwargs)

        # Matched by CONTENT, not by position. The callback also logs its own
        # terminal ERROR ("agent_kv executor task failed: ..."), so taking
        # `records[0]` would let this pass against a bare `pass` by picking up
        # an unrelated record -- which it did on the first cut of this test.
        matching = [
            r
            for r in caplog.records
            if r.levelno >= logging.WARNING and "result backend" in r.getMessage()
        ]
        assert len(matching) == 1, (
            "expected exactly one warning about the unreadable result backend; "
            f"got {[r.getMessage() for r in caplog.records]}. Restoring the "
            "bare `pass` makes this the failing assertion."
        )
        record = matching[0]
        assert "failed-task-3b" in record.getMessage(), record.getMessage()
        assert record.exc_info is not None, (
            "logged without exc_info -- the traceback is the diagnosis when the "
            "cause is an exception class this image cannot import"
        )

    @patch(_PATCH_SEND_WEBHOOK)
    @patch(_PATCH_GET_CLIENT)
    def test_none_callback_kwargs_uses_empty_defaults(
        self, mock_get_client, mock_send_webhook, mock_api
    ):
        mock_get_client.return_value = mock_api

        with patch(_PATCH_ASYNC_RESULT, return_value=MagicMock(result=None)):
            result = self._call("failed-task-4", None)

        mock_api.agent_kv_finalize.assert_called_once_with(
            "", "", success=False, error=_CRASHED
        )
        assert result["job_id"] == ""

    @patch(_PATCH_SEND_WEBHOOK)
    @patch(_PATCH_GET_CLIENT)
    def test_pg_transport_explicit_error_preferred_over_async_result(
        self, mock_get_client, mock_send_webhook, mock_api, caplog
    ):
        """PG-queue self-chained path: callback_kwargs carries the real error.

        ``queue_backend/pg_queue/consumer.py``'s ``_chain_continuation`` injects
        the executor's real error into ``callback_kwargs["error"]`` because the
        PG path runs the executor eagerly and never writes a Celery result
        backend entry under ``failed_task_id`` -- so this must be preferred
        over (and must skip) the ``AsyncResult`` lookup entirely.
        """
        mock_get_client.return_value = mock_api
        pg_cb_kwargs = {"job_id": "job-1", "org_id": "org-1", "error": "real cause"}

        with patch(_PATCH_ASYNC_RESULT) as mock_async_result_cls:
            result = self._call("failed-task-pg-1", pg_cb_kwargs)

        mock_async_result_cls.assert_not_called()
        assert "error=real cause" in caplog.text
        mock_api.agent_kv_finalize.assert_called_once_with(
            "job-1", "org-1", success=False, error=_CRASHED
        )
        assert result == {"job_id": "job-1", "finalized": True}

    @patch(_PATCH_SEND_WEBHOOK)
    @patch(_PATCH_GET_CLIENT)
    def test_pg_transport_empty_explicit_error_falls_back_to_async_result(
        self, mock_get_client, mock_send_webhook, mock_api, caplog
    ):
        """An empty-string explicit error must not be logged as the cause --
        it's falsy, so it falls through to the result-backend lookup (then
        ``_UNKNOWN``), same as an absent explicit error.
        """
        mock_get_client.return_value = mock_api
        pg_cb_kwargs = {"job_id": "job-1", "org_id": "org-1", "error": ""}
        mock_async_result = MagicMock()
        mock_async_result.result = RuntimeError("real backend cause")

        with patch(_PATCH_ASYNC_RESULT, return_value=mock_async_result):
            self._call("failed-task-empty-error", pg_cb_kwargs)

        assert "error=real backend cause" in caplog.text

        mock_api.agent_kv_finalize.assert_called_once_with(
            "job-1", "org-1", success=False, error=_CRASHED
        )

    @patch(_PATCH_SEND_WEBHOOK)
    @patch(_PATCH_GET_CLIENT)
    def test_finalize_raising_propagates_instead_of_reporting_success(
        self, mock_get_client, mock_send_webhook, cb_kwargs, caplog
    ):
        """A finalize that fails must NOT be reported as a completed callback.

        This test previously asserted `result is None` -- pinning the silence as
        a contract. That silence was the bug: `agent_kv_error` is the sole
        terminalizer of a failed job, and returning None makes the consumer
        record SUCCESS, delete the message and move on. No retry, no dead
        letter, no failed-task record; the job sat in RUNNING until the sweep
        terminalized it with "Job timed out", overwriting the real executor
        error. Inverted rather than deleted, because the old assertion is
        exactly what a regression would restore.

        Reported as 2.4 in the branch review.
        """
        import logging

        api = MagicMock()
        api.agent_kv_finalize.side_effect = RuntimeError("backend unreachable")
        mock_get_client.return_value = api

        with (
            patch(_PATCH_ASYNC_RESULT, return_value=MagicMock(result=None)),
            caplog.at_level(logging.ERROR, logger="ide_callback.agent_kv_tasks"),
            pytest.raises(Exception, match="backend unreachable"),
        ):
            self._call("failed-task-6", cb_kwargs)

        assert "agent_kv_error callback failed" in caplog.text
        mock_send_webhook.assert_not_called()

    def test_agent_kv_error_is_configured_to_retry_before_giving_up(self):
        """The retry budget is what turns a momentary backend blip into a
        delayed terminalization rather than a stranded job.
        """
        from ide_callback.agent_kv_tasks import agent_kv_error

        assert agent_kv_error.max_retries == 3
        assert Exception in agent_kv_error.autoretry_for

    @patch(_PATCH_SEND_WEBHOOK)
    @patch(_PATCH_GET_CLIENT)
    def test_agent_kv_error_matches_its_siblings_failure_posture(
        self, mock_get_client, mock_send_webhook, cb_kwargs
    ):
        """Both callbacks must RAISE when finalize fails -- neither may swallow.

        These two are the success and failure halves of one contract: whichever
        one runs is the SOLE terminalizer of the job, so a finalize that fails
        silently leaves the row in RUNNING until the sweep overwrites the real
        error with "Job timed out". `agent_kv_error` used to catch, log and
        `return None`, which the consumer records as SUCCESS -- no retry, no
        dead letter, no failed-task record.

        The previous version of this test asserted
        `agent_kv_complete is not None` and `agent_kv_error.max_retries is not
        None`, which is true of essentially any task object and could not fail
        for the reason the test names. It is the behaviour that has to be
        pinned, so both callbacks are actually driven here with a finalize that
        blows up.
        """
        from ide_callback.agent_kv_tasks import agent_kv_complete, agent_kv_error

        api = MagicMock()
        api.agent_kv_finalize.side_effect = RuntimeError("backend unreachable")
        mock_get_client.return_value = api

        with pytest.raises(RuntimeError):
            agent_kv_complete(
                {"success": True, "data": {"output": {}}, "error": None}, cb_kwargs
            )

        with patch(_PATCH_ASYNC_RESULT, return_value=MagicMock(result="boom")):
            with pytest.raises(RuntimeError):
                agent_kv_error.run("failed-task-posture", cb_kwargs)

        # And neither may fire a webhook off a finalize that did not happen --
        # telling the caller a job is terminal when the row never moved is
        # worse than telling them nothing.
        assert not mock_send_webhook.called


# ---------------------------------------------------------------------------
# Webhook firing rules (shared by both callbacks)
# ---------------------------------------------------------------------------


class TestWebhookFiring:
    """Webhook fires iff finalize returns finalized=True AND a non-empty webhook_url."""

    def _call_complete(self, callback_kwargs, api):
        from ide_callback.agent_kv_tasks import agent_kv_complete

        with patch(_PATCH_GET_CLIENT, return_value=api):
            result_dict = {"success": True, "data": {"output": {"x": 1}}, "error": None}
            return agent_kv_complete(result_dict, callback_kwargs)

    @patch(_PATCH_SEND_WEBHOOK)
    def test_a_fresh_finalize_sends_nothing_from_here(self, mock_send_webhook, cb_kwargs):
        """The terminal webhook is the BACKEND's to queue, not this worker's.

        It used to be sent right here, which tied the notification to the
        finalize RESPONSE surviving: lose that response and the retry saw an
        already-terminal row, reported `finalized: False`, and this declined
        to send -- correctly, since a non-fresh finalize is indistinguishable
        from the ordinary duplicate whose webhook already went out. The caller
        was never told. `FinalizeView` now enqueues `agent_kv_finalized` on
        the request that won the guard instead.
        """
        api = MagicMock()
        api.agent_kv_finalize.return_value = {
            "finalized": True,
            "webhook_url": "https://example.com/hook",
            "status": "completed",
            "webhook_enqueued": True,
        }

        self._call_complete(cb_kwargs, api)

        mock_send_webhook.assert_not_called()

    @patch(_PATCH_SEND_WEBHOOK)
    def test_a_backend_that_did_not_queue_one_still_gets_an_inline_send(
        self, mock_send_webhook, cb_kwargs
    ):
        """The rollout case: this worker has stopped sending inline, but the
        backend answering it is old enough not to enqueue.

        Without the gate BOTH sides stay silent and the notification is lost
        outright -- the job finishes, the callback is acknowledged, nothing is
        delivered. `webhook_enqueued` absent is exactly how an older backend's
        response reads, so no version check is involved.
        """
        api = MagicMock()
        api.agent_kv_finalize.return_value = {
            "finalized": True,
            "webhook_url": "https://example.com/hook",
            "status": "completed",
            # note: no `webhook_enqueued`
        }

        self._call_complete(cb_kwargs, api)

        mock_send_webhook.assert_called_once_with(
            "https://example.com/hook",
            {"job_id": "job-1", "status": "completed"},
            allow_insecure=False,
        )

    @patch(_PATCH_SEND_WEBHOOK)
    def test_an_explicit_false_is_treated_the_same_as_absent(
        self, mock_send_webhook, cb_kwargs
    ):
        """A job with no `webhook_url` reports False, but so would a backend
        that tried to queue one and could not. Both mean "still yours".
        """
        api = MagicMock()
        api.agent_kv_finalize.return_value = {
            "finalized": True,
            "webhook_url": "https://example.com/hook",
            "status": "completed",
            "webhook_enqueued": False,
        }

        self._call_complete(cb_kwargs, api)

        assert mock_send_webhook.call_count == 1

    @patch(_PATCH_SEND_WEBHOOK)
    def test_webhook_not_fired_on_duplicate_finalize_false(
        self, mock_send_webhook, cb_kwargs
    ):
        """Duplicate/late finalize: finalized=False must not re-fire the webhook,
        even though the job (from an earlier finalize) still carries a webhook_url.
        """
        api = MagicMock()
        api.agent_kv_finalize.return_value = {
            "finalized": False,
            "webhook_url": "https://example.com/hook",
            "status": "completed",
        }

        self._call_complete(cb_kwargs, api)

        mock_send_webhook.assert_not_called()

    @patch(_PATCH_SEND_WEBHOOK)
    def test_webhook_not_fired_when_url_empty(self, mock_send_webhook, cb_kwargs):
        """finalized=True but the job has no webhook configured: nothing to call."""
        api = MagicMock()
        api.agent_kv_finalize.return_value = {
            "finalized": True,
            "webhook_url": "",
            "status": "completed",
        }

        self._call_complete(cb_kwargs, api)

        mock_send_webhook.assert_not_called()

    @patch(_PATCH_SEND_WEBHOOK)
    def test_the_error_link_sends_nothing_from_here_either(
        self, mock_send_webhook, cb_kwargs
    ):
        """Same ownership change as the success path: a FAILED job's terminal
        webhook is queued by the backend, which knows it terminalized the row
        to `failed`, rather than sent from here on the finalize response.
        """
        from ide_callback.agent_kv_tasks import agent_kv_error

        api = MagicMock()
        api.agent_kv_finalize.return_value = {
            "finalized": True,
            "webhook_url": "https://example.com/hook",
            "status": "failed",
            "webhook_enqueued": True,
        }

        with (
            patch(_PATCH_GET_CLIENT, return_value=api),
            patch(_PATCH_ASYNC_RESULT, return_value=MagicMock(result=None)),
        ):
            agent_kv_error("failed-task-5", cb_kwargs)

        mock_send_webhook.assert_not_called()


def _run_like_the_consumer(task_name, callback_kwargs):
    """Run a webhook task as the PG consumer does, following its own retries.

    Returns the countdown of each retry it enqueued.
    """
    from ide_callback import agent_kv_tasks as akt

    waits = []
    pending = [{"callback_kwargs": callback_kwargs}]

    def _dispatch(name, *, kwargs, queue, fairness, countdown):
        assert (name, queue) == (task_name, "agent_kv_callback")
        waits.append(countdown)
        pending.append(kwargs)

    with patch.object(akt, "dispatch", side_effect=_dispatch):
        while pending:
            getattr(akt, task_name).apply(kwargs=pending.pop(0), throw=True)
    return waits


class TestWebhookDeliveryResult:
    """A webhook that does not land is retried: 4 calls at most, further and
    further apart, as the docs promise.
    """

    _CB = {
        "job_id": "job-1",
        "webhook_url": "https://hook.example/x",
        "status": "failed",
    }

    @pytest.mark.parametrize("task_name", ["agent_kv_finalized", "agent_kv_cancelled"])
    @pytest.mark.parametrize(
        "outcome", [{"return_value": False}, {"side_effect": OSError("reset")}]
    )
    def test_a_failing_webhook_is_called_four_times_with_growing_gaps(
        self, task_name, outcome
    ):
        with patch(_PATCH_SEND_WEBHOOK, **outcome) as mock_send:
            waits = _run_like_the_consumer(task_name, self._CB)

        assert mock_send.call_count == 4
        # The status survives the retries.
        assert mock_send.call_args.args[1] == {"job_id": "job-1", "status": "failed"}
        assert len(waits) == 3
        assert waits[0] >= 30
        assert waits[0] < waits[1] < waits[2]

    def test_a_webhook_that_recovers_is_not_called_again(self):
        with patch(_PATCH_SEND_WEBHOOK, side_effect=[False, True]) as mock_send:
            waits = _run_like_the_consumer("agent_kv_finalized", self._CB)

        assert mock_send.call_count == 2
        assert len(waits) == 1

    @patch(_PATCH_SEND_WEBHOOK, return_value=False)
    def test_a_retry_that_cannot_be_enqueued_raises(self, mock_send):
        """Raising leaves the message to the queue's own redelivery."""
        from ide_callback import agent_kv_tasks as akt

        with (
            patch.object(akt, "dispatch", side_effect=RuntimeError("queue down")),
            patch.object(akt.time, "sleep"),
            pytest.raises(RuntimeError, match="queue down"),
        ):
            akt.agent_kv_finalized.apply(kwargs={"callback_kwargs": self._CB}, throw=True)

    @patch(_PATCH_SEND_WEBHOOK, return_value=False)
    def test_a_failed_enqueue_is_retried_without_calling_the_webhook_again(
        self, mock_send
    ):
        from ide_callback import agent_kv_tasks as akt

        down = RuntimeError("queue down")
        with (
            patch.object(akt, "dispatch", side_effect=[down, down, None]) as dispatch,
            patch.object(akt.time, "sleep"),
        ):
            akt.agent_kv_finalized.apply(kwargs={"callback_kwargs": self._CB}, throw=True)

        mock_send.assert_called_once()
        assert dispatch.call_count == 3
        assert dispatch.call_args.kwargs["kwargs"]["callback_kwargs"]["attempt"] == 2

    @patch(_PATCH_SEND_WEBHOOK, return_value=True)
    def test_a_delivered_finalize_webhook_announces_the_backend_s_status(self, mock_send):
        """The status comes from the backend, which knows what it terminalized
        the row to -- this worker does not guess. `failed` proves it is read
        from the payload rather than defaulted to `completed`.
        """
        from ide_callback.agent_kv_tasks import agent_kv_finalized

        out = agent_kv_finalized.apply(
            kwargs={
                "callback_kwargs": {
                    "job_id": "job-1",
                    "webhook_url": "https://hook.example/x",
                    "status": "failed",
                }
            }
        ).get()

        # The frozen `{job_id, status}` shape (spec 6.7/7.1) -- the terminal
        # notification carries no `result_available`.
        mock_send.assert_called_once_with(
            "https://hook.example/x",
            {"job_id": "job-1", "status": "failed"},
            allow_insecure=False,
        )
        assert out == {"job_id": "job-1", "status": "failed"}


class TestTheResultAvailableFollowUp:
    """A cancellation notification that turns out to be incomplete.

    The job was cancelled while its extraction was finishing, so the engine had
    already flushed its OCR and LLM usage and the backend keeps the paid-for
    result on the cancelled row rather than discarding it
    (`AgentKVJob.attach_result_to_cancelled`). The cancellation webhook went out
    the moment that cancel won and nothing follows it -- so a webhook-driven
    caller, who has no reason to poll a job they were told was cancelled, would
    never learn the answer is there. `result_attached` is the one case where a
    NON-fresh finalize still owes a notification.
    """

    @patch(_PATCH_SEND_WEBHOOK, return_value=True)
    def test_a_salvaged_result_notifies_even_though_finalized_is_false(self, mock_send):
        from ide_callback import agent_kv_tasks as akt

        akt._maybe_webhook(
            {
                "finalized": False,
                "result_attached": True,
                "webhook_url": "https://hook.example/x",
                "status": "cancelled",
            },
            "job-1",
        )

        # `result_available` is what distinguishes this from the cancellation
        # POST the caller already got. A bare duplicate would carry no
        # information at all -- same job_id, same status.
        mock_send.assert_called_once_with(
            "https://hook.example/x",
            {"job_id": "job-1", "status": "cancelled", "result_available": True},
            allow_insecure=False,
        )

    @patch(_PATCH_SEND_WEBHOOK, return_value=True)
    def test_the_follow_up_names_the_job_the_backend_says_it_is_about(self, mock_send):
        """One extractor of a multi-extractor job: the caller knows the parent's id."""
        from ide_callback import agent_kv_tasks as akt

        akt._maybe_webhook(
            {
                "finalized": False,
                "result_attached": True,
                "webhook_url": "https://hook.example/x",
                "webhook_job_id": "parent-1",
                "status": "cancelled",
            },
            "child-1",
        )

        mock_send.assert_called_once_with(
            "https://hook.example/x",
            {"job_id": "parent-1", "status": "cancelled", "result_available": True},
            allow_insecure=False,
        )

    @patch(_PATCH_SEND_WEBHOOK, return_value=True)
    def test_an_unqueued_parent_webhook_is_sent_under_the_parents_id(self, mock_send):
        """The finalize completed a multi-extractor job whose webhook was not queued."""
        from ide_callback import agent_kv_tasks as akt

        akt._maybe_webhook(
            {
                "finalized": True,
                "webhook_enqueued": False,
                "webhook_url": "https://hook.example/x",
                "webhook_job_id": "parent-1",
                "status": "completed",
            },
            "child-1",
        )

        mock_send.assert_called_once_with(
            "https://hook.example/x",
            {"job_id": "parent-1", "status": "completed"},
            allow_insecure=False,
        )

    @patch(_PATCH_SEND_WEBHOOK, return_value=True)
    def test_an_ordinary_non_fresh_finalize_still_notifies_nobody(self, mock_send):
        """The guard the flag replaces must not widen: a duplicate finalize, or
        a cancel with nothing salvaged, is already accounted for by whoever won.
        """
        from ide_callback import agent_kv_tasks as akt

        akt._maybe_webhook(
            {
                "finalized": False,
                "result_attached": False,
                "webhook_url": "https://hook.example/x",
                "status": "completed",
            },
            "job-1",
        )
        # And a response from a backend that predates the flag entirely.
        akt._maybe_webhook(
            {
                "finalized": False,
                "webhook_url": "https://hook.example/x",
                "status": "completed",
            },
            "job-1",
        )

        assert not mock_send.called

    @patch(_PATCH_SEND_WEBHOOK, return_value=True)
    def test_no_webhook_url_means_no_follow_up(self, mock_send):
        from ide_callback import agent_kv_tasks as akt

        akt._maybe_webhook(
            {"finalized": False, "result_attached": True, "webhook_url": ""},
            "job-1",
        )

        assert not mock_send.called

    @patch(_PATCH_SEND_WEBHOOK, return_value=False)
    def test_an_undelivered_follow_up_is_logged_not_raised(self, mock_send, caplog):
        """Logged for the same reason as the fresh-finalize branch: the job is
        already terminal and its result already stored, so raising would only
        re-run work that is done. The result stays readable either way -- the
        notification saves the caller a poll, it does not make the answer
        available.
        """
        import logging

        from ide_callback import agent_kv_tasks as akt

        with caplog.at_level(logging.ERROR, logger="ide_callback.agent_kv_tasks"):
            akt._maybe_webhook(
                {
                    "finalized": False,
                    "result_attached": True,
                    "webhook_url": "https://hook.example/x",
                    "status": "cancelled",
                },
                "job-1",
            )

        assert "not delivered" in caplog.text
        assert "job-1" in caplog.text

    @patch(_PATCH_SEND_WEBHOOK, return_value=True)
    def test_result_available_is_the_only_notification_carrying_it(self, mock_send):
        """`result_available` is additive and appears on exactly ONE
        notification; every other POST keeps the frozen `{job_id, status}`
        shape (spec section 6.7/7.1).

        The fresh-finalize half of this assertion moved to
        `TestWebhookDeliveryResult`, where the terminal notification now
        lives. Keeping it here would have asserted nothing: this path no
        longer sends on a fresh finalize, so a `mock_send.assert_not_called()`
        would pass whether or not the payload were right.
        """
        from ide_callback import agent_kv_tasks as akt

        akt._maybe_webhook(
            {
                "finalized": False,
                "result_attached": True,
                "webhook_url": "https://hook.example/x",
                "status": "cancelled",
            },
            "job-1",
        )

        payload = mock_send.call_args[0][1]
        assert payload == {
            "job_id": "job-1",
            "status": "cancelled",
            "result_available": True,
        }


class TestReportUsageTask:
    """`agent_kv_report_usage`: ask the backend to report a finished job's usage.

    A failed call re-queues itself with a doubling delay, five calls at most;
    a task the maintenance sweep queued is not re-queued (the next sweep is
    its retry).
    """

    _CB = {"job_id": "job-1", "org_id": "org-1"}

    def _run(self, callback_kwargs, *, client):
        from ide_callback import agent_kv_tasks as akt

        with (
            patch(_PATCH_GET_CLIENT, return_value=client),
            patch.object(akt, "dispatch") as dispatch,
        ):
            out = akt.agent_kv_report_usage(callback_kwargs)
        return out, dispatch

    def test_report_task_calls_endpoint(self):
        api = MagicMock()
        api.agent_kv_report_usage.return_value = {"outcome": "sent", "already": False}
        out, dispatch = self._run(dict(self._CB), client=api)

        api.agent_kv_report_usage.assert_called_once_with("job-1", "org-1")
        dispatch.assert_not_called()
        assert out == {"job_id": "job-1", "outcome": "sent"}

    @pytest.mark.parametrize(
        "response",
        [
            {"outcome": "", "skipped": "not_billable"},
            {"outcome": "sent", "already": True},
        ],
    )
    def test_skipped_and_already_are_success(self, response):
        api = MagicMock()
        api.agent_kv_report_usage.return_value = response
        _out, dispatch = self._run(dict(self._CB), client=api)
        dispatch.assert_not_called()

    def test_report_task_requeues_with_backoff_on_error(self):
        api = MagicMock()
        api.agent_kv_report_usage.side_effect = RuntimeError("503")
        _out, dispatch = self._run(dict(self._CB), client=api)

        dispatch.assert_called_once()
        args, kwargs = dispatch.call_args
        assert args == ("agent_kv_report_usage",)
        assert kwargs["queue"] == "agent_kv_callback"
        assert kwargs["countdown"] == 60
        assert kwargs["kwargs"] == {
            "callback_kwargs": {"job_id": "job-1", "org_id": "org-1", "attempt": 2}
        }

    def test_the_backoff_doubles(self):
        api = MagicMock()
        api.agent_kv_report_usage.side_effect = RuntimeError("503")
        _out, dispatch = self._run({**self._CB, "attempt": 3}, client=api)
        assert dispatch.call_args.kwargs["countdown"] == 240
        cb = dispatch.call_args.kwargs["kwargs"]["callback_kwargs"]
        assert cb["attempt"] == 4
        assert "from_sweep" not in cb

    def test_report_task_stops_after_five_attempts(self, caplog):
        api = MagicMock()
        api.agent_kv_report_usage.side_effect = RuntimeError("503")
        with caplog.at_level(logging.ERROR):
            _out, dispatch = self._run({**self._CB, "attempt": 5}, client=api)

        dispatch.assert_not_called()
        assert any(
            r.levelno == logging.ERROR and "job-1" in r.getMessage()
            for r in caplog.records
        )

    def test_sweep_queued_report_task_is_not_requeued(self, caplog):
        api = MagicMock()
        api.agent_kv_report_usage.side_effect = RuntimeError("503")
        with caplog.at_level(logging.WARNING):
            _out, dispatch = self._run({**self._CB, "from_sweep": True}, client=api)

        dispatch.assert_not_called()
        assert any(
            r.levelno == logging.WARNING and "job-1" in r.getMessage()
            for r in caplog.records
        )

    def test_none_callback_kwargs_does_nothing(self):
        api = MagicMock()
        out, dispatch = self._run(None, client=api)
        api.agent_kv_report_usage.assert_not_called()
        dispatch.assert_not_called()
