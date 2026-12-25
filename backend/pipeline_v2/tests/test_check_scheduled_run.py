"""The internal endpoint a worker asks before it starts a pipeline run (UN-4149).

Driven through the routed view against real rows, because the point of a refusal
is what it leaves in the tables: both schedulers off, and the pipeline paused.
"""

import secrets
import sys
from types import ModuleType
from unittest.mock import MagicMock, patch

import pytest
from account_v2.models import Organization
from django.test import TestCase
from django.urls import resolve
from django_celery_beat.models import CrontabSchedule, PeriodicTask
from pg_queue.models import PgPeriodicSchedule
from rest_framework.test import APIRequestFactory
from utils.user_context import UserContext
from workflow_manager.workflow_v2.models.workflow import Workflow

# Imported here, not by the first resolve(): that runs inside patch.dict, which
# drops newly imported modules on exit, and later patches would hit a second copy.
from pipeline_v2 import internal_urls
from pipeline_v2.models import Pipeline

_HELPER_MODULE = "pluggable_apps.subscription_v2.subscription_helper"


def _subscription(**validate_etl_run):
    """Install a stand-in for the optional subscription module."""
    module = ModuleType(_HELPER_MODULE)
    module.SubscriptionHelper = MagicMock()
    module.SubscriptionHelper.validate_etl_run.configure_mock(**validate_etl_run)
    parents = {
        name: ModuleType(name)
        for name in ("pluggable_apps", "pluggable_apps.subscription_v2")
    }
    return patch.dict(sys.modules, {**parents, _HELPER_MODULE: module})


@pytest.mark.django_db
class CheckScheduledRunTest(TestCase):
    def setUp(self) -> None:
        slug = f"org-{secrets.token_hex(3)}"
        self.org = Organization.objects.create(
            name=slug, display_name=slug, organization_id=slug
        )
        workflow = Workflow._base_manager.create(
            workflow_name=f"wf-{slug}", organization=self.org
        )
        self.pipeline = Pipeline._base_manager.create(
            pipeline_name=f"p-{slug}",
            workflow=workflow,
            organization=self.org,
            pipeline_type=Pipeline.PipelineType.ETL,
            cron_string="0 * * * *",
            active=True,
        )
        self.pipeline_id = str(self.pipeline.id)
        # Beat-owned on purpose: both rows start enabled, so a refusal has to
        # turn each of them off.
        PeriodicTask.objects.create(
            name=self.pipeline_id,
            task="scheduler.tasks.execute_pipeline_task",
            crontab=CrontabSchedule.objects.create(minute="0"),
            enabled=True,
        )
        PgPeriodicSchedule.objects.create(
            pipeline_id=self.pipeline_id,
            organization_id=slug,
            cron_string="0 * * * *",
            enabled=True,
        )

    def _check(self, organization_id: str | None = None):
        path = f"/{self.pipeline_id}/check-scheduled-run/"
        match = resolve(path, urlconf=internal_urls)
        request = APIRequestFactory().post(path, {}, format="json")
        # Both are what InternalAPIAuthMiddleware sets from X-Organization-ID.
        organization_id = organization_id or self.org.organization_id
        request.organization_id = organization_id
        UserContext.set_organization_identifier(organization_id)
        self.addCleanup(UserContext.set_organization_identifier, None)
        return match.func(request, *match.args, **match.kwargs)

    def _state(self) -> tuple[bool, bool, bool]:
        """Whether Beat, the PG scheduler and the pipeline are still on."""
        return (
            PeriodicTask.objects.get(name=self.pipeline_id).enabled,
            PgPeriodicSchedule.objects.get(pipeline_id=self.pipeline_id).enabled,
            Pipeline._base_manager.get(id=self.pipeline_id).active,
        )

    def test_a_refusal_disables_the_schedule_everywhere(self) -> None:
        with _subscription(return_value=False):
            response = self._check()

        assert response.status_code == 200, response.data
        assert response.data["run_allowed"] is False
        assert self._state() == (False, False, False)

    def test_the_check_gets_the_organization_identifier(self) -> None:
        """Not the primary key, which would match no subscription."""
        with _subscription(return_value=True):
            self._check()
            helper = sys.modules[_HELPER_MODULE].SubscriptionHelper

        helper.validate_etl_run.assert_called_once_with(self.org.organization_id)

    def test_an_allowed_run_leaves_the_schedule_on(self) -> None:
        with _subscription(return_value=True):
            response = self._check()

        assert response.data["run_allowed"] is True
        assert self._state() == (True, True, True)

    def test_a_failed_check_is_an_error_and_disables_nothing(self) -> None:
        with _subscription(side_effect=TypeError("boom")):
            response = self._check()

        assert response.status_code == 500
        assert "run_allowed" not in response.data
        assert self._state() == (True, True, True)

    def test_without_the_subscription_module_every_run_is_allowed(self) -> None:
        # None in sys.modules makes the import raise ModuleNotFoundError.
        with patch.dict(sys.modules, {_HELPER_MODULE: None}):
            response = self._check()

        assert response.data["run_allowed"] is True
        assert self._state() == (True, True, True)

    def test_a_refusal_stands_when_disabling_fails(self) -> None:
        with (
            _subscription(return_value=False),
            patch("scheduler.tasks.disable_task", side_effect=RuntimeError("boom")),
        ):
            response = self._check()

        assert response.data["run_allowed"] is False

    def test_another_organizations_pipeline_is_not_found(self) -> None:
        other = Organization.objects.create(
            name="other", display_name="other", organization_id="org-other"
        )
        with _subscription(return_value=False):
            response = self._check(other.organization_id)

        assert response.status_code == 404
        assert self._state() == (True, True, True)
