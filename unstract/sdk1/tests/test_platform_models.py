"""Platform model ids (`platform:<role>`) resolve through platform-service."""

import sys
from types import ModuleType
from unittest.mock import MagicMock, patch

import pytest
import requests

sys.modules.setdefault("magic", ModuleType("magic"))

from unstract.sdk1.constants import Common, PlatformModelIds  # noqa: E402
from unstract.sdk1.exceptions import SdkError  # noqa: E402
from unstract.sdk1.platform import PlatformHelper  # noqa: E402
from unstract.sdk1.tool.stream import StreamMixin  # noqa: E402

FAKE_KEY = "fake-caller-key-for-tests"
FAKE = {
    "llm": {
        "adapter_id": "anthropic|90ebd4cd-2f19-4cef-a884-9eeb6ac0f203",
        "adapter_metadata": {"model": "claude-haiku-5-5", "api_key": "fake"},
        "adapter_name": "Platform LLM",
    },
}


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PLATFORM_SERVICE_HOST", "http://platform")
    monkeypatch.setenv("PLATFORM_SERVICE_PORT", "3001")
    monkeypatch.setenv("PLATFORM_SERVICE_API_KEY", "fake-org-bearer")
    monkeypatch.setenv(PlatformModelIds.CALLER_KEY_ENV, FAKE_KEY)
    monkeypatch.setenv("PLATFORM_SERVICE_MAX_RETRIES", "0")


@pytest.fixture
def tool() -> StreamMixin:
    return StreamMixin()


def _ok(payload: dict) -> MagicMock:
    resp = MagicMock()
    resp.json.return_value = {**payload}
    resp.raise_for_status.return_value = None
    return resp


def _http_error(status: int, body: dict) -> requests.HTTPError:
    resp = requests.Response()
    resp.status_code = status
    resp.headers["Content-Type"] = "application/json"
    resp._content = __import__("json").dumps(body).encode()
    return requests.HTTPError(response=resp)


def _expected(role: str) -> dict:
    cfg = {**FAKE[role]}
    cfg.pop("adapter_name")
    cfg[Common.ADAPTER_NAME] = FAKE[role]["adapter_name"]
    return cfg


def test_a_platform_id_is_fetched_from_platform_service_not_the_env(
    tool: StreamMixin,
) -> None:
    with patch("unstract.sdk1.platform.requests.get", return_value=_ok(FAKE["llm"])) as g:
        cfg = PlatformHelper.get_adapter_config(tool, "platform:llm")
    assert cfg == _expected("llm")
    assert g.call_args.args[0].endswith("/platform_model")
    assert g.call_args.kwargs["params"] == {"role": "llm"}
    assert g.call_args.kwargs["headers"]["Authorization"] == "Bearer fake-org-bearer"


def test_the_caller_key_is_sent_from_the_env(tool: StreamMixin) -> None:
    with patch("unstract.sdk1.platform.requests.get", return_value=_ok(FAKE["llm"])) as g:
        PlatformHelper.get_adapter_config(tool, "platform:llm")
    assert g.call_args.kwargs["headers"]["X-Platform-Models-Key"] == FAKE_KEY


def test_no_caller_key_means_not_configured_and_no_request(
    tool: StreamMixin, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(PlatformModelIds.CALLER_KEY_ENV)
    with patch("unstract.sdk1.platform.requests.get") as g:
        with pytest.raises(SdkError, match="platform models are not configured"):
            PlatformHelper.get_adapter_config(tool, "platform:llm")
    assert not g.called


def test_platform_ids_are_not_public_adapters() -> None:
    assert not PlatformHelper.is_public_adapter(adapter_id="platform:llm")
    assert PlatformHelper.is_platform_model("platform:ink_llm")
    assert not PlatformHelper.is_platform_model("3f2a9c1e-0000-4000-8000-000000000000")
    assert PlatformModelIds.ROLES == ("llm", "lite_llm", "ink_llm", "x2text")
    assert PlatformModelIds.LITE_LLM == "platform:lite_llm"


def test_an_unknown_platform_role_is_refused_before_any_call(tool: StreamMixin) -> None:
    with patch("unstract.sdk1.platform.requests.get") as g:
        with pytest.raises(SdkError):
            PlatformHelper.get_adapter_config(tool, "platform:embedding")
    assert not g.called


def test_platform_models_not_configured_reads_clearly(tool: StreamMixin) -> None:
    resp = MagicMock()
    resp.raise_for_status.side_effect = _http_error(
        404, {"error": "platform models are not configured"}
    )
    with patch("unstract.sdk1.platform.requests.get", return_value=resp) as g:
        with pytest.raises(SdkError, match="platform models are not configured"):
            PlatformHelper.get_adapter_config(tool, "platform:llm")
    assert g.call_count == 1  # a 404 is not retried


def test_a_platform_model_usage_row_is_tagged_and_priced(tool: StreamMixin) -> None:
    from unstract.sdk1.llm import LLM

    with patch.object(
        PlatformHelper, "get_adapter_config", return_value=_expected("llm")
    ):
        llm = LLM(adapter_instance_id="platform:llm", tool=tool)
    llm._record_usage(
        model="claude-haiku-5-5",
        messages=[{"role": "user", "content": "x"}],
        usage={"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100},
        llm_api="completion",
    )
    rec = llm.flush_pending_usage()[0]
    assert rec["adapter_instance_id"] == "platform:llm"
    assert rec["cost_in_dollars"] > 0
