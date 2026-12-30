"""A workflow whose tool fails pre-run validation stores the backend's message.

The real worker client and validation, with only HTTP stubbed: the backend's
validate endpoint answers 422 with its per-tool errors, and the error stored
on the execution is that message, once, within the column's length.
"""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest
import requests
from shared.api.internal_client import InternalAPIClient
from shared.workflow.execution.tool_validation import (
    ToolValidationError,
    validate_workflow_tool_instances,
)

from unstract.workflow_execution.exceptions import ContainerToolNotSupportedError

# backend/workflow_manager/workflow_v2/models/execution.py EXECUTION_ERROR_LENGTH:
# the stored error is cut to this many characters.
EXECUTION_ERROR_LENGTH = 256


@pytest.fixture(autouse=True)
def _internal_api(monkeypatch):
    monkeypatch.setenv("INTERNAL_API_BASE_URL", "http://backend/internal")
    monkeypatch.setenv("INTERNAL_SERVICE_API_KEY", "svc")


def _response(status: int, body: dict) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response.reason = "Unprocessable Entity" if status == 422 else "OK"
    response._content = json.dumps(body).encode()
    response.headers["Content-Type"] = "application/json"
    return response


def _validate(validate_status: int, validate_body: dict) -> tuple[list[dict], Exception]:
    """Runs the validation against the stubbed backend.

    Returns the error messages stored on the execution and what was raised.
    """
    stored: list[dict] = []

    def backend(self, method, url, **kwargs):
        if "tool-execution/validate" in url:
            return _response(validate_status, validate_body)
        raise AssertionError(f"unexpected request {method} {url}")

    client = InternalAPIClient()
    tools = type("Tools", (), {"tool_instances": [{"id": "ti-1", "tool_id": "classify"}]})
    with (
        patch.object(requests.Session, "request", backend),
        patch.object(client, "get_tool_instances_by_workflow", return_value=tools),
        patch.object(
            client,
            "update_workflow_execution_status",
            side_effect=lambda **kw: stored.append(kw),
        ),
        patch(
            "shared.workflow.execution.tool_validation._create_workflow_logger",
            return_value=None,
        ),
    ):
        with pytest.raises(Exception) as raised:
            validate_workflow_tool_instances(
                api_client=client,
                workflow_id="wf-1",
                execution_id="ex-1",
                organization_id="org-1",
            )
    return stored, raised.value


def _rejection_body(message: str) -> dict:
    """The validate endpoint's 422 body for one tool that cannot run."""
    return {
        "success": False,
        "validated_instances": [],
        "errors": [{"tool_id": "classify", "tool_instance_id": "ti-1", "error": message}],
        "workflow_id": "wf-1",
    }


def test_the_stored_error_is_the_backends_message_in_full():
    message = ContainerToolNotSupportedError.message_for(["classify"])
    stored, raised = _validate(422, _rejection_body(message))

    assert len(stored) == 1, stored  # stored once, not again by the outer handler
    error = stored[0]["error_message"]
    assert message in error[:EXECUTION_ERROR_LENGTH]
    assert "API call failed" not in error
    assert "422" not in error
    assert stored[0]["status"] == "ERROR"
    # the task stores str(raised) when it fails: the same message
    assert isinstance(raised, ToolValidationError)
    assert str(raised) == error


def test_the_message_leads_with_the_action_and_fits():
    for tools in (["classify"], ["classify", "text_extractor"]):
        message = ContainerToolNotSupportedError.message_for(tools)
        assert message.startswith("Replace 'classify'")
        assert "exported from Prompt Studio" in message
        assert len(f"Tool instance validation failed: classify: {message}") < 200


def test_a_failed_call_without_tool_errors_is_still_reported():
    stored, raised = _validate(422, {"detail": "unexpected"})

    assert len(stored) == 1, stored
    assert "API call failed" in stored[0]["error_message"]
    assert isinstance(raised, ToolValidationError)
