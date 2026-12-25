"""Pipeline updates roll back when rescheduling fails."""

from unittest.mock import patch

from django.test import TestCase
from permissions.roles import ResourceRole
from permissions.tests.base import CoOwnerOrgTestMixin
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate
from scheduler.exceptions import JobSchedulingError
from workflow_manager.workflow_v2.models.workflow import Workflow

from pipeline_v2.models import Pipeline
from pipeline_v2.views import PipelineViewSet

OLD_CRON = "0 9 * * *"
NEW_CRON = "0 10 * * *"


class PipelineUpdateIsAtomicWithSchedulingTests(CoOwnerOrgTestMixin, TestCase):
    def setUp(self) -> None:
        self._seed_org()
        workflow = Workflow.objects.create(
            workflow_name="wf", organization=self.org, created_by=self.owner
        )
        workflow.memberships.create(user=self.owner, role=ResourceRole.OWNER)
        self.pipeline = Pipeline.objects.create(
            pipeline_name="pipe",
            workflow=workflow,
            organization=self.org,
            created_by=self.owner,
            pipeline_type=Pipeline.PipelineType.ETL,
            cron_string=OLD_CRON,
            scheduled=True,
            active=True,
        )
        self.pipeline.memberships.create(user=self.owner, role=ResourceRole.OWNER)
        self.factory = APIRequestFactory()

    def _patch(self, payload: dict):
        view = PipelineViewSet.as_view({"patch": "partial_update"})
        request = self.factory.patch("/x/", payload, format="json")
        force_authenticate(request, user=self.owner)
        return view(request, pk=str(self.pipeline.pk))

    def test_scheduling_failure_rolls_back_the_row(self) -> None:
        with patch(
            "pipeline_v2.serializers.crud.SchedulerHelper.add_or_update_job",
            side_effect=JobSchedulingError,
        ):
            response = self._patch({"cron_string": NEW_CRON})

        self.assertEqual(
            response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR, response.data
        )
        self.pipeline.refresh_from_db()
        self.assertEqual(self.pipeline.cron_string, OLD_CRON)

    def test_successful_scheduling_saves_the_row(self) -> None:
        with patch(
            "pipeline_v2.serializers.crud.SchedulerHelper.add_or_update_job"
        ) as add_job:
            response = self._patch({"cron_string": NEW_CRON})

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        add_job.assert_called_once()
        self.pipeline.refresh_from_db()
        self.assertEqual(self.pipeline.cron_string, NEW_CRON)
