"""Admission under the organisation's platform page cap.

Two halves. ``admit`` itself, with the policy and the counts mocked: which
limit applies, what is admitted, and that every failure that is not a decision
fails CLOSED as a 503. Then the submit view, in the mocked style of
``test_submit_view.py``: which submits are checked at all, what they reserve,
and that a refusal leaves no row and no held slot.

The lock and the count against real rows, with two submits racing, are in
``test_page_cap_db.py``.
"""

import contextlib
import logging
import os
import types
from datetime import UTC, datetime
from unittest import mock

import django
import pytest
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from account_v2.models import Organization  # noqa: E402
from django.core.files.uploadedfile import SimpleUploadedFile  # noqa: E402
from django.db import DatabaseError  # noqa: E402
from django.db.transaction import TransactionManagementError  # noqa: E402
from django.test import override_settings  # noqa: E402
from django.utils import timezone  # noqa: E402
from rest_framework.test import APIRequestFactory  # noqa: E402

from agent_kv import execution_views as ev  # noqa: E402
from agent_kv import page_cap, page_ledger  # noqa: E402
from agent_kv.exceptions import (  # noqa: E402
    PlatformModelsUnavailable,
    PlatformPagesExhausted,
)
from agent_kv.models import AgentKVJob, AgentKVKey, Funding  # noqa: E402
from agent_kv.page_cap import PagePolicy  # noqa: E402
from agent_kv.rate_limiter import SlotDecision  # noqa: E402
from agent_kv.tests._factories import kv_key  # noqa: E402

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_TRIAL = PlatformPagesExhausted.ALLOWANCE_EXHAUSTED
_PAID = PlatformPagesExhausted.LIMIT_REACHED

#: Three caller-owned adapter ids, by role.
_OWN = {
    "llm": "11111111-1111-1111-1111-111111111111",
    "lite_llm": "22222222-2222-2222-2222-222222222222",
    "x2text": "33333333-3333-3333-3333-333333333333",
}
_ROLE_TYPES = {"llm": "LLM", "lite_llm": "LLM", "x2text": "X2TEXT"}


def _policy(limit=100, code=_TRIAL, since=_EPOCH):
    return PagePolicy(limit=limit, since=since, code=code)


def _org():
    return Organization(id=7, organization_id="acme-slug")


@contextlib.contextmanager
def _counts(used=0, override=None):
    """`platform_pages_used` and `org_page_limit`, as `admit` reads them."""
    with (
        mock.patch.object(
            page_ledger, "platform_pages_used", return_value=used
        ) as m_used,
        mock.patch.object(page_cap, "org_page_limit", return_value=override) as m_limit,
    ):
        yield types.SimpleNamespace(used=m_used, limit=m_limit)


# ---------------------------------------------------------------------------
# admit
# ---------------------------------------------------------------------------
def test_own_funded_job_needs_no_policy():
    with _counts() as counts:
        assert page_cap.admit(_org(), 0, {}) is None

    counts.used.assert_not_called()
    counts.limit.assert_not_called()


def test_own_funded_job_never_calls_the_policy():
    policy = mock.Mock(side_effect=AssertionError("the policy was asked"))

    with _counts() as counts:
        page_cap.admit(_org(), 0, {"page_policy": policy})

    policy.assert_not_called()
    counts.used.assert_not_called()


@pytest.mark.parametrize("plugin", [{}, None, {"page_policy": None}])
def test_platform_job_without_policy_is_refused(plugin):
    with _counts() as counts, pytest.raises(PlatformModelsUnavailable) as refusal:
        page_cap.admit(_org(), 5, plugin)

    assert refusal.value.status_code == 503
    assert refusal.value.detail.code == "platform_models_unavailable"
    counts.used.assert_not_called()


def test_unconfigured_policy_is_refused():
    plugin = {"page_policy": lambda org: _policy(limit=None)}

    with _counts(), pytest.raises(PlatformModelsUnavailable) as refusal:
        page_cap.admit(_org(), 5, plugin)

    assert refusal.value.detail.code == "platform_models_unavailable"


def test_policy_raising_is_refused():
    def _broken(org):
        raise RuntimeError("subscription lookup failed")

    with _counts(), pytest.raises(PlatformModelsUnavailable) as refusal:
        page_cap.admit(_org(), 5, {"page_policy": _broken})

    assert refusal.value.detail.code == "platform_models_unavailable"
    assert isinstance(refusal.value.__cause__, RuntimeError)


def test_policy_returning_garbage_is_refused():
    with _counts(), pytest.raises(PlatformModelsUnavailable):
        page_cap.admit(_org(), 5, {"page_policy": lambda org: None})


def test_count_raising_is_refused():
    plugin = {"page_policy": lambda org: _policy()}

    with (
        _counts() as counts,
        pytest.raises(PlatformModelsUnavailable) as refusal,
    ):
        counts.used.side_effect = DatabaseError("connection reset")
        page_cap.admit(_org(), 5, plugin)

    assert refusal.value.detail.code == "platform_models_unavailable"
    assert isinstance(refusal.value.__cause__, DatabaseError)


def test_override_lookup_raising_is_refused():
    plugin = {"page_policy": lambda org: _policy()}

    with _counts() as counts, pytest.raises(PlatformModelsUnavailable):
        counts.limit.side_effect = DatabaseError("connection reset")
        page_cap.admit(_org(), 5, plugin)


def test_a_failed_check_is_logged_at_error_with_the_org_and_cause(caplog):
    def _broken(org):
        raise RuntimeError("subscription lookup failed")

    with (
        caplog.at_level(logging.ERROR, logger="agent_kv.page_cap"),
        _counts(),
        pytest.raises(PlatformModelsUnavailable),
    ):
        page_cap.admit(_org(), 5, {"page_policy": _broken})

    (record,) = (r for r in caplog.records if r.levelno == logging.ERROR)
    message = record.getMessage()
    assert "7" in message
    assert "subscription lookup failed" in message


def test_a_missing_policy_is_logged_at_error(caplog):
    with (
        caplog.at_level(logging.ERROR, logger="agent_kv.page_cap"),
        _counts(),
        pytest.raises(PlatformModelsUnavailable),
    ):
        page_cap.admit(_org(), 5, {})

    assert any(
        r.levelno == logging.ERROR and "7" in r.getMessage() for r in caplog.records
    )


def test_exhausted_raised_by_the_policy_is_not_swallowed():
    def _refuses(org):
        raise PlatformPagesExhausted("no", code=_PAID)

    with _counts(), pytest.raises(PlatformPagesExhausted) as refusal:
        page_cap.admit(_org(), 5, {"page_policy": _refuses})

    assert refusal.value.detail.code == _PAID


def test_admitted_under_limit():
    plugin = {"page_policy": lambda org: _policy(limit=100)}

    with _counts(used=90):
        assert page_cap.admit(_org(), 10, plugin) is None


def test_admitted_exactly_at_the_limit():
    plugin = {"page_policy": lambda org: _policy(limit=100)}

    with _counts(used=99):
        page_cap.admit(_org(), 1, plugin)


@pytest.mark.parametrize("code", [_TRIAL, _PAID])
def test_refused_over_limit(code):
    plugin = {"page_policy": lambda org: _policy(limit=100, code=code)}

    with _counts(used=95), pytest.raises(PlatformPagesExhausted) as refusal:
        page_cap.admit(_org(), 10, plugin)

    assert refusal.value.status_code == 402
    assert refusal.value.detail.code == code
    # The caller is told the numbers that applied.
    assert "100" in str(refusal.value.detail)


def test_a_zero_limit_admits_nothing():
    plugin = {"page_policy": lambda org: _policy(limit=0)}

    with _counts(used=0), pytest.raises(PlatformPagesExhausted):
        page_cap.admit(_org(), 1, plugin)


def test_override_row_replaces_policy_limit():
    plugin = {"page_policy": lambda org: _policy(limit=100)}

    with _counts(used=150, override=200):
        page_cap.admit(_org(), 10, plugin)


def test_override_row_can_lower_the_limit():
    plugin = {"page_policy": lambda org: _policy(limit=100)}

    with _counts(used=45, override=50), pytest.raises(PlatformPagesExhausted):
        page_cap.admit(_org(), 10, plugin)


def test_override_row_sets_a_limit_an_unconfigured_policy_lacks():
    plugin = {"page_policy": lambda org: _policy(limit=None)}

    with _counts(used=0, override=50):
        page_cap.admit(_org(), 10, plugin)


def test_override_row_without_a_policy_is_still_refused():
    # No policy, no `since`: there is nothing to count from.
    with _counts(override=5000), pytest.raises(PlatformModelsUnavailable):
        page_cap.admit(_org(), 10, {})


def test_the_policy_gets_the_organisation_and_the_count_its_start():
    since = datetime(2026, 12, 1, tzinfo=UTC)
    policy = mock.Mock(return_value=_policy(limit=100, since=since))
    org = _org()

    with _counts(used=0) as counts:
        page_cap.admit(org, 3, {"page_policy": policy})

    policy.assert_called_once_with(org)
    counts.used.assert_called_once_with(7, since)
    counts.limit.assert_called_once_with(7)


# ---------------------------------------------------------------------------
# org_lock
# ---------------------------------------------------------------------------
def test_org_lock_takes_the_two_key_advisory_lock():
    fake = mock.MagicMock(in_atomic_block=True)
    cursor = fake.cursor.return_value.__enter__.return_value

    with mock.patch.object(page_cap, "connection", fake):
        page_cap.org_lock(7)

    sql, params = cursor.execute.call_args.args
    assert sql == (
        "SELECT pg_advisory_xact_lock(hashtext('agent_kv_page_cap'), hashtext(%s))"
    )
    assert params == ["7"]


def test_org_lock_outside_a_transaction_is_refused():
    # Outside a transaction the xact lock is released as the statement ends:
    # a lock that silently protects nothing.
    fake = mock.MagicMock(in_atomic_block=False)

    with (
        mock.patch.object(page_cap, "connection", fake),
        pytest.raises(TransactionManagementError),
    ):
        page_cap.org_lock(7)

    fake.cursor.assert_not_called()


def test_org_lock_failing_is_refused_as_unavailable():
    fake = mock.MagicMock(in_atomic_block=True)
    cursor = fake.cursor.return_value.__enter__.return_value
    cursor.execute.side_effect = DatabaseError("lock timeout")

    with (
        mock.patch.object(page_cap, "connection", fake),
        pytest.raises(PlatformModelsUnavailable),
    ):
        page_cap.org_lock(7)


def test_the_exceptions_carry_their_status_and_codes():
    assert PlatformPagesExhausted.status_code == 402
    assert PlatformPagesExhausted.ALLOWANCE_EXHAUSTED == (
        "platform_page_allowance_exhausted"
    )
    assert PlatformPagesExhausted.LIMIT_REACHED == "platform_page_limit_reached"
    assert PlatformModelsUnavailable.status_code == 503
    assert PlatformModelsUnavailable.default_code == "platform_models_unavailable"


def test_page_policy_is_frozen():
    policy = _policy()
    with pytest.raises(AttributeError):
        policy.limit = 5


# ---------------------------------------------------------------------------
# The submit view
# ---------------------------------------------------------------------------
_KV_KEYS = {"total": {"description": "Grand total"}}
_TABLE_KEYS = {"target_table": "Rent roll"}


def _plugin(policy=None):
    gate = mock.Mock()
    gate.check.return_value = None
    plugin = {"module": object(), "service_class": lambda: gate}
    if policy is not None:
        plugin["page_policy"] = lambda organization: policy
    return plugin


def _kv(adapters=None):
    return {"name": "kv", "keys": _KV_KEYS, "adapters": adapters or {}, "options": {}}


def _table(adapters=None):
    return {
        "name": "table",
        "keys": _TABLE_KEYS,
        "adapters": dict(adapters or _OWN),
        "options": {},
    }


def _validated(entries, n_files):
    return {
        "files": [SimpleUploadedFile(f"doc{i}.pdf", b"%PDF") for i in range(n_files)],
        "extractors": entries,
        "page_start": 1,
        "page_end": None,
        "extraction_priority": "text",
        "timeout": 0,
        "tags": [],
        "custom_data": None,
        "webhook_url": "",
        "hitl_queue_name": "",
        "hitl_rules": None,
        "hitl_packet_id": "",
    }


def _stamp_created_at(job, *args, **kwargs):
    if job.created_at is None:
        job.created_at = timezone.now()


def _lookup(adapter_id, organization_id):
    """Every id in `_OWN` is this org's adapter of the right type."""
    role = next((r for r, a in _OWN.items() if a == str(adapter_id)), None)
    if role is None or organization_id != kv_key().organization_id:
        return None
    return mock.Mock(
        id=str(adapter_id),
        adapter_type=_ROLE_TYPES[role],
        is_usable=True,
        is_available=True,
    )


@pytest.fixture
def rig():
    """Everything a submit touches outside the view, as a namespace of mocks.

    The page policy is permissive by default (a limit nothing here reaches) and
    the count is 0, so a test changes only the one thing it is about. The
    advisory lock, the count and the transaction are mocks: their real
    behaviour is `test_page_cap_db.py`'s subject.
    """
    with contextlib.ExitStack() as stack:

        def patch(target, name, **kwargs):
            return stack.enter_context(mock.patch.object(target, name, **kwargs))

        r = types.SimpleNamespace(friction_less=set(), order=[])
        r.keys = patch(AgentKVKey, "objects")
        r.keys.get.return_value = kv_key()
        r.plugin = patch(ev, "get_plugin", return_value=_plugin(_policy(limit=10**9)))
        patch(ev, "check_key_rate", return_value=True)
        r.serializer = patch(ev, "SubmitSerializer")
        r.limiter = patch(ev, "AgentKVConcurrencyLimiter")
        r.limiter.acquire_slot.return_value = SlotDecision(acquired=True)
        r.stage = patch(ev, "stage_input", return_value="org/1/agent_kv/j/input.pdf")
        r.delete = patch(ev, "delete_job_files", return_value=["input_ref"])
        r.save = patch(AgentKVJob, "save", autospec=True)
        r.save.side_effect = lambda job, *a, **k: (
            r.order.append("save"),
            _stamp_created_at(job),
        )
        r.terminal = patch(AgentKVJob, "mark_terminal", return_value=True)
        r.refresh = patch(AgentKVJob, "refresh_from_db")
        r.dispatch = patch(ev, "dispatch_job")
        r.dispatch.side_effect = lambda *a, **k: r.order.append("dispatch") or True
        r.child = patch(ev.multi, "dispatch_child")
        r.child.side_effect = lambda *a, **k: r.order.append("dispatch") or True
        patch(ev, "promote_after_release")
        patch(ev, "_lookup_adapter", side_effect=_lookup)
        r.free_trial = patch(
            ev,
            "free_trial_adapter_ids",
            side_effect=lambda adapters, org_id: {
                a for a in adapters.values() if a in r.friction_less
            },
        )
        r.txn = patch(ev, "transaction")
        r.txn.atomic.return_value.__enter__.side_effect = lambda *a: r.order.append(
            "begin"
        )
        r.txn.atomic.return_value.__exit__.side_effect = lambda *a: r.order.append("end")
        r.lock = patch(page_cap, "org_lock")
        r.lock.side_effect = lambda org_id: r.order.append("lock")
        r.used = patch(page_ledger, "platform_pages_used", return_value=0)
        r.override = patch(page_cap, "org_page_limit", return_value=None)
        stack.enter_context(
            override_settings(
                AGENT_KV_KV_EXTRACTOR_ENABLED=True,
                AGENT_KV_PLATFORM_MODELS_ENABLED=True,
            )
        )
        yield r


def _submit(r, entries, *, n_files=1, pages_total=3, uploads_field="file"):
    instance = r.serializer.return_value
    instance.is_valid.return_value = True
    instance.validated_data = _validated(entries, n_files)
    instance.uploads_field = uploads_field
    instance.file_specs = [
        {"upload": f, "url": None, "pages_total": pages_total, "pages_selected": 1}
        for f in instance.validated_data["files"]
    ]
    req = APIRequestFactory().post("/api/v1/agentic-extract/", {}, format="multipart")
    req.META["HTTP_AUTHORIZATION"] = "Bearer 123e4567-e89b-12d3-a456-426614174001"
    return ev.SubmitView.as_view()(req)


def _error(resp) -> dict:
    assert len(resp.data["errors"]) == 1
    return resp.data["errors"][0]


def _saved(r):
    return [c.args[0] for c in r.save.call_args_list]


def test_submit_refused_first_file_is_typed_402(rig):
    rig.plugin.return_value = _plugin(_policy(limit=10, code=_TRIAL))
    rig.used.return_value = 10

    resp = _submit(rig, [_kv()])

    assert resp.status_code == 402, resp.data
    assert _error(resp)["code"] == "platform_page_allowance_exhausted"
    # No row, nothing dispatched, the slot back and the staged input removed.
    assert not rig.save.called
    assert not rig.dispatch.called
    slot_id = rig.limiter.acquire_slot.call_args.args[1]
    rig.limiter.release.assert_called_once_with("1", slot_id)
    assert rig.delete.call_count == 1
    assert not rig.terminal.called


def test_refusal_in_a_batch_of_one_is_still_typed(rig):
    # The `files` form with nothing accepted yet answers as a single submit
    # does: the typed refusal, not a batch body of failures.
    rig.plugin.return_value = _plugin(_policy(limit=10, code=_PAID))
    rig.used.return_value = 10

    resp = _submit(rig, [_kv()], uploads_field="files")

    assert resp.status_code == 402
    assert _error(resp)["code"] == "platform_page_limit_reached"


def test_batch_refusal_midway_has_per_item_code(rig):
    rig.plugin.return_value = _plugin(_policy(limit=10, code=_TRIAL))
    # The second file's count sees the first file's reservation.
    rig.used.side_effect = [0, 8]

    resp = _submit(rig, [_kv()], n_files=2, uploads_field="files")

    assert resp.status_code == 202, resp.data
    assert resp.data["accepted"] == 1
    first, second = resp.data["jobs"]
    assert first["error"] is None
    assert first["code"] is None
    assert second["error"]
    assert second["code"] == "platform_page_allowance_exhausted"
    assert second["status"] == "failed"
    # File 1's row only; file 2's slot handed back.
    assert len(_saved(rig)) == 1
    assert rig.dispatch.call_count == 1
    rig.limiter.release.assert_called_once_with("1", second["job_id"])


def test_every_batch_item_has_a_code_key(rig):
    resp = _submit(rig, [_kv()], n_files=2, uploads_field="files")

    assert resp.status_code == 202
    assert all("code" in j and j["code"] is None for j in resp.data["jobs"])


def test_cap_failure_releases_the_slot(rig):
    with mock.patch.object(
        page_cap, "admit", side_effect=PlatformModelsUnavailable()
    ) as m_admit:
        resp = _submit(rig, [_kv()])

    assert m_admit.called
    assert resp.status_code == 503, resp.data
    assert _error(resp)["code"] == "platform_models_unavailable"
    assert not rig.save.called
    slot_id = rig.limiter.acquire_slot.call_args.args[1]
    rig.limiter.release.assert_called_once_with("1", slot_id)
    assert rig.delete.call_count == 1


def test_no_policy_on_the_deployment_refuses_a_platform_submit(rig):
    rig.plugin.return_value = _plugin(policy=None)

    resp = _submit(rig, [_kv()])

    assert resp.status_code == 503
    assert _error(resp)["code"] == "platform_models_unavailable"
    assert not rig.save.called
    assert rig.limiter.release.call_count == 1


def test_a_count_failure_in_the_view_is_503_and_releases(rig):
    rig.used.side_effect = DatabaseError("connection reset")

    resp = _submit(rig, [_kv()])

    assert resp.status_code == 503
    assert _error(resp)["code"] == "platform_models_unavailable"
    assert not rig.save.called
    assert rig.limiter.release.call_count == 1


def test_job_row_records_funding(rig):
    resp = _submit(rig, [_kv()])

    assert resp.status_code == 202, resp.data
    (job,) = _saved(rig)
    assert job.llm_funding == Funding.PLATFORM == "platform"
    assert job.ocr_funding == Funding.PLATFORM == "platform"


def test_the_lock_count_and_save_share_one_transaction_and_dispatch_follows(rig):
    resp = _submit(rig, [_kv()])

    assert resp.status_code == 202
    assert rig.order == ["begin", "lock", "save", "end", "dispatch"]
    rig.lock.assert_called_once_with(1)
    rig.used.assert_called_once()


@pytest.mark.parametrize("extractor", ["table", "kv"])
def test_three_id_caller_unchanged(rig, extractor):
    # A deployment with no page policy at all: own models and own OCR never
    # need one.
    rig.plugin.return_value = _plugin(policy=None)
    entry = _table(_OWN) if extractor == "table" else _kv(dict(_OWN))

    with mock.patch.object(page_cap, "admit", wraps=page_cap.admit) as m_admit:
        resp = _submit(rig, [entry])

    assert resp.status_code == 202, resp.data
    (job,) = _saved(rig)
    assert job.llm_funding == Funding.OWN
    assert job.ocr_funding == Funding.OWN
    assert rig.dispatch.call_count == 1
    # Today's path: no lock, no transaction, no count, no policy.
    assert not m_admit.called
    assert not rig.lock.called
    assert not rig.txn.atomic.called
    assert not rig.used.called
    assert not rig.override.called
    assert rig.order == ["save", "dispatch"]
    # The one query an own-funded submit gains, to learn it is own-funded.
    rig.free_trial.assert_called_once()


def test_own_llm_with_platform_ocr_is_capped(rig):
    with mock.patch.object(page_cap, "admit") as m_admit:
        resp = _submit(rig, [_kv({"llm": _OWN["llm"]})], pages_total=7)

    assert resp.status_code == 202, resp.data
    m_admit.assert_called_once()
    org, pages, plugin = m_admit.call_args.args
    assert org is rig.keys.get.return_value.organization
    assert pages == 7
    assert plugin is rig.plugin.return_value
    (job,) = _saved(rig)
    assert job.llm_funding == Funding.OWN
    assert job.ocr_funding == Funding.PLATFORM


def test_a_free_trial_adapter_is_capped(rig):
    rig.friction_less = {_OWN["x2text"]}

    with mock.patch.object(page_cap, "admit") as m_admit:
        resp = _submit(rig, [_table(_OWN)], pages_total=4)

    assert resp.status_code == 202, resp.data
    assert m_admit.call_args.args[1] == 4
    (job,) = _saved(rig)
    assert job.llm_funding == Funding.OWN
    assert job.ocr_funding == Funding.FREE_TRIAL
    rig.free_trial.assert_called_once_with(_OWN, 1)


def test_a_document_without_a_page_count_reserves_one_page(rig):
    with mock.patch.object(page_cap, "admit") as m_admit:
        resp = _submit(rig, [_kv()], pages_total=None)

    assert resp.status_code == 202, resp.data
    assert m_admit.call_args.args[1] == 1


def test_a_queued_platform_submit_is_checked_too(rig):
    # A queued row counts as in flight the moment it is saved, so it is
    # admitted before that save exactly as a dispatched one is.
    rig.limiter.acquire_slot.return_value = SlotDecision(
        acquired=False, limit_type="organization", limit=5
    )
    rig.plugin.return_value = _plugin(_policy(limit=10))
    rig.used.return_value = 10

    with (
        mock.patch.object(ev, "queue_has_room", return_value=(True, 35)),
        mock.patch.object(ev, "queued_ahead_of", return_value=0),
    ):
        resp = _submit(rig, [_kv()])

    assert resp.status_code == 402
    assert not rig.save.called
    # The cleanup every pre-save failure gets, queued or not.
    assert rig.limiter.release.call_count == 1


def test_multi_submit_reserves_per_platform_child(rig):
    # `kv` on platform ids, `table` on its own models and own OCR: one child is
    # platform-funded, so the document is reserved once.
    with mock.patch.object(page_cap, "admit") as m_admit:
        resp = _submit(rig, [_kv(), _table(_OWN)], pages_total=4)

    assert resp.status_code == 202, resp.data
    m_admit.assert_called_once()
    assert m_admit.call_args.args[1] == 4
    saved = {j.extractor: j for j in _saved(rig)}
    assert (saved["kv"].llm_funding, saved["kv"].ocr_funding) == (
        Funding.PLATFORM,
        Funding.PLATFORM,
    )
    assert (saved["table"].llm_funding, saved["table"].ocr_funding) == (
        Funding.OWN,
        Funding.OWN,
    )
    # The parent row and both children are saved after the admission, inside
    # the one transaction; the leader's dispatch comes after it.
    assert rig.order == ["begin", "lock", "save", "save", "save", "end", "dispatch"]


def test_multi_submit_with_both_children_platform_funded_reserves_twice(rig):
    rig.friction_less = {_OWN["llm"]}

    with mock.patch.object(page_cap, "admit") as m_admit:
        resp = _submit(rig, [_kv(), _table(_OWN)], pages_total=4)

    assert resp.status_code == 202, resp.data
    m_admit.assert_called_once()
    assert m_admit.call_args.args[1] == 8
    saved = {j.extractor: j for j in _saved(rig)}
    assert saved["table"].llm_funding == Funding.FREE_TRIAL


def test_multi_submit_on_own_adapters_is_unchanged(rig):
    rig.plugin.return_value = _plugin(policy=None)

    with mock.patch.object(page_cap, "admit", wraps=page_cap.admit) as m_admit:
        resp = _submit(rig, [_kv(dict(_OWN)), _table(_OWN)])

    assert resp.status_code == 202, resp.data
    assert not m_admit.called
    assert not rig.lock.called
    assert not rig.used.called
    # The multi path always saved its rows in one transaction; that is unchanged.
    assert rig.order == ["begin", "save", "save", "save", "end", "dispatch"]


def test_multi_submit_refused_saves_nothing_and_releases_the_leader(rig):
    rig.plugin.return_value = _plugin(_policy(limit=5, code=_PAID))

    resp = _submit(rig, [_kv(), _table(_OWN)], pages_total=6)

    assert resp.status_code == 402, resp.data
    assert _error(resp)["code"] == "platform_page_limit_reached"
    assert not rig.save.called
    assert not rig.child.called
    leader_id = rig.limiter.acquire_slot.call_args.args[1]
    rig.limiter.release.assert_called_once_with("1", leader_id)
    # Each child's staged copy is removed.
    assert rig.delete.call_count == 2


def test_multi_submit_check_failure_is_503(rig):
    rig.plugin.return_value = _plugin(policy=None)

    resp = _submit(rig, [_kv(), _table(_OWN)])

    assert resp.status_code == 503
    assert _error(resp)["code"] == "platform_models_unavailable"
    assert not rig.save.called
    assert rig.limiter.release.call_count == 1
