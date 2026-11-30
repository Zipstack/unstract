"""The settings surface the keys screen calls.

Mocked at the ORM, like the rest of this suite -- these pin the view's
contract (what an absent row returns, what a write is scoped to), not Django's
ability to save a model.
"""

import os
from unittest import mock

import django
import pytest
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from rest_framework.parsers import JSONParser  # noqa: E402
from rest_framework.request import Request  # noqa: E402
from rest_framework.test import APIRequestFactory  # noqa: E402

from agent_kv import hitl_config_views as views  # noqa: E402

KEY_ID = "11111111-2222-3333-4444-555555555555"


@pytest.fixture
def org():
    with mock.patch.object(views, "UserContext") as ctx:
        ctx.get_organization.return_value = mock.Mock(name="org")
        yield ctx.get_organization.return_value


@pytest.fixture
def rows():
    with mock.patch.object(views, "AgentKVHitlConfig") as model:
        model.SYNC_WITH_QUEUE = "Queue"
        model.objects.filter.return_value.first.return_value = None
        yield model


@pytest.fixture
def keys():
    with mock.patch.object(views, "AgentKVKey") as model:
        yield model


def _request(method="get", data=None):
    """A DRF request, because the views read `request.data`.

    `APIRequestFactory` returns a plain Django `HttpRequest`, which has no
    `.data` -- the view then raises `AttributeError` rather than doing
    anything a test could judge.
    """
    factory = APIRequestFactory()
    raw = getattr(factory, method)("/x", data or {}, format="json")
    req = Request(raw, parsers=[JSONParser()])
    req.user = mock.Mock()
    return req


class TestReadingAConfiguration:
    def test_an_absent_row_is_the_empty_configuration_not_a_404(
        self, org, rows, keys
    ):
        """"No configuration" is the normal state for a key, not an error.

        A screen forced to treat 404 as success will eventually treat a real
        404 as success too.
        """
        resp = views.AgentKVHitlConfigView().get(_request(), pk=KEY_ID)

        assert resp.status_code == 200
        assert resp.data == {
            "hitl_queue_name": "",
            "hitl_rules": None,
            "sync_with": "Queue",
            "ttl_hours": None,
        }

    def test_the_organisation_default_is_the_same_endpoint_with_no_key(
        self, org, rows, keys
    ):
        views.AgentKVHitlConfigView().get(_request(), pk=None)

        # No key lookup at all for the default scope.
        keys.objects.get.assert_not_called()
        assert rows.objects.filter.call_args.kwargs["key"] is None


class TestScoping:
    def test_a_key_is_looked_up_inside_the_current_organisation(
        self, org, rows, keys
    ):
        """A bare id lookup would cross organisations.

        One organisation's administrator could then read, or rewrite, how
        another's documents are reviewed.
        """
        views.AgentKVHitlConfigView().get(_request(), pk=KEY_ID)

        assert keys.objects.get.call_args.kwargs == {
            "id": KEY_ID,
            "organization": org,
        }

    def test_a_write_is_scoped_to_the_organisation_and_the_key(
        self, org, rows, keys
    ):
        with mock.patch.object(views, "AgentKVHitlConfigSerializer") as ser:
            ser.return_value.is_valid.return_value = True
            views.AgentKVHitlConfigView().put(
                _request("put", {"hitl_queue_name": "invoices"}), pk=KEY_ID
            )

        saved = ser.return_value.save.call_args.kwargs
        assert saved["organization"] is org
        assert saved["key"] is keys.objects.get.return_value


class TestClearing:
    def test_deleting_an_absent_row_is_still_204(self, org, rows, keys):
        """The caller asked for "no configuration here", and that is the state."""
        resp = views.AgentKVHitlConfigView().delete(_request("delete"), pk=KEY_ID)

        assert resp.status_code == 204

    def test_deleting_an_existing_row_removes_it(self, org, rows, keys):
        row = mock.Mock()
        rows.objects.filter.return_value.first.return_value = row

        views.AgentKVHitlConfigView().delete(_request("delete"), pk=KEY_ID)

        row.delete.assert_called_once()


@pytest.fixture
def jobs():
    with mock.patch.object(views, "AgentKVJob") as model:
        chain = model.objects.filter.return_value.exclude.return_value.order_by
        chain.return_value.first.return_value = None
        yield model


def _newest_job(jobs, result_ref="org/o/j/result.json"):
    job = mock.Mock(id="job-1", result_ref=result_ref)
    (
        jobs.objects.filter.return_value.exclude.return_value.order_by.return_value.first.return_value
    ) = job
    return job


class TestFieldSuggestions:
    def test_a_key_that_has_never_run_suggests_nothing(self, org, jobs):
        resp = views.AgentKVHitlFieldsView().get(_request(), pk=KEY_ID)

        assert resp.data == {"fields": [], "source": None}

    def test_key_paths_come_back_sorted_and_deduplicated(self, org, jobs):
        _newest_job(jobs)
        result = {
            "keys": [
                {"key_path": "vendor"},
                {"key_path": "invoice_total"},
                {"key_path": "vendor"},
                {"no_key_path": True},
            ]
        }
        with mock.patch.object(views, "read_result", return_value=result):
            resp = views.AgentKVHitlFieldsView().get(_request(), pk=KEY_ID)

        assert resp.data["fields"] == ["invoice_total", "vendor"]

    def test_a_purged_result_is_not_an_error(self, org, jobs):
        """An old job's result is gone by design; the screen still works."""
        _newest_job(jobs)
        with mock.patch.object(
            views, "read_result", side_effect=FileNotFoundError("purged")
        ):
            resp = views.AgentKVHitlFieldsView().get(_request(), pk=KEY_ID)

        assert resp.status_code == 200
        assert resp.data == {"fields": [], "source": None}

    def test_a_table_result_simply_has_no_key_names(self, org, jobs):
        _newest_job(jobs)
        with mock.patch.object(views, "read_result", return_value={"tables": []}):
            resp = views.AgentKVHitlFieldsView().get(_request(), pk=KEY_ID)

        assert resp.data["fields"] == []

    def test_suggestions_are_scoped_to_the_organisation(self, org, jobs):
        views.AgentKVHitlFieldsView().get(_request(), pk=KEY_ID)

        assert jobs.objects.filter.call_args.kwargs["organization"] is org
        assert jobs.objects.filter.call_args.kwargs["api_key__id"] == KEY_ID
