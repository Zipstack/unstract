"""Polling ``GET /deployment/api/<org>/<api_name>/?execution_id=`` is scoped
to the deployment the API key belongs to.

The status fetch acknowledges a completed result and drops it from cache, so a
key for one deployment that could poll another's execution id would both read
that result and destroy it for its owner. A foreign id must answer exactly like
an id that does not exist. Needs a live DB (integration tier).
"""

from __future__ import annotations

import uuid
from unittest.mock import patch

from account_v2.models import Organization
from django.test import TestCase
from rest_framework.test import APIRequestFactory
from utils.user_context import UserContext
from workflow_manager.workflow_v2.enums import ExecutionStatus
from workflow_manager.workflow_v2.models.execution import WorkflowExecution
from workflow_manager.workflow_v2.models.workflow import Workflow

from api_v2.api_deployment_views import DeploymentExecution
from api_v2.models import APIDeployment, APIKey

ORG_ID = "org-exec-scope"


@patch("api_v2.api_deployment_views.DeploymentHelper.process_completed_execution")
@patch(
    "workflow_manager.workflow_v2.workflow_helper.ResultCacheUtils.get_api_results",
    return_value=[{"result": "secret"}],
)
class DeploymentExecutionScopeTest(TestCase):
    def setUp(self) -> None:
        Organization.objects.create(
            name=ORG_ID, display_name="Org Scope", organization_id=ORG_ID
        )
        UserContext.set_organization_identifier(ORG_ID)
        # One shared workflow: the guard must scope by deployment, not workflow.
        workflow = Workflow.objects.create(workflow_name="wf-scope", is_active=True)
        self.api_a = APIDeployment.objects.create(api_name="api-a", workflow=workflow)
        self.api_b = APIDeployment.objects.create(api_name="api-b", workflow=workflow)
        self.key_a = APIKey.objects.create(api=self.api_a)

        self.exec_a = self._completed_execution(workflow, self.api_a)
        self.exec_b = self._completed_execution(workflow, self.api_b)

        self.view = DeploymentExecution.as_view()
        self.factory = APIRequestFactory()

    @staticmethod
    def _completed_execution(workflow, api) -> WorkflowExecution:
        return WorkflowExecution.objects.create(
            workflow=workflow,
            pipeline_id=api.id,
            execution_mode=WorkflowExecution.Mode.QUEUE,
            execution_method=WorkflowExecution.Method.DIRECT,
            execution_type=WorkflowExecution.Type.COMPLETE,
            status=ExecutionStatus.COMPLETED.value,
        )

    def _poll_as_a(self, execution_id):
        request = self.factory.get(
            f"/deployment/api/{ORG_ID}/api-a/",
            {"execution_id": str(execution_id)},
            HTTP_AUTHORIZATION=f"Bearer {self.key_a.api_key}",
        )
        response = self.view(request, org_name=ORG_ID, api_name="api-a")
        response.render()
        return response

    def test_foreign_execution_is_not_found_and_untouched(
        self, get_api_results, process_completed
    ) -> None:
        response = self._poll_as_a(self.exec_b.id)

        self.assertEqual(response.status_code, 404)
        self.assertNotIn(b"secret", response.content)
        get_api_results.assert_not_called()
        process_completed.assert_not_called()
        self.exec_b.refresh_from_db()
        self.assertFalse(self.exec_b.result_acknowledged)

    def test_foreign_and_nonexistent_ids_answer_alike(
        self, get_api_results, process_completed
    ) -> None:
        missing_id = uuid.uuid4()
        foreign = self._poll_as_a(self.exec_b.id)
        missing = self._poll_as_a(missing_id)

        self.assertEqual(foreign.status_code, missing.status_code)
        self.assertEqual(
            foreign.content.replace(str(self.exec_b.id).encode(), b"<id>"),
            missing.content.replace(str(missing_id).encode(), b"<id>"),
        )

    def test_own_execution_is_returned_and_acknowledged(
        self, get_api_results, process_completed
    ) -> None:
        response = self._poll_as_a(self.exec_a.id)

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"secret", response.content)
        process_completed.assert_called_once()
        self.exec_a.refresh_from_db()
        self.assertTrue(self.exec_a.result_acknowledged)
