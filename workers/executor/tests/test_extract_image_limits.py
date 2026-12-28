"""Model-aware image limits at extraction time (UN-4427).

The extract handler resolves the limits of the LLM(s) that will consume an
image-mode document BEFORE LLMWhisperer converts (and bills) it, passes the
policy into the x2text adapter, fails closed when limits cannot be
resolved, and keeps the machine-readable code on extraction errors.
"""

import logging
import sys
import traceback
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from executor.executors import image_limits as exec_limits  # noqa: E402
from executor.executors.constants import IndexingConstants as IKeys  # noqa: E402
from executor.executors.exceptions import ExtractionError  # noqa: E402
from executor.executors.legacy_executor import LegacyExecutor  # noqa: E402

from unstract.sdk1.adapters.exceptions import (  # noqa: E402
    ExtractorError,
    ImageLimitExceededError,
)
from unstract.sdk1.adapters.x2text.constants import X2TextConstants  # noqa: E402
from unstract.sdk1.adapters.x2text.llm_whisperer_v2.src import (  # noqa: E402
    LLMWhispererV2,
)
from unstract.sdk1.exceptions import SdkError  # noqa: E402
from unstract.sdk1.execution.context import ExecutionContext  # noqa: E402
from unstract.sdk1.utils.image_limits import ImageModePolicy, codes  # noqa: E402
from unstract.sdk1.utils.image_limits import policy as policy_mod  # noqa: E402

BEDROCK_CFG = {
    "adapter_id": "bedrock|8d18571f-5e96-4505-bd28-ad0379c64064",
    "adapter_metadata": {
        "model": "us.anthropic.claude-sonnet-4-5-20250929-v1:0",
        "aws_region_name": "us-east-1",
    },
}
OPENAI_CFG = {
    "adapter_id": "openai|502ecf49-e47c-445c-9907-6d4b90c5cd17",
    "adapter_metadata": {
        "model": "gpt-5.6",
        "api_key": "k",
        "api_base": "https://api.openai.com/v1",
    },
}


def _http_error(status: int) -> requests.HTTPError:
    response = requests.Response()
    response.status_code = status
    return requests.HTTPError(f"{status} error", response=response)


def _wrapped(cause: BaseException, message: str) -> SdkError:
    """An ``SdkError`` raised from ``cause``, as ``get_adapter_config`` does."""
    try:
        raise cause
    except BaseException as e:
        try:
            raise SdkError(message) from e
        except SdkError as wrapped:
            return wrapped


def _resolver(configs: dict[str, dict | None]):
    def _get(_shim, adapter_instance_id):
        value = configs[adapter_instance_id]
        if isinstance(value, Exception):
            raise value
        return value

    return _get


@pytest.fixture(autouse=True)
def _no_env_ceilings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VLM_IMAGE_ANSWER_PAGE_CAP", raising=False)
    monkeypatch.delenv("VLM_IMAGE_ANSWER_MAX_TOTAL_MB", raising=False)
    monkeypatch.delenv(policy_mod.ENFORCE_ENV, raising=False)


class TestBuildExtractionImagePolicy:
    @pytest.mark.parametrize("ids", [["llm-a", "llm-b"], ["llm-b", "llm-a"]])
    def test_resolves_each_llm_and_takes_the_strictest(self, ids: list[str]) -> None:
        # Both orders: the strict Bedrock model must win whether it comes
        # first or last ("last LLM wins" would pass a single order).
        with patch.object(
            exec_limits.PlatformHelper,
            "get_adapter_config",
            side_effect=_resolver({"llm-a": OPENAI_CFG, "llm-b": BEDROCK_CFG}),
        ):
            policy = exec_limits.build_extraction_image_policy(MagicMock(), ids)
        assert policy.model_aware is True
        assert policy.page_budget.max_pages == 20
        assert policy.page_budget.limits.provider_key == "bedrock"
        assert policy.max_request_bytes == 20_000_000
        assert policy.max_image_bytes == 3_750_000  # Bedrock counts raw bytes
        assert policy.max_image_bytes_source.provider_key == "bedrock"

    def test_enforce_false_falls_back_to_the_fixed_cap(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(policy_mod.ENFORCE_ENV, "false")
        with patch.object(exec_limits.PlatformHelper, "get_adapter_config") as get:
            policy = exec_limits.build_extraction_image_policy(
                MagicMock(), ["llm-a", "llm-b"]
            )
        get.assert_not_called()
        assert policy.model_aware is False
        assert policy.page_budget.max_pages == 90
        assert policy.raw_byte_budget(page_count=10) == 14 * 1024 * 1024

    def test_generous_model_gets_its_own_limit(self) -> None:
        with patch.object(
            exec_limits.PlatformHelper,
            "get_adapter_config",
            side_effect=_resolver({"llm-a": OPENAI_CFG}),
        ):
            policy = exec_limits.build_extraction_image_policy(MagicMock(), ["llm-a"])
        assert policy.page_budget.max_pages == 999
        assert policy.bytes_ceiling is None

    def test_duplicate_ids_are_resolved_once(self) -> None:
        with patch.object(
            exec_limits.PlatformHelper,
            "get_adapter_config",
            side_effect=_resolver({"llm-a": BEDROCK_CFG}),
        ) as get:
            exec_limits.build_extraction_image_policy(MagicMock(), ["llm-a", "llm-a", ""])
        assert get.call_count == 1

    def test_no_ids_means_the_fixed_cap_with_a_warning(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        # No LLM to size the budget (a pre-upgrade payload): never 999 pages
        # and no byte budget, which would be converted, billed, then rejected.
        with patch.object(exec_limits.PlatformHelper, "get_adapter_config") as get:
            policy = exec_limits.build_extraction_image_policy(MagicMock(), [])
        get.assert_not_called()
        assert policy.model_aware is False
        assert policy.switched_off is False
        assert policy.page_budget.max_pages == 90
        assert policy.raw_byte_budget(page_count=10) == 14 * 1024 * 1024
        assert any("LLM" in rec.message for rec in caplog.records)

    def test_no_ids_fixed_cap_follows_a_lower_ceiling(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("VLM_IMAGE_ANSWER_PAGE_CAP", "7")
        policy = exec_limits.build_extraction_image_policy(MagicMock(), [])
        assert policy.page_budget.max_pages == 7

    @pytest.mark.parametrize(
        ("failure", "status", "advice"),
        [
            (None, 400, "retrying will not help"),
            # What PlatformHelper.get_adapter_config raises: a refused
            # connection is wrapped in SdkError, 502-504 escape the retries
            # as HTTPError, other HTTP errors are wrapped in SdkError.
            (
                _wrapped(requests.ConnectionError("refused"), "Unable to connect"),
                503,
                "retry in a moment",
            ),
            (requests.Timeout("read timed out"), 503, "retry in a moment"),
            (_http_error(503), 503, "retry in a moment"),
            (_wrapped(_http_error(500), "Error retrieving adapter."), 503, "retry"),
            (
                _wrapped(_http_error(404), "Error retrieving adapter. Not found"),
                400,
                "retrying will not help",
            ),
            (
                _wrapped(_http_error(403), "Error retrieving adapter. Forbidden"),
                400,
                "retrying will not help",
            ),
            (RuntimeError("unexpected"), 400, "retrying will not help"),
            (
                {"adapter_id": "nope|1", "adapter_metadata": {}},
                400,
                "retrying will not help",
            ),
        ],
    )
    def test_resolution_failure_fails_closed_before_conversion(
        self, failure, status: int, advice: str
    ) -> None:
        with patch.object(
            exec_limits.PlatformHelper,
            "get_adapter_config",
            side_effect=_resolver({"llm-a": failure}),
        ):
            with pytest.raises(ExtractionError) as excinfo:
                exec_limits.build_extraction_image_policy(MagicMock(), ["llm-a"])
        err = excinfo.value
        assert err.message.startswith(f"{codes.IMAGE_LIMITS_UNRESOLVED}: ")
        assert "No pages were converted or charged" in err.message
        # Only the message reaches the user, so it must say whether a retry
        # can help: a lookup outage can, a broken adapter config cannot.
        assert advice in err.message
        assert err.code == status


CANARY = "leak-canary"
# Missing ``api_base``, so the SDK raises a validation error for this config.
AZURE_CFG_INVALID = {
    "adapter_id": "azureopenai|592d84b9-fe03-4102-a17e-6b391f32850b",
    "adapter_metadata": {"api_key": CANARY},
}


class TestUnresolvedErrorsNeverQuoteMetadata:
    def test_validation_error_reports_only_the_type(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        with patch.object(
            exec_limits.PlatformHelper,
            "get_adapter_config",
            side_effect=_resolver({"llm-a": AZURE_CFG_INVALID}),
        ):
            with pytest.raises(ExtractionError) as excinfo:
                exec_limits.build_extraction_image_policy(MagicMock(), ["llm-a"])
        err = excinfo.value
        assert CANARY not in err.message
        # The SDK leaves settings out of this text, so the canary alone can't
        # catch the text itself being quoted.
        assert "api_base" not in err.message
        assert "SdkError" in err.message
        assert "retrying will not help" in err.message
        assert err.code == 400
        # The executor logs this exception with its traceback: no cause
        # chain may carry the validation text either.
        assert err.__cause__ is None and err.__suppress_context__
        rendered = "".join(traceback.format_exception(type(err), err, err.__traceback__))
        assert CANARY not in rendered
        assert "api_base" not in rendered
        assert CANARY not in caplog.text
        assert "api_base" not in caplog.text

    def test_internal_error_is_not_blamed_on_the_adapter(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with (
            patch.object(
                exec_limits.PlatformHelper,
                "get_adapter_config",
                side_effect=_resolver({"llm-a": OPENAI_CFG}),
            ),
            patch.object(
                exec_limits.LLM,
                "image_input_limits_for",
                side_effect=KeyError("max_images_per_request"),
            ),
        ):
            with pytest.raises(ExtractionError) as excinfo:
                exec_limits.build_extraction_image_policy(MagicMock(), ["llm-a"])
        err = excinfo.value
        assert err.message.startswith(f"{codes.IMAGE_LIMITS_UNRESOLVED}: ")
        assert "Internal error resolving the image limits" in err.message
        assert "No pages were converted or charged" in err.message
        assert "fix the profile" not in err.message
        assert "retrying will not help" not in err.message
        assert err.code == 500
        assert any(
            rec.levelno == logging.ERROR and rec.exc_info for rec in caplog.records
        )


def _extract_context(params: dict) -> ExecutionContext:
    return ExecutionContext(
        executor_name="legacy",
        operation="extract",
        run_id="run-1",
        execution_source="ide",
        executor_params=params,
    )


def _x2text(*, image_mode: bool, process_side_effect=None):
    instance = MagicMock(spec=LLMWhispererV2)
    instance.config = {"output_mode": "image" if image_mode else "layout_preserving"}
    instance.get_name.return_value = "LLMWhisperer"
    x2text = MagicMock(name="X2Text")
    x2text.x2text_instance = instance
    result = MagicMock()
    result.extracted_text = "summary"
    result.extraction_metadata = None
    x2text.process.return_value = result
    if process_side_effect is not None:
        x2text.process.side_effect = process_side_effect
    return x2text


def _run_extract(x2text, params: dict, policy=None):
    executor = LegacyExecutor()
    base = {
        IKeys.X2TEXT_INSTANCE_ID: "x2t-1",
        IKeys.FILE_PATH: "/data/doc.pdf",
        IKeys.OUTPUT_FILE_PATH: "/data/extract/doc.txt",
        "platform_api_key": "k",
    }
    base.update(params)
    build = MagicMock(return_value=policy)
    with (
        patch("executor.executors.legacy_executor.X2Text", return_value=x2text),
        patch("executor.executors.legacy_executor.FileUtils.get_fs_instance"),
        patch.object(LegacyExecutor, "_build_shim", return_value=MagicMock()),
        patch("executor.executors.legacy_executor.build_extraction_image_policy", build),
    ):
        result = executor._handle_extract(_extract_context(base))
    return result, build


class TestHandleExtractWiring:
    def test_image_mode_passes_the_policy_to_the_adapter(self) -> None:
        policy = ImageModePolicy.ceiling_only(page_ceiling=7)
        x2text = _x2text(image_mode=True)
        result, build = _run_extract(
            x2text, {IKeys.LLM_INSTANCE_IDS: ["llm-1"]}, policy=policy
        )
        assert result.success
        build.assert_called_once()
        assert build.call_args.args[1] == ["llm-1"]
        passed = x2text.process.call_args.kwargs[X2TextConstants.IMAGE_LIMITS]
        # The built policy, with the run-log advisory sink attached.
        assert passed == policy
        assert passed.advisory_sink is not None

    def test_advisories_are_streamed_to_the_run_log_at_warn(self) -> None:
        from unstract.sdk1.constants import LogLevel
        from unstract.sdk1.utils.image_limits import resolve_image_limits

        ollama = resolve_image_limits("ollama", "ollama_chat/llava")
        policy = ImageModePolicy.from_limits([ollama])
        shim = MagicMock()
        x2text = _x2text(image_mode=True)
        executor = LegacyExecutor()
        with (
            patch("executor.executors.legacy_executor.X2Text", return_value=x2text),
            patch("executor.executors.legacy_executor.FileUtils.get_fs_instance"),
            patch.object(LegacyExecutor, "_build_shim", return_value=shim),
            patch(
                "executor.executors.legacy_executor.build_extraction_image_policy",
                return_value=policy,
            ),
        ):
            executor._handle_extract(
                _extract_context(
                    {
                        IKeys.X2TEXT_INSTANCE_ID: "x2t-1",
                        IKeys.FILE_PATH: "/data/doc.pdf",
                        IKeys.OUTPUT_FILE_PATH: "/data/extract/doc.txt",
                        IKeys.LLM_INSTANCE_IDS: ["llm-1"],
                    }
                )
            )
        passed = x2text.process.call_args.kwargs[X2TextConstants.IMAGE_LIMITS]
        passed.emit_advisories(page_count=40)
        warned = [
            c.args[0]
            for c in shim.stream_log.call_args_list
            if c.kwargs.get("level") == LogLevel.WARN
        ]
        assert any("Ollama" in line for line in warned)

    def test_text_mode_never_resolves_limits(self) -> None:
        x2text = _x2text(image_mode=False)
        result, build = _run_extract(x2text, {IKeys.LLM_INSTANCE_IDS: ["llm-1"]})
        assert result.success
        build.assert_not_called()
        assert X2TextConstants.IMAGE_LIMITS not in x2text.process.call_args.kwargs

    def test_missing_ids_still_build_a_policy(self) -> None:
        policy = ImageModePolicy.ceiling_only()
        x2text = _x2text(image_mode=True)
        _, build = _run_extract(x2text, {}, policy=policy)
        assert build.call_args.args[1] == []

    def test_unresolved_limits_stop_before_conversion(self) -> None:
        x2text = _x2text(image_mode=True)
        executor = LegacyExecutor()
        with (
            patch("executor.executors.legacy_executor.X2Text", return_value=x2text),
            patch("executor.executors.legacy_executor.FileUtils.get_fs_instance"),
            patch.object(LegacyExecutor, "_build_shim", return_value=MagicMock()),
            patch(
                "executor.executors.legacy_executor.build_extraction_image_policy",
                side_effect=ExtractionError(
                    message="IMAGE_LIMITS_UNRESOLVED: x", code=503
                ),
            ),
        ):
            with pytest.raises(ExtractionError):
                executor._handle_extract(
                    _extract_context(
                        {
                            IKeys.X2TEXT_INSTANCE_ID: "x2t-1",
                            IKeys.FILE_PATH: "/data/doc.pdf",
                            IKeys.LLM_INSTANCE_IDS: ["llm-1"],
                        }
                    )
                )
        x2text.process.assert_not_called()

    def test_highlight_in_image_mode_reports_the_highlight_error(self) -> None:
        # The adapter rejects highlight in image mode; a limits lookup run
        # first would make a needless platform call and, if it failed, hide
        # that error behind IMAGE_LIMITS_UNRESOLVED.
        x2text = _x2text(
            image_mode=True,
            process_side_effect=ExtractorError(
                "Highlighting is not supported in image output mode",
                status_code=400,
            ),
        )
        build = MagicMock(
            side_effect=ExtractionError(message="IMAGE_LIMITS_UNRESOLVED: x", code=503)
        )
        with (
            patch("executor.executors.legacy_executor.X2Text", return_value=x2text),
            patch("executor.executors.legacy_executor.FileUtils.get_fs_instance"),
            patch.object(LegacyExecutor, "_build_shim", return_value=MagicMock()),
            patch(
                "executor.executors.legacy_executor.build_extraction_image_policy", build
            ),
            pytest.raises(ExtractionError) as excinfo,
        ):
            LegacyExecutor()._handle_extract(
                _extract_context(
                    {
                        IKeys.X2TEXT_INSTANCE_ID: "x2t-1",
                        IKeys.FILE_PATH: "/data/doc.pdf",
                        IKeys.OUTPUT_FILE_PATH: "/data/extract/doc.txt",
                        IKeys.ENABLE_HIGHLIGHT: True,
                        IKeys.LLM_INSTANCE_IDS: ["llm-1"],
                        "platform_api_key": "k",
                    }
                )
            )
        build.assert_not_called()
        assert "Highlighting is not supported" in excinfo.value.message
        assert "IMAGE_LIMITS_UNRESOLVED" not in excinfo.value.message
        assert X2TextConstants.IMAGE_LIMITS not in x2text.process.call_args.kwargs


class TestExtractionErrorCodes:
    def test_limit_errors_keep_their_code_and_status(self) -> None:
        err = ImageLimitExceededError(
            "This document has 25 pages.",
            error_code=codes.IMAGE_PAGE_CAP_EXCEEDED,
            charged=False,
        )
        x2text = _x2text(image_mode=True, process_side_effect=err)
        with pytest.raises(ExtractionError) as excinfo:
            _run_extract(x2text, {}, policy=ImageModePolicy.ceiling_only())
        # Same "CODE: message" shape as the answer-time bridge.
        assert excinfo.value.message == (
            f"{codes.IMAGE_PAGE_CAP_EXCEEDED}: This document has 25 pages."
        )
        assert excinfo.value.code == 400

    def test_other_extractor_errors_are_unchanged(self) -> None:
        x2text = _x2text(image_mode=False, process_side_effect=ExtractorError("boom"))
        with pytest.raises(ExtractionError) as excinfo:
            _run_extract(x2text, {})
        assert excinfo.value.message == "Error from text extractor 'LLMWhisperer'. boom"
