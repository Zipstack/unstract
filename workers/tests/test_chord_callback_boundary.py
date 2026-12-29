"""Wire-shape characterisation for the chord-callback boundary.

Locks the on-wire contract for the producer paths that feed
``process_batch_callback`` (general path) and ``process_batch_callback_api``
(API path). Producers build typed dataclasses and serialise via
``.to_dict()``.

Three layers of test:

1. **Dataclass wire shape** — ``to_dict`` / ``from_dict`` round-trip
   preserves every consumer-read field; JSON-safe.
2. **Producer binding** — drives the real producer functions
   (``_compile_batch_result``). Catches
   reverts at the producer site that a dataclass-only test would miss.
3. **Real-consumer tolerance** — drives the real
   ``aggregate_file_batch_results`` consumer against the typed wire
   shape. Catches mismatches the producer-only test would miss.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest import mock
from unittest.mock import MagicMock

import pytest
from shared.processing.files.time_utils import aggregate_file_batch_results
from unstract.core.worker_models import (
    ApiDeploymentResultStatus,
    BatchExecutionResult,
    FileExecutionResult,
    SkipReason,
)


class TestBatchExecutionResultWireShape:
    """General path (``process_file_batch`` returns this shape)."""

    def _make(self) -> BatchExecutionResult:
        return BatchExecutionResult(
            total_files=10,
            successful_files=7,
            failed_files=2,
            execution_time=12.5,
            skipped_already_completed=1,
            skipped_active_duplicate=0,
            organization_id="org-test",
        )

    def test_wire_contains_consumer_read_fields(self):
        wire = self._make().to_dict()
        for key in (
            "total_files",
            "successful_files",
            "failed_files",
            "execution_time",
            "file_results",
        ):
            assert key in wire, f"consumer-read field missing: {key}"

    def test_wire_carries_extended_optional_fields(self):
        wire = self._make().to_dict()
        assert wire["skipped_already_completed"] == 1
        assert wire["skipped_active_duplicate"] == 0
        assert wire["organization_id"] == "org-test"

    def test_round_trip_preserves_all_fields(self):
        original = self._make()
        round_tripped = BatchExecutionResult.from_dict(original.to_dict())
        assert round_tripped.total_files == original.total_files
        assert round_tripped.successful_files == original.successful_files
        assert round_tripped.failed_files == original.failed_files
        assert round_tripped.execution_time == pytest.approx(original.execution_time)
        assert (
            round_tripped.skipped_already_completed
            == original.skipped_already_completed
        )
        assert (
            round_tripped.skipped_active_duplicate
            == original.skipped_active_duplicate
        )
        assert round_tripped.organization_id == original.organization_id

    def test_round_trip_with_populated_file_results(self):
        """The existing round-trip test uses ``file_results=[]``, so the
        list-comprehension in ``BatchExecutionResult.from_dict`` that
        rebuilds nested ``FileExecutionResult`` objects is never
        exercised. A regression that stored raw dicts instead would
        otherwise keep every test green.
        """
        fr_ok = FileExecutionResult(
            file="a.pdf",
            file_execution_id="fx-a",
            status=ApiDeploymentResultStatus.SUCCESS,
            file_name="a.pdf",
            storage_result={"stored_at": "s3://k1"},
        )
        fr_failed = FileExecutionResult(
            file="b.pdf",
            file_execution_id="fx-b",
            status=ApiDeploymentResultStatus.FAILED,
            file_name="b.pdf",
            error="boom",
        )
        original = BatchExecutionResult(
            total_files=2,
            successful_files=1,
            failed_files=1,
            execution_time=1.0,
            file_results=[fr_ok, fr_failed],
            organization_id="org-1",
        )
        round_tripped = BatchExecutionResult.from_dict(original.to_dict())

        assert len(round_tripped.file_results) == 2
        # Reconstruction must yield typed objects, not bare dicts.
        for fr in round_tripped.file_results:
            assert isinstance(fr, FileExecutionResult)
        # And every cross-the-wire field survives.
        rt_ok = next(
            fr for fr in round_tripped.file_results if fr.file_execution_id == "fx-a"
        )
        rt_failed = next(
            fr for fr in round_tripped.file_results if fr.file_execution_id == "fx-b"
        )
        assert rt_ok.storage_result == {"stored_at": "s3://k1"}
        assert rt_ok.status == ApiDeploymentResultStatus.SUCCESS
        assert rt_failed.error == "boom"
        assert rt_failed.status == ApiDeploymentResultStatus.FAILED

    def test_wire_is_json_safe(self):
        wire = self._make().to_dict()
        assert json.loads(json.dumps(wire)) == wire

    def test_from_file_results_derives_counters(self):
        """``from_file_results`` derives counters from typed input so a
        new ``SkipReason`` member can't silently zero a counter through
        wire-vocab drift (the failure mode that the hand-rolled
        ``string == SkipReason.X.value`` in ``tasks.py`` would have
        and that the typed refactor in this PR eliminates).
        """
        results = [
            FileExecutionResult(
                file="a.pdf",
                file_execution_id="fx-a",
                status=ApiDeploymentResultStatus.SUCCESS,
            ),
            FileExecutionResult(
                file="b.pdf",
                file_execution_id="fx-b",
                status=ApiDeploymentResultStatus.SUCCESS,
                skipped=SkipReason.ALREADY_COMPLETED,
            ),
            FileExecutionResult(
                file="c.pdf",
                file_execution_id="fx-c",
                status=ApiDeploymentResultStatus.SUCCESS,
                skipped=SkipReason.ACTIVE_DUPLICATE,
            ),
            FileExecutionResult(
                file="d.pdf",
                file_execution_id="fx-d",
                status=ApiDeploymentResultStatus.FAILED,
                error="boom",
            ),
        ]
        batch = BatchExecutionResult.from_file_results(
            results, execution_time=2.0, organization_id="org-1"
        )
        assert batch.total_files == 4
        # SUCCESS-status results are counted as successful regardless of
        # ``skipped`` — the "skipped counts as success" rule.
        assert batch.successful_files == 3
        assert batch.failed_files == 1
        assert batch.skipped_already_completed == 1
        assert batch.skipped_active_duplicate == 1
        assert batch.organization_id == "org-1"


class TestFileExecutionResultWireShape:
    """Per-file result shape."""

    def _make_success(self) -> FileExecutionResult:
        return FileExecutionResult(
            file="invoice.pdf",
            file_execution_id="fx-1",
            status=ApiDeploymentResultStatus.SUCCESS,
            file_name="invoice.pdf",
            processing_time=4.2,
            result_data={"extracted": "value"},
            metadata={"source": "user_upload"},
        )

    def _make_failure(self) -> FileExecutionResult:
        return FileExecutionResult(
            file="broken.pdf",
            file_execution_id="fx-2",
            status=ApiDeploymentResultStatus.FAILED,
            file_name="broken.pdf",
            processing_time=0.1,
            error="extractor crashed",
        )

    def _make_skipped(self) -> FileExecutionResult:
        return FileExecutionResult(
            file="dup.pdf",
            file_execution_id="fx-3",
            status=ApiDeploymentResultStatus.SUCCESS,
            file_name="dup.pdf",
            skipped=SkipReason.ALREADY_COMPLETED,
            result_data={"cached": True},
        )

    def test_wire_carries_file_name_alias(self):
        wire = self._make_success().to_dict()
        assert wire["file_name"] == "invoice.pdf"
        assert wire["file"] == "invoice.pdf"

    def test_wire_carries_result_data_alias(self):
        wire = self._make_success().to_dict()
        assert wire["result_data"] == {"extracted": "value"}

    def test_wire_carries_skipped_marker(self):
        wire = self._make_skipped().to_dict()
        assert wire["skipped"] == SkipReason.ALREADY_COMPLETED.value

    def test_success_status_uses_canonical_vocab(self):
        wire = self._make_success().to_dict()
        assert wire["status"] == "Success"

    def test_failure_status_uses_canonical_vocab(self):
        wire = self._make_failure().to_dict()
        assert wire["status"] == "Failed"
        assert wire["error"] == "extractor crashed"

    def test_post_init_derives_status_from_error(self):
        result = FileExecutionResult(
            file="x",
            file_execution_id="fx",
            status=ApiDeploymentResultStatus.SUCCESS,
            error="boom",
        )
        assert result.status == ApiDeploymentResultStatus.FAILED

    def test_round_trip_preserves_all_aliases(self):
        original = self._make_skipped()
        round_tripped = FileExecutionResult.from_dict(original.to_dict())
        assert round_tripped.file == original.file
        assert round_tripped.file_name == original.file_name
        assert round_tripped.file_execution_id == original.file_execution_id
        assert round_tripped.result_data == original.result_data
        assert round_tripped.skipped == original.skipped
        assert round_tripped.status == original.status

    def test_from_dict_unknown_skipped_is_lenient(self, caplog):
        """``_parse_skipped`` is the one documented crash-prevention
        path for rolling deploys (newer producer emits a future
        ``SkipReason``, older consumer receives it). Without this test
        a regression to bare ``SkipReason(raw)`` would re-introduce the
        crash and every other test would stay green.
        """
        import logging

        with caplog.at_level(logging.WARNING, logger="unstract.core.worker_models"):
            result = FileExecutionResult.from_dict(
                {
                    "file": "x.pdf",
                    "file_execution_id": "fx-future",
                    "skipped": "teleported_to_2030",
                }
            )

        assert result.skipped is None, (
            "unknown skipped value must downgrade to None, not crash"
        )
        # Log must include the unknown raw value and the file
        # identifier — a context-free warning would be useless for
        # debugging a real rolling-deploy incident.
        assert any(
            "Unknown SkipReason" in r.message
            and "teleported_to_2030" in r.message
            and "fx-future" in r.message
            for r in caplog.records
        )

    def test_active_duplicate_skip_reason_round_trips(self):
        # ``ACTIVE_DUPLICATE`` mirrors the batch-level
        # ``skipped_active_duplicate`` counter; no producer emits it
        # per-file today but the enum value must exist and round-trip
        # cleanly so a future producer can pick it without re-typing
        # the bare string.
        original = FileExecutionResult(
            file="dup.pdf",
            file_execution_id="fx",
            status=ApiDeploymentResultStatus.SUCCESS,
            skipped=SkipReason.ACTIVE_DUPLICATE,
        )
        wire = original.to_dict()
        assert wire["skipped"] == SkipReason.ACTIVE_DUPLICATE.value
        assert wire["skipped"] == "active_duplicate"
        round_tripped = FileExecutionResult.from_dict(wire)
        assert round_tripped.skipped == SkipReason.ACTIVE_DUPLICATE

    def test_wire_is_json_safe(self):
        for builder in (self._make_success, self._make_failure, self._make_skipped):
            wire = builder().to_dict()
            assert json.loads(json.dumps(wire)) == wire

    def test_none_valued_optional_fields_stripped_from_wire(self):
        """``None`` defaults are stripped both standalone AND when
        nested inside ``BatchExecutionResult.file_results``.

        ``serialize_dataclass_to_dict`` only filters ``None`` at the
        outermost level; ``BatchExecutionResult.to_dict`` adds a
        secondary filter so the per-file shape stays symmetric. Without
        that fixup a consumer doing ``"x" in result`` membership checks
        would behave differently for a standalone wire vs one read out
        of ``batch["file_results"][i]``.
        """
        minimal = FileExecutionResult(
            file="a.pdf",
            file_execution_id="fx",
            status=ApiDeploymentResultStatus.SUCCESS,
        )

        # ---- Standalone wire ----
        wire = minimal.to_dict()
        # Required fields and zero-valued numerics survive.
        assert wire["file"] == "a.pdf"
        assert wire["status"] == "Success"
        assert wire["processing_time"] == pytest.approx(0.0)
        assert wire["file_size"] == 0
        # None defaults are dropped — not in the wire dict at all.
        absent_keys = (
            "error", "result", "metadata", "file_name",
            "result_data", "skipped", "storage_result",
        )
        for absent in absent_keys:
            assert absent not in wire, f"expected {absent!r} to be stripped when None"

        # ---- Same shape when nested inside a batch ----
        batch_wire = BatchExecutionResult(
            total_files=1,
            successful_files=1,
            failed_files=0,
            execution_time=0.0,
            file_results=[minimal],
        ).to_dict()
        nested_wire = batch_wire["file_results"][0]
        for absent in absent_keys:
            assert absent not in nested_wire, (
                f"{absent!r} leaked into nested file_results wire"
            )
        assert sorted(wire.keys()) == sorted(nested_wire.keys())


class TestProducerBinding:
    """Drives the real producer functions in ``file_processing.tasks``.

    A revert at any of these sites back to a hand-rolled dict (or to
    the legacy lowercase status strings) keeps the *dataclass* tests
    green — these tests catch that by asserting the actual wire shape
    the chord callback receives from the producer.
    """

    def test_compile_batch_result_returns_typed_wire(self):
        from file_processing.tasks import _compile_batch_result

        # Minimum fake context — _compile_batch_result reads only
        # ``metadata["result"]`` (with attribute access), the two
        # skipped lists, and ``organization_context.organization_id``.
        result = SimpleNamespace(
            successful_files=4, failed_files=1, execution_time=2.5
        )
        context = SimpleNamespace(
            metadata={
                "result": result,
                "workflow_logger": None,  # avoids the publish call
                "skipped_already_completed": ["a.pdf"],
                "skipped_active_duplicate": [],
            },
            organization_context=SimpleNamespace(organization_id="org-prod"),
        )

        wire = _compile_batch_result(context)

        # Producer must emit the typed shape, not a hand-rolled dict.
        assert wire["total_files"] == 6  # 4 + 1 + 1 skipped
        assert wire["successful_files"] == 4
        assert wire["failed_files"] == 1
        assert wire["execution_time"] == pytest.approx(2.5)
        assert wire["skipped_already_completed"] == 1
        assert wire["skipped_active_duplicate"] == 0
        assert wire["organization_id"] == "org-prod"
        # Dataclass shape gains these defaults — strictly additive.
        assert wire["file_results"] == []
        assert wire["errors"] == []


class TestRealConsumerTolerance:
    """Drives the real ``aggregate_file_batch_results`` against the
    new wire shape — proves the producer-consumer contract end-to-end.
    """

    def test_aggregator_consumes_general_path_shape(self):
        wire = BatchExecutionResult(
            total_files=5,
            successful_files=4,
            failed_files=1,
            execution_time=2.0,
            skipped_already_completed=0,
            skipped_active_duplicate=0,
            organization_id="org-1",
        ).to_dict()

        aggregated = aggregate_file_batch_results([wire])

        assert aggregated["total_files"] == 5
        assert aggregated["successful_files"] == 4
        assert aggregated["failed_files"] == 1
        assert aggregated["batches_processed"] == 1

    def test_aggregator_consumes_multi_batch(self):
        batches = [
            BatchExecutionResult(
                total_files=3,
                successful_files=3,
                failed_files=0,
                execution_time=1.0,
            ).to_dict(),
            BatchExecutionResult(
                total_files=2,
                successful_files=1,
                failed_files=1,
                execution_time=0.5,
            ).to_dict(),
        ]
        aggregated = aggregate_file_batch_results(batches)
        assert aggregated["total_files"] == 5
        assert aggregated["successful_files"] == 4
        assert aggregated["failed_files"] == 1
        assert aggregated["batches_processed"] == 2


class TestProcessFileBatchBarrierRouting:
    """``_process_file_batch_core`` routes by ``barrier_context``.

    With one present (every real fan-out injects it) the stages are wrapped in
    ``run_batch_with_barrier`` for the in-body claim + decrement. With it absent
    — now only reachable via a malformed payload, since the Celery ``.link``
    path that legitimately produced ``None`` is gone — the stages still run, but
    nothing decrements a barrier, so the call is expected to log loudly.
    """

    def test_missing_barrier_context_runs_stages_and_logs(self, monkeypatch):
        from file_processing import tasks as tasks_mod

        stages_kwargs = {}

        def fake_stages(*a, **k):
            stages_kwargs.update(k)
            return {"r": "celery"}

        monkeypatch.setattr(tasks_mod, "_run_batch_stages", fake_stages)
        barrier_calls = []
        monkeypatch.setattr(
            tasks_mod,
            "run_batch_with_barrier",
            lambda *a, **k: barrier_calls.append(1),
        )
        with mock.patch.object(tasks_mod.logger, "error") as log_error:
            out = tasks_mod._process_file_batch_core(MagicMock(), {"fb": 1}, None)
        assert out == {"r": "celery"}
        assert barrier_calls == []  # no barrier to wrap
        # The batch still runs, but the operator must be told the callback will
        # never fire — a silent run here would strand the execution to the reaper.
        log_error.assert_called_once()

    def test_barrier_context_routes_through_barrier(self, monkeypatch):
        from file_processing import tasks as tasks_mod

        stages_kwargs = {}

        def fake_stages(*a, **k):
            stages_kwargs.update(k)
            return {"r": "work"}

        monkeypatch.setattr(tasks_mod, "_run_batch_stages", fake_stages)
        captured = {}

        def fake_run_batch_with_barrier(ctx, work_fn):
            captured["ctx"] = ctx
            return {"via": "barrier", "work": work_fn()}

        monkeypatch.setattr(
            tasks_mod, "run_batch_with_barrier", fake_run_batch_with_barrier
        )
        ctx = {"execution_id": "e", "batch_index": 0, "callback_descriptor": {}}
        out = tasks_mod._process_file_batch_core(MagicMock(), {"fb": 1}, ctx)
        assert captured["ctx"] is ctx
        assert out["via"] == "barrier"
        assert out["work"] == {"r": "work"}  # work_fn runs the real stages


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
