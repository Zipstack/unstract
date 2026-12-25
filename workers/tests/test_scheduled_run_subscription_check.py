"""The subscription check at the start of a triggered pipeline run (UN-4149).

A run is stopped only by an explicit ``run_allowed: false`` from the backend,
and then before any status update, notification or execution. Every failed or
unclear check lets the run go ahead.
"""

from unittest.mock import MagicMock, patch

import pytest
from scheduler import tasks
from shared.clients.base_client import APIRequestError
from shared.clients.execution_client import ExecutionAPIClient
from shared.data.response_models import APIResponse

_ORG = "org_abc"
_PIPELINE_ID = "11111111-1111-1111-1111-111111111111"
_WORKFLOW_ID = "22222222-2222-2222-2222-222222222222"


def _run(**check):
    """Run the task with ``check`` configuring the backend's answer."""
    client = MagicMock()
    client.get_pipeline_data.return_value = APIResponse.success_response(
        data={
            "status": "success",
            "pipeline": {
                "id": _PIPELINE_ID,
                "pipeline_name": "Nightly",
                "workflow": _WORKFLOW_ID,
            },
        }
    )
    client.create_workflow_execution.return_value = {"execution_id": "exec-1"}
    client.check_scheduled_run.configure_mock(**check)
    with (
        patch.object(tasks, "get_singleton_api_client", return_value=client),
        patch.object(tasks, "trigger_notification") as notify,
        patch.object(tasks, "dispatch") as dispatch,
    ):
        tasks.execute_pipeline_task_v2(
            organization_id=_ORG, pipeline_id=_PIPELINE_ID, pipeline_name="Nightly"
        )
    client.check_scheduled_run.assert_called_once_with(
        pipeline_id=_PIPELINE_ID, organization_id=_ORG
    )
    return client, notify, dispatch


def test_refused_run_leaves_no_trace():
    client, notify, dispatch = _run(return_value={"run_allowed": False})

    client.update_pipeline_status.assert_not_called()
    client.create_workflow_execution.assert_not_called()
    notify.assert_not_called()
    dispatch.assert_not_called()


@pytest.mark.parametrize(
    "check",
    [
        pytest.param({"return_value": {"run_allowed": True}}, id="allowed"),
        pytest.param({"return_value": {}}, id="no-verdict"),
        pytest.param({"return_value": {"run_allowed": None}}, id="null-verdict"),
        pytest.param({"return_value": None}, id="empty-body"),
        pytest.param(
            {"side_effect": APIRequestError("Client error: 404", status_code=404)},
            id="backend-without-the-endpoint",
        ),
        pytest.param(
            {"side_effect": APIRequestError("Server error: 500", status_code=500)},
            id="server-error",
        ),
        pytest.param(
            {"side_effect": APIRequestError("Request timeout error")}, id="timeout"
        ),
    ],
)
def test_run_goes_ahead_without_an_explicit_refusal(check):
    client, notify, dispatch = _run(**check)

    client.create_workflow_execution.assert_called_once()
    notify.assert_called_once()
    dispatch.assert_called_once()


def test_client_posts_to_the_pipeline_check_endpoint():
    # The backend's test_check_scheduled_run resolves this same path.
    client = ExecutionAPIClient.__new__(ExecutionAPIClient)
    with patch.object(ExecutionAPIClient, "_make_request") as request:
        client.check_scheduled_run(_PIPELINE_ID, organization_id=_ORG)

    assert request.call_args.args[:2] == (
        "POST",
        f"v1/pipeline/{_PIPELINE_ID}/check-scheduled-run/",
    )
    assert request.call_args.kwargs["organization_id"] == _ORG
