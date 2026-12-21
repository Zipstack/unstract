"""A failed execution releases its slot by org id, and answers 500.

`drf_standardized_errors` turns the view's re-raise into a 500 response, so
the exception does not escape `as_view()`.
"""

from __future__ import annotations

from unittest.mock import ANY, patch

from account_v2.models import Organization
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIRequestFactory
from utils.user_context import UserContext
from workflow_manager.workflow_v2.models.workflow import Workflow

from api_v2.api_deployment_views import DeploymentExecution
from api_v2.models import APIDeployment, APIKey

ORG_ID = "org-slot-release"


class SlotReleaseOnExecutionFailureTest(TestCase):
    def setUp(self) -> None:
        Organization.objects.create(
            name=ORG_ID, display_name="Org", organization_id=ORG_ID
        )
        self.addCleanup(UserContext.set_organization_identifier, None)
        UserContext.set_organization_identifier(ORG_ID)
        self.workflow = Workflow.objects.create(workflow_name="wf", is_active=True)
        self.api = APIDeployment.objects.create(api_name="api", workflow=self.workflow)
        self.key = APIKey.objects.create(api=self.api)

    def test_a_failed_execution_releases_by_org_id_string(self) -> None:
        request = APIRequestFactory().post(
            f"/deployment/api/{ORG_ID}/api/",
            {"files": SimpleUploadedFile("doc.txt", b"hello")},
            format="multipart",
            HTTP_AUTHORIZATION=f"Bearer {self.key.api_key}",
        )
        with (
            patch(
                "api_v2.api_deployment_views.APIDeploymentRateLimiter.check_and_acquire",
                return_value=(True, {}),
            ),
            patch(
                "api_v2.api_deployment_views.APIDeploymentRateLimiter.release_slot"
            ) as release,
            patch(
                "api_v2.api_deployment_views.DeploymentHelper.execute_workflow",
                side_effect=RuntimeError("boom"),
            ),
        ):
            response = DeploymentExecution.as_view()(
                request, org_name=ORG_ID, api_name="api"
            )

        self.assertEqual(response.status_code, 500)
        # By org id string: release_slot formats it into the Redis key.
        release.assert_called_once_with(ORG_ID, ANY)
