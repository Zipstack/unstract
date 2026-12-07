"""The settings surface the keys screen calls.

Mocked at the ORM, like the rest of this suite -- these pin the view's
contract (what an absent row returns, what a write is scoped to), not Django's
ability to save a model.
"""

import contextlib
import os
from unittest import mock

import django
import pytest
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from django.db.models import Q  # noqa: E402
from rest_framework.parsers import JSONParser  # noqa: E402
from rest_framework.request import Request  # noqa: E402
from rest_framework.test import APIRequestFactory  # noqa: E402

from agent_kv import hitl_config_views as views  # noqa: E402
from agent_kv.models import AgentKVKey, JobStatus  # noqa: E402
from django.db import IntegrityError  # noqa: E402
from rest_framework.exceptions import NotFound  # noqa: E402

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


@pytest.fixture(autouse=True)
def savepoint():
    """`transaction.atomic` stubbed, because these tests have no database.

    The PUT takes a savepoint so that it can catch the `IntegrityError` a
    competing first insert raises. It is load-bearing rather than decorative:
    under `DJANGO_ATOMIC_REQUESTS` the view already runs inside a transaction
    and a failed statement poisons it, so without one the re-read would raise
    `TransactionManagementError` instead of answering. A stub cannot show
    that it works; it lets `test_the_write_is_wrapped_in_a_savepoint` assert
    that one is taken.
    """
    with mock.patch.object(views.transaction, "atomic") as atomic:
        atomic.side_effect = lambda *a, **kw: contextlib.nullcontext()
        yield atomic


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
    """A queryset double whose chaining is length- and order-independent.

    The view chains `filter(...).filter(Q(...)).exclude(...).order_by(...)
    .first()`. A fixture that spells one exact chain breaks SILENTLY the
    moment a filter is added: the extra call lands on a fresh auto-
    `MagicMock`, the configured `first()` is never reached, and the test then
    passes through a different branch than the one it names.

    That is not hypothetical -- it is what happened when the `files_purged`
    and `expires_at` filters were added. Both tests below stayed green while
    testing nothing, and deleting either filter would have stayed green too.
    """
    with mock.patch.object(views, "AgentKVJob") as model:
        qs = mock.MagicMock(name="queryset")
        for method in ("filter", "exclude", "order_by"):
            getattr(qs, method).return_value = qs
        qs.first.return_value = None
        model.objects.filter.return_value = qs
        yield model


def _queryset(jobs):
    return jobs.objects.filter.return_value


def _newest_job(jobs, result_ref="org/o/j/result.json"):
    job = mock.Mock(id="job-1", result_ref=result_ref)
    _queryset(jobs).first.return_value = job
    return job


def _all_filter_kwargs(jobs):
    """Every `filter(**kw)` on the chain, merged."""
    merged = {}
    for call in list(jobs.objects.filter.call_args_list) + list(
        _queryset(jobs).filter.call_args_list
    ):
        merged.update(call.kwargs)
    return merged


def _all_filter_args(jobs):
    """Positional `filter(*a)` arguments -- where a `Q` object lands."""
    out = []
    for call in list(jobs.objects.filter.call_args_list) + list(
        _queryset(jobs).filter.call_args_list
    ):
        out.extend(call.args)
    return out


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


class TestTheFieldLookupRefusesStaleResults:
    """The filters are the only thing stopping this reading a dead result.

    A job can be COMPLETED with a non-empty `result_ref` and have had its
    result destroyed underneath it -- by a caller's DELETE or by the TTL
    sweep. The row's own columns are the only record of that; the ref cannot
    be inspected to find out.

    These assert on the predicates rather than the outcome, because the
    outcome is indistinguishable: a stale result and no result both end as
    `{"fields": [], "source": None}`. Deleting either filter left the suite
    green before this.
    """

    def test_a_purged_result_is_excluded_by_predicate(self, org, jobs):
        views.AgentKVHitlFieldsView().get(_request(), pk=KEY_ID)

        assert _all_filter_kwargs(jobs).get("files_purged") is False

    def test_an_expired_result_is_excluded_by_predicate(self, org, jobs):
        views.AgentKVHitlFieldsView().get(_request(), pk=KEY_ID)

        # A `Q` object, because the rule is "no expiry, or not yet expired".
        qs = [a for a in _all_filter_args(jobs) if isinstance(a, Q)]
        assert qs, "no Q object reached filter(); the expiry rule is missing"
        assert "expires_at" in str(qs[0])

    def test_only_completed_jobs_are_considered(self, org, jobs):
        views.AgentKVHitlFieldsView().get(_request(), pk=KEY_ID)

        assert _all_filter_kwargs(jobs).get("status") == JobStatus.COMPLETED

    def test_a_job_with_no_stored_result_is_excluded(self, org, jobs):
        views.AgentKVHitlFieldsView().get(_request(), pk=KEY_ID)

        assert _queryset(jobs).exclude.call_args.kwargs == {"result_ref": ""}

    def test_the_newest_one_wins(self, org, jobs):
        views.AgentKVHitlFieldsView().get(_request(), pk=KEY_ID)

        assert _queryset(jobs).order_by.call_args.args == ("-completed_at",)


class TestTheViewsOwnTenantScope:
    """`_row`'s `organization=` is the ONLY tenant guard on the org default.

    For a key scope the key lookup is itself org-scoped, so the blast radius
    is small. For the organisation default (`pk=None` -> `key=None`) there is
    no key to scope, and the partial unique index guarantees exactly one
    default per organisation -- so without this filter, `filter(key=None)
    .first()` returns an arbitrary organisation's default and a PUT rewrites
    it. Reducing `_row` to `filter(key=key)` survived the whole suite.
    """

    def test_reading_the_org_default_is_scoped_to_the_organisation(self, org, rows):
        views.AgentKVHitlConfigView().get(_request(), pk=None)

        assert rows.objects.filter.call_args.kwargs.get("organization") is org

    def test_reading_a_keys_row_is_scoped_to_the_organisation(self, org, rows, keys):
        views.AgentKVHitlConfigView().get(_request(), pk=KEY_ID)

        assert rows.objects.filter.call_args.kwargs.get("organization") is org


class TestTheScopeADeleteActuallyTargets:
    """`pk` has to reach the lookup, or a DELETE hits the wrong scope.

    Reading `self._row(None)` instead of `self._row(self._scope(pk))`
    survived: both delete tests pass `pk=KEY_ID`, and the `rows` double
    returns the same row whatever it is filtered by, so "deleted the key's
    row" and "deleted the organisation default" were indistinguishable. A
    `DELETE /keys/{id}/hitl-config/` that wiped the org default passed.
    """

    def test_deleting_a_keys_row_targets_that_key(self, org, rows, keys):
        views.AgentKVHitlConfigView().delete(_request("delete"), pk=KEY_ID)

        assert rows.objects.filter.call_args.kwargs["key"] is keys.objects.get.return_value

    def test_deleting_the_default_targets_the_keyless_row(self, org, rows):
        views.AgentKVHitlConfigView().delete(_request("delete"), pk=None)

        assert rows.objects.filter.call_args.kwargs["key"] is None


class TestReadingAConfigurationThatExists:
    """Returning the empty payload instead of the row survived the suite.

    Only the absent-row case was covered, so the endpoint could have been
    incapable of ever returning a saved configuration.
    """

    def test_a_saved_row_is_serialised_back(self, org, rows, keys):
        row = mock.Mock(
            hitl_queue_name="invoices",
            hitl_rules={"rule_json": {"id": "r"}},
            sync_with="Queue",
            ttl_hours=48,
        )
        rows.objects.filter.return_value.first.return_value = row

        resp = views.AgentKVHitlConfigView().get(_request(), pk=KEY_ID)

        assert resp.data["hitl_queue_name"] == "invoices"
        assert resp.data["hitl_rules"] == {"rule_json": {"id": "r"}}
        assert resp.data["ttl_hours"] == 48


class TestTwoAdministratorsSavingAtOnce:
    """Both first writes read no row, so both INSERT; one of them loses.

    The two unique constraints exist so that exactly one row per scope can
    exist, which means the loser's INSERT raises `IntegrityError`. It was
    saving valid settings -- a 500 is the wrong answer to a double-click or
    to two open tabs.

    The serializer class is mocked, as `test_a_write_is_scoped_...` does:
    what is under test is the view's recovery, not validation.
    """

    def _put(self):
        return _request("put", {"hitl_queue_name": "invoices"})

    def test_a_competing_insert_is_rewritten_as_an_update(self, org, rows, keys):
        existing = mock.Mock()
        rows.objects.filter.return_value.first.side_effect = [None, existing]

        with mock.patch.object(views, "AgentKVHitlConfigSerializer") as ser:
            ser.return_value.is_valid.return_value = True
            ser.return_value.save.side_effect = [IntegrityError("duplicate key"), None]
            resp = views.AgentKVHitlConfigView().put(self._put(), pk=KEY_ID)

        assert resp.status_code == 200
        assert ser.return_value.save.call_count == 2
        # The first attempt believed it was creating the row; the retry knows
        # it is updating the winner's, so it must not restamp `created_by`.
        first, second = ser.return_value.save.call_args_list
        assert "created_by" in first.kwargs
        assert "created_by" not in second.kwargs
        # And the retry serialises the row it found, rather than `None` again.
        assert ser.call_args_list[1].args[0] is existing

    def test_the_write_is_wrapped_in_a_savepoint(self, org, rows, keys, savepoint):
        with mock.patch.object(views, "AgentKVHitlConfigSerializer") as ser:
            ser.return_value.is_valid.return_value = True
            views.AgentKVHitlConfigView().put(self._put(), pk=KEY_ID)
        assert savepoint.called

    def test_an_integrity_error_that_is_NOT_the_race_is_not_swallowed(
        self, org, rows, keys
    ):
        """Still no row on the re-read, so something else refused the write.

        Answering 200 here would report success for a write that did not
        happen.
        """
        rows.objects.filter.return_value.first.side_effect = [None, None]

        with mock.patch.object(views, "AgentKVHitlConfigSerializer") as ser:
            ser.return_value.is_valid.return_value = True
            ser.return_value.save.side_effect = IntegrityError("some other constraint")
            with pytest.raises(IntegrityError):
                views.AgentKVHitlConfigView().put(self._put(), pk=KEY_ID)

        # Not retried, which `pytest.raises` alone does not establish: a
        # second attempt would raise the same error and look identical from
        # outside.
        assert ser.return_value.save.call_count == 1


class TestAnUnknownKey:
    """A 404, not the 500 an uncaught `DoesNotExist` gives.

    `AgentKVKey.DoesNotExist` is neither an `APIException` nor `Http404`, and
    nothing in the handler chain converts it -- so a stale settings modal on
    a deleted key was a server error. Also the cross-tenant response, which
    is why it must be the same answer for both.
    """

    @pytest.mark.parametrize("method", ["get", "put", "delete"])
    def test_every_config_method_answers_404(self, org, rows, keys, method):
        # The `keys` fixture patches the model CLASS, so `DoesNotExist` on it
        # is a `MagicMock` -- and `except <MagicMock>` is a `TypeError`, not a
        # miss. Put the real exception back on the double, the same reason
        # `_patch_org_default` patches `objects` rather than the class.
        keys.DoesNotExist = AgentKVKey.DoesNotExist
        keys.objects.get.side_effect = AgentKVKey.DoesNotExist

        with pytest.raises(NotFound):
            getattr(views.AgentKVHitlConfigView(), method)(_request(method), pk=KEY_ID)


class TestTheFieldSourceIsReported:
    """The screen tells the user which job the suggestions came from."""

    def test_the_job_id_comes_back_as_the_source(self, org, jobs):
        job = _newest_job(jobs)
        with mock.patch.object(
            views, "read_result", return_value={"keys": [{"key_path": "total"}]}
        ):
            resp = views.AgentKVHitlFieldsView().get(_request(), pk=KEY_ID)

        assert resp.data["source"] == str(job.id)
        assert resp.data["fields"] == ["total"]
