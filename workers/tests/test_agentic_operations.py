"""Agentic operations: the agentic executor registers and routes all 8
operations to its queue, LegacyExecutor rejects them, and the structure tool
dispatches agentic extract to it (not legacy). Also guards that the old
AGENTIC_EXTRACTION enum stays removed.
"""

import itertools
import logging
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

# Imported here, not lazily: its first import configures worker logging and
# clears the root handlers, which would drop a caplog handler set up before it.
from file_processing import structure_tool_task

from unstract.sdk1.constants import LogLevel
from unstract.sdk1.execution.context import ExecutionContext, Operation
from unstract.sdk1.execution.executor import BaseExecutor
from unstract.sdk1.execution.registry import ExecutorRegistry
from unstract.sdk1.execution.result import ExecutionResult
from unstract.workflow_execution.executor_rpc import PgExecutionDispatcher

from .executor_dispatch_fakes import FakeExecutorTransport, queue_for

AGENTIC_OPERATIONS = [
    "agentic_extract",
    "agentic_summarize",
    "agentic_uniformize",
    "agentic_finalize",
    "agentic_generate_prompt",
    "agentic_generate_prompt_pipeline",
    "agentic_compare",
    "agentic_tune_field",
]


# ---------------------------------------------------------------------------
# Operation enum
# ---------------------------------------------------------------------------


class TestAgenticOperations:
    def test_agentic_extraction_removed(self):
        """Old AGENTIC_EXTRACTION enum no longer exists."""
        assert not hasattr(Operation, "AGENTIC_EXTRACTION")
        values = {o.value for o in Operation}
        assert "agentic_extraction" not in values


# ---------------------------------------------------------------------------
# 2. Mock AgenticPromptStudioExecutor — registration and all operations
# ---------------------------------------------------------------------------


class TestAgenticExecutorRegistration:
    def test_mock_agentic_executor_registers_and_routes_all_ops(self):
        """Simulate cloud executor discovery and execution of all 8 ops."""

        @ExecutorRegistry.register
        class MockAgenticExecutor(BaseExecutor):
            _OPERATION_MAP = {op: f"_handle_{op}" for op in AGENTIC_OPERATIONS}

            @property
            def name(self) -> str:
                return "agentic"

            def execute(self, context):
                handler_name = self._OPERATION_MAP.get(context.operation)
                if not handler_name:
                    return ExecutionResult.failure(
                        error=f"Unsupported: {context.operation}"
                    )
                return ExecutionResult(
                    success=True,
                    data={
                        "output": {"operation": context.operation},
                        "metadata": {},
                    },
                )

        try:
            assert "agentic" in ExecutorRegistry.list_executors()
            executor = ExecutorRegistry.get("agentic")
            assert executor.name == "agentic"

            # Test all 8 operations route successfully
            for op in AGENTIC_OPERATIONS:
                ctx = ExecutionContext(
                    executor_name="agentic",
                    operation=op,
                    run_id=f"run-{op}",
                    execution_source="tool",
                    executor_params={},
                )
                result = executor.execute(ctx)
                assert result.success, f"Operation {op} failed"
                assert result.data["output"]["operation"] == op

            # Rejects unsupported operations
            ctx = ExecutionContext(
                executor_name="agentic",
                operation="answer_prompt",
                run_id="run-unsupported",
                execution_source="tool",
                executor_params={},
            )
            result = executor.execute(ctx)
            assert not result.success
        finally:
            ExecutorRegistry.clear()


# ---------------------------------------------------------------------------
# 3. Queue routing
# ---------------------------------------------------------------------------


class TestAgenticQueueRouting:
    def test_agentic_routes_to_correct_queue(self):
        queue = queue_for("agentic")
        assert queue == "celery_executor_agentic"

    @pytest.mark.parametrize("op", AGENTIC_OPERATIONS)
    def test_dispatch_sends_to_agentic_queue(self, op):
        transport = FakeExecutorTransport(
            result=ExecutionResult(success=True, data={"output": {}}).to_dict()
        )
        dispatcher = PgExecutionDispatcher(transport)
        ctx = ExecutionContext(
            executor_name="agentic",
            operation=op,
            run_id="run-1",
            execution_source="tool",
            executor_params={},
        )
        dispatcher.dispatch(ctx)

        assert transport.queue == "celery_executor_agentic"


# ---------------------------------------------------------------------------
# 4. LegacyExecutor does NOT handle agentic operations
# ---------------------------------------------------------------------------


class TestLegacyExcludesAgentic:
    @pytest.mark.parametrize("op", AGENTIC_OPERATIONS)
    def test_agentic_op_not_in_legacy_operation_map(self, op):
        from executor.executors.legacy_executor import LegacyExecutor

        assert op not in LegacyExecutor._OPERATION_MAP

    def test_legacy_returns_failure_for_agentic_extract(self):
        from executor.executors.legacy_executor import LegacyExecutor

        ExecutorRegistry.clear()
        if "legacy" not in ExecutorRegistry.list_executors():
            ExecutorRegistry.register(LegacyExecutor)
        executor = ExecutorRegistry.get("legacy")

        ctx = ExecutionContext(
            executor_name="legacy",
            operation="agentic_extract",
            run_id="run-1",
            execution_source="tool",
            executor_params={},
        )
        result = executor.execute(ctx)
        assert not result.success
        assert "does not support" in result.error

    def test_legacy_returns_failure_for_agentic_summarize(self):
        from executor.executors.legacy_executor import LegacyExecutor

        ExecutorRegistry.clear()
        if "legacy" not in ExecutorRegistry.list_executors():
            ExecutorRegistry.register(LegacyExecutor)
        executor = ExecutorRegistry.get("legacy")

        ctx = ExecutionContext(
            executor_name="legacy",
            operation="agentic_summarize",
            run_id="run-1",
            execution_source="tool",
            executor_params={},
        )
        result = executor.execute(ctx)
        assert not result.success
        assert "does not support" in result.error


# ---------------------------------------------------------------------------
# 5. Structure tool routes to agentic executor
# ---------------------------------------------------------------------------


class TestStructureToolAgenticRouting:
    @patch("unstract.sdk1.x2txt.X2Text")
    def test_structure_tool_dispatches_agentic_extract(self, mock_x2text_cls, tmp_path):
        """Verify _run_agentic_extraction sends executor_name='agentic'."""
        from file_processing.structure_tool_task import _run_agentic_extraction

        mock_dispatcher = MagicMock()
        mock_dispatcher.dispatch.return_value = ExecutionResult(
            success=True, data={"output": {"field": "value"}}
        )

        # Mock X2Text extraction
        mock_x2text_instance = MagicMock()
        mock_x2text_instance.process.return_value = MagicMock(
            extracted_text="extracted text"
        )
        mock_x2text_cls.return_value = mock_x2text_instance

        _run_agentic_extraction(
            tool_metadata={"name": "test"},
            input_file_path=str(tmp_path / "test.pdf"),
            output_dir_path=str(tmp_path / "output"),
            tool_instance_metadata={},
            dispatcher=mock_dispatcher,
            shim=MagicMock(),
            file_execution_id="exec-001",
            execution_id="exec-parent-001",
            organization_id="org-001",
            source_file_name="test.pdf",
            fs=MagicMock(),
        )

        # Verify dispatch was called with correct routing
        mock_dispatcher.dispatch.assert_called_once()
        dispatched_ctx = mock_dispatcher.dispatch.call_args[0][0]
        assert dispatched_ctx.executor_name == "agentic"
        assert dispatched_ctx.operation == "agentic_extract"
        assert dispatched_ctx.organization_id == "org-001"


# ---------------------------------------------------------------------------
# 6. tasks.py log_component for agentic operations
# ---------------------------------------------------------------------------


class TestTasksLogComponent:
    @pytest.mark.parametrize("op", AGENTIC_OPERATIONS)
    def test_agentic_ops_use_default_log_component(self, op):
        """Agentic operations fall through to default log_component."""
        ctx_dict = {
            "executor_name": "agentic",
            "operation": op,
            "run_id": "run-001",
            "execution_source": "tool",
            "executor_params": {
                "tool_id": "tool-1",
                "file_name": "doc.pdf",
            },
            "request_id": "req-1",
            "log_events_id": "evt-1",
        }
        context = ExecutionContext.from_dict(ctx_dict)

        # Agentic ops should NOT match ide_index, structure_pipeline,
        # or table_extract/smart_table_extract branches
        assert context.operation not in (
            "ide_index",
            "structure_pipeline",
            "table_extract",
            "smart_table_extract",
        )


# ---------------------------------------------------------------------------
# Agentic extraction timing (UN-2771)
# ---------------------------------------------------------------------------


class TestAgenticExtractionMetrics:
    """The agentic executor's X2Text duration reaches the file-level metric.

    The legacy pipeline times only its own extraction. Agentic prompts extract
    the document inside their own executor, so without folding their reported
    duration in, an agentic-only deployment reports no extraction time at all
    and a mixed deployment under-reports it.
    """

    @staticmethod
    def _agentic(seconds):
        """One prompt's metrics as the executor reports them."""
        return {"invoices": {"text_extraction": {"time_taken(s)": seconds}}}

    def test_sums_across_prompts(self):
        """Each agentic prompt extracts the file itself, so durations add."""
        from file_processing.structure_tool_task import _agentic_extraction_seconds

        metrics = {
            "invoices": {"text_extraction": {"time_taken(s)": 1.5}},
            "receipts": {"text_extraction": {"time_taken(s)": 2.25}},
        }
        assert _agentic_extraction_seconds(metrics) == pytest.approx(3.75)

    @pytest.mark.parametrize(
        "metrics",
        [
            {},
            {"invoices": {}},
            {"invoices": {"text_extraction": {}}},
            {"invoices": {"text_extraction": {"time_taken(s)": None}}},
            {"invoices": {"text_extraction": "not-a-dict"}},
            {"invoices": "not-a-dict"},
            # bool is an int subclass; True must not count as 1 second
            {"invoices": {"text_extraction": {"time_taken(s)": True}}},
        ],
    )
    def test_missing_or_malformed_timing_yields_zero(self, metrics):
        """A plugin that reports no duration must not fabricate one."""
        from file_processing.structure_tool_task import _agentic_extraction_seconds

        assert _agentic_extraction_seconds(metrics) == 0.0

    def test_all_agentic_run_reports_the_file_metric(self):
        """The agentic-only path has no legacy pipeline, so it starts empty."""
        from file_processing.structure_tool_task import _merge_agentic_metrics

        structured_output = {"output": {}, "metadata": {"agentic_only": True}}
        _merge_agentic_metrics(structured_output, self._agentic(4.0))

        metrics = structured_output["metrics"]
        assert metrics["_file"]["text_extraction"]["time_taken(s)"] == pytest.approx(4.0)

    def test_mixed_run_adds_to_the_legacy_duration(self):
        """The under-reporting case: both extractors ran, both must count."""
        from file_processing.structure_tool_task import _merge_agentic_metrics

        structured_output = {
            "metrics": {"_file": {"text_extraction": {"time_taken(s)": 1.0}}}
        }
        _merge_agentic_metrics(structured_output, self._agentic(2.5))

        total = structured_output["metrics"]["_file"]["text_extraction"]["time_taken(s)"]
        assert total == pytest.approx(3.5)

    def test_per_prompt_metrics_land_beside_the_legacy_ones(self):
        """Same shape LegacyExecutor._run_table_extraction uses."""
        from file_processing.structure_tool_task import _merge_agentic_metrics

        structured_output = {"metrics": {"field_a": {"llm": {"time_taken(s)": 2.0}}}}
        _merge_agentic_metrics(structured_output, self._agentic(1.0))

        metrics = structured_output["metrics"]
        assert metrics["field_a"] == {"llm": {"time_taken(s)": 2.0}}
        assert metrics["invoices"]["table_extraction"] == {
            "text_extraction": {"time_taken(s)": 1.0}
        }

    def test_no_agentic_prompts_changes_nothing(self):
        """A purely legacy run must not grow an empty metrics dict."""
        from file_processing.structure_tool_task import _merge_agentic_metrics

        structured_output = {"output": {}}
        _merge_agentic_metrics(structured_output, {})

        assert "metrics" not in structured_output

    def test_executor_reporting_no_timing_leaves_the_bucket_absent(self):
        """Per-prompt metrics still surface; a zero duration is not written."""
        from file_processing.structure_tool_task import _merge_agentic_metrics

        structured_output = {}
        _merge_agentic_metrics(
            structured_output, {"invoices": {"table_rows": {"count": 12}}}
        )

        metrics = structured_output["metrics"]
        assert metrics["invoices"]["table_extraction"] == {"table_rows": {"count": 12}}
        assert "_file" not in metrics

    def test_prompt_named_file_gets_a_de_collided_key(self):
        """`_file` is reserved, so a prompt with that name moves aside.

        Neither outcome the two namespaces could otherwise produce is
        acceptable: merging into the reserved bucket conflates per-prompt with
        file-level figures, and dropping the entry loses every other metric the
        prompt reported. It is rehomed instead, and nothing is lost.
        """
        from file_processing.structure_tool_task import _merge_agentic_metrics

        structured_output = {}
        _merge_agentic_metrics(
            structured_output,
            {"_file": {"text_extraction": {"time_taken(s)": 3.0}, "rows": 12}},
        )

        metrics = structured_output["metrics"]
        # The reserved bucket carries file-level metrics only...
        assert metrics["_file"] == {"text_extraction": {"time_taken(s)": 3.0}}
        # ...and the prompt keeps everything it reported, under its own key.
        assert metrics["_file (prompt)"]["table_extraction"] == {
            "text_extraction": {"time_taken(s)": 3.0},
            "rows": 12,
        }

    def test_de_collided_key_cannot_alias_the_reserved_one(self):
        """The rehomed key is distinct from the reserved key by construction."""
        from executor.executors.constants import PromptServiceConstants as PSKeys

        assert " " not in PSKeys.FILE


# ---------------------------------------------------------------------------
# Look-ups on the agentic output
# ---------------------------------------------------------------------------


class TestAgenticLookups:
    LINKS = [{"link_id": "l1", "field_path": "vendor.name", "config": {}}]

    def _run(self, tmp_path, dispatch_results, tool_metadata=None):
        from file_processing.structure_tool_task import _run_agentic_extraction

        dispatcher = MagicMock()
        dispatcher.dispatch.side_effect = dispatch_results
        fs = MagicMock()
        self.shim = MagicMock(platform_api_key="key-1")
        with patch("unstract.sdk1.x2txt.X2Text") as x2text_cls:
            x2text_cls.return_value.process.return_value = MagicMock(
                extracted_text="text"
            )
            result = _run_agentic_extraction(
                tool_metadata=tool_metadata or {"lookup_links": self.LINKS},
                input_file_path=str(tmp_path / "test.pdf"),
                output_dir_path=str(tmp_path / "output"),
                tool_instance_metadata={},
                dispatcher=dispatcher,
                shim=self.shim,
                file_execution_id="fe-1",
                execution_id="ex-1",
                organization_id="org-1",
                source_file_name="test.pdf",
                fs=fs,
            )
        written = fs.json_dump.call_args_list[0].kwargs["data"]
        return dispatcher, result, written

    @staticmethod
    def _extracted():
        return ExecutionResult(
            success=True,
            data={"output": {"vendor": {"name": "Acme"}}, "metadata": {"m": 1}},
        )

    def test_enriched_output_is_written(self, tmp_path):
        enriched = ExecutionResult(
            success=True,
            data={
                "enriched": {"vendor": {"name": "ACME Corporation"}},
                "results": [
                    {
                        "field_path": "vendor.name",
                        "original": "Acme",
                        "enriched": "ACME Corporation",
                        "error": None,
                    }
                ],
            },
        )
        dispatcher, result, written = self._run(tmp_path, [self._extracted(), enriched])

        lookup_ctx = dispatcher.dispatch.call_args_list[1][0][0]
        assert lookup_ctx.executor_name == "lookup_test"
        assert lookup_ctx.operation == "agentic_lookup_enrich"
        assert lookup_ctx.executor_params["data"] == {"vendor": {"name": "Acme"}}
        assert lookup_ctx.executor_params["links"] == self.LINKS
        assert lookup_ctx.executor_params["platform_api_key"] == "key-1"
        # The look-ups' usage is billed to the organisation and counted with
        # the file's own tokens.
        assert lookup_ctx.organization_id == "org-1"
        assert lookup_ctx.run_id == "fe-1"
        assert lookup_ctx.execution_id == "ex-1"
        assert lookup_ctx.file_execution_id == "fe-1"

        assert written["output"] == {"vendor": {"name": "ACME Corporation"}}
        assert written["metadata"]["m"] == 1
        assert written["metadata"]["lookups"][0]["original"] == "Acme"
        assert written["metadata"]["lookups"][0]["status"] == "enriched"
        assert result["data"]["output"] == written["output"]
        warnings = [
            c
            for c in self.shim.stream_log.call_args_list
            if c.kwargs.get("level") == LogLevel.WARN
        ]
        assert warnings == []
        self.shim.stream_log.assert_any_call("Look-ups updated 1 of 1 linked fields.")

    def test_each_lookup_says_which_lookup_and_version_ran(self, tmp_path):
        enriched = ExecutionResult(
            success=True,
            data={
                "enriched": {"vendor": {"name": "ACME Corporation"}},
                "results": [
                    {
                        "field_path": "vendor.name",
                        "original": "Acme",
                        "enriched": "ACME Corporation",
                        "error": None,
                        "meta": self._link_meta(),
                    }
                ],
            },
        )
        _, _, written = self._run(tmp_path, [self._extracted(), enriched])
        # The keys Prompt Studio's lookup_outputs meta has; no_match stays
        # internal.
        assert written["metadata"]["lookups"][0]["meta"] == {
            "lookup_id": "lk-1",
            "version_id": "v-1",
            "lookup_name": "Vendors",
            "lookup_version": "1",
        }

    def test_a_lookup_that_did_not_run_names_its_lookup_from_the_link(self, tmp_path):
        from file_processing.structure_tool_task import _lookups_failed

        links = [
            {
                "field_path": "vendor.name",
                "config": {"lookup_id": "lk-1", "lookup_name": "Vendors"},
            }
        ]
        out = _lookups_failed(
            {"output": {}}, links, "why", shim=None, file_execution_id="fe-1"
        )
        assert out["metadata"]["lookups"][0]["meta"]["lookup_name"] == "Vendors"

    @staticmethod
    def _link_meta(**extra):
        """The ``meta`` the look-up executor puts on every result."""
        return {
            "lookup_id": "lk-1",
            "version_id": "v-1",
            "lookup_name": "Vendors",
            "lookup_version": "1",
            "no_match": 0,
            **extra,
        }

    @pytest.mark.parametrize(
        ("link_result", "status"),
        [
            (
                {
                    "field_path": "vendor.name",
                    "per_row": False,
                    "original": "Acme",
                    "enriched": None,
                    "error": "The look-up's model call failed.",
                    "meta": {},
                },
                "failed",
            ),
            (
                {
                    "field_path": "items[].sku",
                    "per_row": True,
                    "original": ["SKU-1", "SKU-2"],
                    "enriched": ["P-1", None],
                    "error": "1 of 2 rows failed: The look-up's model call failed.",
                    "meta": {
                        "row_errors": [None, "The look-up's model call failed."],
                        "rows": 2,
                    },
                },
                "partial",
            ),
        ],
    )
    def test_a_link_that_fails_in_a_successful_run_is_logged(
        self, tmp_path, caplog, link_result, status
    ):
        link_result = {**link_result, "meta": self._link_meta(**link_result["meta"])}
        enriched = ExecutionResult(
            success=True,
            data={"enriched": {"vendor": {"name": "Acme"}}, "results": [link_result]},
        )
        with caplog.at_level(logging.WARNING, logger="file_processing"):
            _, result, written = self._run(tmp_path, [self._extracted(), enriched])
        assert result["success"] is True
        assert written["metadata"]["lookups"][0]["status"] == status
        updated = 1 if status == "partial" else 0
        self.shim.stream_log.assert_any_call(
            f"Look-ups updated {updated} of 1 linked fields."
        )
        call = self.shim.stream_log.call_args
        assert call.kwargs["level"] == LogLevel.WARN
        assert link_result["field_path"] in call.args[0]
        assert any(
            "Look-ups failed for file execution fe-1" in r.getMessage()
            and link_result["error"] in r.getMessage()
            for r in caplog.records
        )

    @pytest.mark.parametrize(
        ("link_result", "status"),
        [
            # Some rows matched, the rest found no match: nothing failed.
            (
                {
                    "field_path": "items[].sku",
                    "per_row": True,
                    "original": ["SKU-1", "SKU-2"],
                    "enriched": ["P-1", None],
                    "error": None,
                    "meta": {"no_match": 1, "row_errors": [None, None], "rows": 2},
                },
                "partial",
            ),
            (
                {
                    "field_path": "vendor.name",
                    "per_row": False,
                    "original": "Acme",
                    "enriched": None,
                    "error": None,
                    "meta": {"no_match": 1},
                },
                "no_match",
            ),
            (
                {
                    "field_path": "items[].sku",
                    "per_row": True,
                    "original": ["", None],
                    "enriched": [None, None],
                    "error": None,
                    "meta": {"row_errors": [None, None], "rows": 2},
                },
                "skipped",
            ),
        ],
    )
    def test_a_link_without_an_error_is_not_reported_as_failed(
        self, tmp_path, link_result, status
    ):
        link_result = {**link_result, "meta": self._link_meta(**link_result["meta"])}
        enriched = ExecutionResult(
            success=True,
            data={"enriched": {"vendor": {"name": "Acme"}}, "results": [link_result]},
        )
        _, _, written = self._run(tmp_path, [self._extracted(), enriched])
        assert written["metadata"]["lookups"][0]["status"] == status
        updated = 1 if status == "partial" else 0
        self.shim.stream_log.assert_any_call(
            f"Look-ups updated {updated} of 1 linked fields."
        )
        warnings = [
            c
            for c in self.shim.stream_log.call_args_list
            if c.kwargs.get("level") == LogLevel.WARN
        ]
        assert warnings == []

    def test_the_warning_names_only_the_links_that_failed(self, tmp_path):
        failed = {
            "field_path": "vendor.name",
            "per_row": False,
            "original": "Acme",
            "enriched": None,
            "error": "The look-up's model call failed.",
            "meta": self._link_meta(),
        }
        no_match = {
            "field_path": "items[].sku",
            "per_row": True,
            "original": ["SKU-1", "SKU-2"],
            "enriched": ["P-1", None],
            "error": None,
            "meta": self._link_meta(no_match=1, row_errors=[None, None], rows=2),
        }
        links = [
            {"link_id": "l1", "field_path": "vendor.name", "config": {}},
            {"link_id": "l2", "field_path": "items[].sku", "config": {}},
        ]
        enriched = ExecutionResult(
            success=True,
            data={
                "enriched": {"vendor": {"name": "Acme"}},
                "results": [failed, no_match],
            },
        )
        self._run(
            tmp_path,
            [self._extracted(), enriched],
            tool_metadata={"lookup_links": links},
        )
        message = self.shim.stream_log.call_args.args[0]
        assert "vendor.name" in message
        assert "items[].sku" not in message

    def _run_with_elapsed(self, tmp_path, elapsed, dispatch_results):
        """Run with the extraction taking ``elapsed`` seconds of its budget."""
        clock = itertools.chain([1000.0], itertools.repeat(1000.0 + elapsed))
        fake_time = SimpleNamespace(monotonic=lambda: next(clock), time=lambda: 5000.0)
        with patch.object(structure_tool_task, "time", fake_time):
            return self._run(tmp_path, dispatch_results)

    @pytest.mark.parametrize(
        "elapsed",
        [
            structure_tool_task.EXECUTOR_TIMEOUT // 2,
            # The last moment the look-ups still run.
            structure_tool_task.EXECUTOR_TIMEOUT - structure_tool_task.LOOKUP_MIN_TIMEOUT,
        ],
    )
    def test_the_lookups_get_what_the_extraction_left_of_the_timeout(
        self, tmp_path, elapsed
    ):
        enriched = ExecutionResult(
            success=True, data={"enriched": {"vendor": {"name": "A"}}, "results": []}
        )
        dispatcher, _, _ = self._run_with_elapsed(
            tmp_path, elapsed, [self._extracted(), enriched]
        )
        timeout = structure_tool_task.EXECUTOR_TIMEOUT
        timeouts = [c.kwargs["timeout"] for c in dispatcher.dispatch.call_args_list]
        assert timeouts == [timeout, timeout - elapsed]
        # The executor stops starting look-ups before the wait ends.
        lookup_ctx = dispatcher.dispatch.call_args_list[1][0][0]
        assert lookup_ctx.executor_params["deadline"] == (
            5000.0 + timeout - elapsed - structure_tool_task.LOOKUP_REPLY_MARGIN
        )

    @pytest.mark.parametrize("past_budget", [1, 600])
    def test_no_lookups_are_dispatched_without_time_left(self, tmp_path, past_budget):
        from file_processing.structure_tool_task import (
            EXECUTOR_TIMEOUT,
            LOOKUP_MIN_TIMEOUT,
        )

        elapsed = EXECUTOR_TIMEOUT - LOOKUP_MIN_TIMEOUT + past_budget
        dispatcher, result, written = self._run_with_elapsed(
            tmp_path, elapsed, [self._extracted()]
        )
        assert dispatcher.dispatch.call_count == 1
        assert result["success"] is True
        assert written["output"] == {"vendor": {"name": "Acme"}}
        assert written["metadata"]["lookups"] == [
            {
                "field_path": "vendor.name",
                "status": "failed",
                "original": None,
                "enriched": None,
                "error": "Too little time was left for the look-ups.",
                "meta": {
                    "lookup_id": None,
                    "version_id": None,
                    "lookup_name": None,
                    "lookup_version": None,
                },
            }
        ]

    @pytest.mark.parametrize(
        ("lookup_outcome", "reason"),
        [
            # What PgExecutionDispatcher.dispatch returns on a timeout: it
            # never raises.
            (
                ExecutionResult.failure(
                    error="TimeoutError: executor reply not received within 3600s"
                ),
                "The look-up run timed out.",
            ),
            # What it returns when the enqueue or the executor itself failed.
            (
                ExecutionResult.failure(
                    error="OperationalError: connection to server failed"
                ),
                "The look-up run failed.",
            ),
            # The executor raised TimeoutError itself (the orchestrator wraps
            # it as "TimeoutError: ..."): a crash, not a timed-out wait.
            (
                ExecutionResult.failure(
                    error="TimeoutError: The read operation timed out"
                ),
                "The look-up run failed.",
            ),
            # A raise can only be a bug in the call itself.
            (
                TypeError("dispatch() got an unexpected keyword argument 'headers'"),
                "The look-up run could not be dispatched.",
            ),
        ],
    )
    def test_a_failed_lookup_keeps_the_extracted_output(
        self, tmp_path, lookup_outcome, reason
    ):
        _, result, written = self._run(tmp_path, [self._extracted(), lookup_outcome])
        assert result["success"] is True
        assert written["output"] == {"vendor": {"name": "Acme"}}
        assert written["metadata"]["m"] == 1
        assert written["metadata"]["lookups"] == [
            {
                "field_path": "vendor.name",
                "status": "failed",
                "original": None,
                "enriched": None,
                "error": reason,
                "meta": {
                    "lookup_id": None,
                    "version_id": None,
                    "lookup_name": None,
                    "lookup_version": None,
                },
            }
        ]
        assert self.shim.stream_log.call_args.kwargs["level"] == LogLevel.WARN
        assert reason in self.shim.stream_log.call_args.args[0]
        assert "Error" not in self.shim.stream_log.call_args.args[0]

    def test_a_non_json_output_is_not_sent_to_the_lookups(self, tmp_path):
        # Guards a contract break: the agentic executor returns a JSON object
        # today, so this output stands in for one that changed shape.
        extracted = ExecutionResult(
            success=True, data={"output": "plain text", "metadata": {}}
        )
        dispatcher, result, written = self._run(tmp_path, [extracted])
        assert dispatcher.dispatch.call_count == 1
        assert result["success"] is True
        assert written["output"] == "plain text"
        assert written["metadata"]["lookups"][0]["status"] == "failed"
        assert (
            written["metadata"]["lookups"][0]["error"]
            == "The extracted output is not a JSON object or list."
        )

    def test_a_list_output_is_sent_to_the_lookups(self, tmp_path):
        rows = [{"vendor": {"name": "Acme"}}]
        extracted = ExecutionResult(success=True, data={"output": rows, "metadata": {}})
        enriched = ExecutionResult(
            success=True, data={"enriched": [{"vendor": {"name": "ACME"}}], "results": []}
        )
        dispatcher, _, written = self._run(tmp_path, [extracted, enriched])
        assert dispatcher.dispatch.call_count == 2
        assert dispatcher.dispatch.call_args_list[1][0][0].executor_params["data"] == rows
        assert written["output"] == [{"vendor": {"name": "ACME"}}]

    def test_a_reply_without_enriched_output_is_a_failure(self, tmp_path):
        empty = ExecutionResult(success=True, data={"results": []})
        _, result, written = self._run(tmp_path, [self._extracted(), empty])
        assert result["success"] is True
        assert written["output"] == {"vendor": {"name": "Acme"}}
        assert written["metadata"]["lookups"][0]["status"] == "failed"
        assert written["metadata"]["lookups"][0]["field_path"] == "vendor.name"

    def test_no_links_dispatches_no_lookup(self, tmp_path):
        dispatcher, _, written = self._run(
            tmp_path, [self._extracted()], tool_metadata={"name": "t"}
        )
        assert dispatcher.dispatch.call_count == 1
        assert written["output"] == {"vendor": {"name": "Acme"}}


def _row_result(original, enriched, error=None, no_match=0):
    """A per-row result as the look-up executor returns it."""
    return {
        "field_path": "items[].sku",
        "per_row": True,
        "original": original,
        "enriched": enriched,
        "error": error,
        "meta": {"no_match": no_match, "rows": len(original)},
    }


def _scalar_result(original, enriched, error=None, no_match=0):
    return {
        "field_path": "vendor.name",
        "per_row": False,
        "original": original,
        "enriched": enriched,
        "error": error,
        "meta": {"no_match": no_match},
    }


@pytest.mark.parametrize(
    ("result", "status"),
    [
        # Scalar links.
        (_scalar_result("Acme", "ACME Corp"), "enriched"),
        (_scalar_result("Acme", None, no_match=1), "no_match"),
        (_scalar_result("Acme", None, error="boom"), "failed"),
        (_scalar_result(None, None), "skipped"),
        (_scalar_result("", None), "skipped"),
        # A scalar field whose value is a list is still one look-up, even when
        # the JSON answer it got back holds a null.
        (_scalar_result(["a", "b"], ["A", None]), "enriched"),
        # Per-row links.
        (_row_result(["a", "b"], ["A", "B"]), "enriched"),
        (_row_result(["a", "b"], ["A", None], no_match=1), "partial"),
        (_row_result(["a", None], ["A", None]), "enriched"),
        (_row_result(["a", ""], ["A", None]), "enriched"),
        (_row_result(["a", "  "], ["A", None]), "enriched"),
        (_row_result(["a", []], ["A", None]), "enriched"),
        (_row_result(["a", {}], ["A", None]), "enriched"),
        (_row_result([None, ""], [None, None]), "skipped"),
        (_row_result([], []), "skipped"),
        (_row_result(["a"], [None], error="1 of 1 rows failed: x"), "failed"),
        (_row_result(["a", "b"], [None, None], no_match=2), "no_match"),
        (_row_result([0, False], ["zero", "no"]), "enriched"),
        (
            _row_result(["a", "b"], ["A", None], error="1 of 2 rows failed: x"),
            "partial",
        ),
        # What enrich_document returns when a per-row link raises.
        (
            {
                "link_id": "l1",
                "field_path": "items[].sku",
                "per_row": True,
                "original": None,
                "enriched": None,
                "error": "boom",
                "meta": {},
            },
            "failed",
        ),
    ],
)
def test_lookup_status(result, status):
    from file_processing.structure_tool_task import _lookup_status

    assert _lookup_status(result) == status
