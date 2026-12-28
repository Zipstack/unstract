"""E2E: the Agent-KV product API against a real running platform.

This lane needs the cloud ``agentic_kv`` executor plugin (docs/agent-kv-api.md
§11) -- an OSS-only deployment 501s every submit, so it is NOT part of a plain
OSS e2e sweep. The whole module skips unless both:

- ``UNSTRACT_BACKEND_URL`` is set (the usual e2e platform-URL gate every
  other lane in this tree relies on), AND
- ``AGENT_KV_E2E=1`` is set explicitly -- so this lane never runs by
  accident just because a platform happens to be up; it must be opted into
  for a run that actually ships the plugin.

A second gate (the ``require_adapters`` fixture) applies to every scenario
whose submit must be ACCEPTED. `table` submits now name the caller's own
``llm`` / ``lite_llm`` / ``x2text`` platform adapters, and the API validates
each id against the Bearer key's organization and its adapter type -- so
without ``AGENT_KV_E2E_LLM_ADAPTER`` / ``_LITE_LLM_ADAPTER`` /
``_X2TEXT_ADAPTER`` every submit is a 400 before dispatch. Scenarios that
expect a rejection BEFORE that gate (a bad key, the rate limiter, an absent
``extractors``) do not take it.

There is no third gate for "can a job actually reach COMPLETED". There used to
be (``require_llm``, on ``AGENT_KV_LLM_API_KEY`` or
``UNSTRACT_LLM_MOCK_RESPONSE``), and on the table path it was wrong: the LLM
credential lives on the ADAPTER now, not in the executor's environment, so a
correctly configured lane with adapters and no exported key SKIPPED the only
two scenarios that poll a job through to a genuine COMPLETED result -- the most
valuable assertions in the file. ``require_adapters`` is the whole gate:
configuring adapter ids is what declares this lane can run real extraction, and
(unless the adapters point at a mock) that it will spend real provider money.

One scenario needs the opposite -- a job that dispatches and then FAILS inside
the engine -- and takes ``bad_llm_adapter``, the id of an adapter deliberately
carrying an invalid credential. That also moved: it was gated on
``AGENT_KV_E2E_BAD_KEY_JOB=1`` plus an invalid ``AGENT_KV_LLM_API_KEY``, a
variable this path does not read, so an operator who set the stack up exactly
as documented got a job that ran on the valid adapter and reached
``completed``.

Values extracted under ``UNSTRACT_LLM_MOCK_RESPONSE`` are whatever the mock
config returns, not real answers -- assertions here deliberately check
*structure* (the requested keys are present) rather than field values, for
both the mock and a real-key run, to keep this lane's outcome independent of
model behavior.

Test order matters: the concurrency scenario is deliberately defined LAST
(see its own docstring) and ``tests/groups.yaml``'s ``e2e-agent-kv`` entry
pins ``parallel: false`` for the same reason -- see that scenario for why.

**A third, operator-driven gate: ``AGENT_KV_E2E_BAD_LLM_ADAPTER``.** One
scenario here (``test_a_bad_adapter_credential_ends_failed``) needs a
*dispatched* job to end FAILED, which no request-time check can produce -- the
only deterministic way there is a credential the executor's LLM calls cannot
use. That is a platform-side arrangement, not something a test can mint, so
the scenario skips unless an operator exports the id of an LLM adapter in the
key's organization carrying a deliberately invalid provider credential::

    AGENT_KV_E2E=1 \
      AGENT_KV_E2E_LLM_ADAPTER=... \
      AGENT_KV_E2E_LITE_LLM_ADAPTER=... \
      AGENT_KV_E2E_X2TEXT_ADAPTER=... \
      AGENT_KV_E2E_BAD_LLM_ADAPTER=... \
      pytest tests/e2e/agent_kv -k bad_adapter_credential

Unlike the arrangement this replaces, it needs no special stack and can run
alongside every other scenario: the bad credential is swapped in for the
``llm`` ROLE on that one submit, so the other two roles stay valid and the rest
of the module still completes normally.

It replaces ``AGENT_KV_E2E_BAD_KEY_JOB=1`` plus an invalid
``AGENT_KV_LLM_API_KEY``, which stopped working when the table path moved onto
caller-supplied adapters -- that variable is not read on this path at all, so
an operator following those instructions got a job that ran on the VALID
adapter credential, reached ``completed``, and failed the test's own
``status == "failed"`` assertion. The old selector ``-k bad_llm_key`` also no
longer matches anything.

What it asserts is the *shape* of the failure, not its text: the job reaches
``failed`` and the ``error`` the customer sees is user-safe -- no filesystem
paths, no ``Permission denied``, no provider response body (spec Sec 8's
``"<stage> failed: <class>"`` contract).
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import time

import pytest
import requests

from tests.e2e.agent_kv.conftest import (
    INVOICE_PDF,
    INVOICE_XLSX,
    RENT_ROLL_PDF,
    AgentKVAuth,
    cancel,
    delete,
    e2e_adapters,
    missing_adapter_env,
    poll,
    result,
    submit,
    submit_raw,
    table_keys,
    table_result_body,
    table_stages,
)

if not (os.environ.get("UNSTRACT_BACKEND_URL") and os.environ.get("AGENT_KV_E2E") == "1"):
    pytest.skip(
        "agent-kv e2e lane needs UNSTRACT_BACKEND_URL and AGENT_KV_E2E=1 "
        "(this lane requires the cloud agentic_kv executor plugin -- see "
        "docs/agent-kv-api.md §11)",
        allow_module_level=True,
    )

pytestmark = [pytest.mark.e2e]

_INVOICE_BYTES = INVOICE_PDF.read_bytes()
_RENT_ROLL_BYTES = RENT_ROLL_PDF.read_bytes()

# Bounded wait for the org's concurrency slots to free up again. Used by the
# cancel scenario (a cancelled job must not leak its slot) and by the
# concurrency scenario's own cleanup.
_SLOT_DRAIN_TIMEOUT_S = 120
_SLOT_DRAIN_POLL_INTERVAL_S = 3


def _validation_error_attrs(body: object) -> set[str]:
    """The field names a 400 body blames, across BOTH error envelopes.

    This lane runs against whichever deployment is up, and the two differ:

    - OSS DRF default -- ``{"file": ["Unreadable PDF"]}``: the field names are
      the top-level keys.
    - Cloud (``drf-standardized-errors``) --
      ``{"type": "validation_error", "errors": [{"code": "invalid",
      "detail": "Unreadable PDF", "attr": "file"}]}``: the field names are the
      ``attr`` of each entry under ``errors``.

    Returns an empty set for anything that is neither shape, so a caller's
    ``assert "file" in _validation_error_attrs(body), body`` fails loudly with
    the real body rather than raising a ``KeyError``/``TypeError``.
    """
    if not isinstance(body, dict):
        return set()
    errors = body.get("errors")
    if isinstance(errors, list):
        return {
            entry["attr"]
            for entry in errors
            if isinstance(entry, dict) and isinstance(entry.get("attr"), str)
        }
    return {key for key in body if isinstance(key, str)}


def _cheap_submit(auth: AgentKVAuth) -> requests.Response:
    """One raw submit with QA and challenge off -- the cheapest job this API
    will accept, used purely to occupy/probe a concurrency slot.
    """
    return submit_raw(
        auth,
        _RENT_ROLL_BYTES,
        "rent_roll.pdf",
        table_keys(),
    )


def _drain_until_slot_free(
    auth: AgentKVAuth, timeout_s: float = _SLOT_DRAIN_TIMEOUT_S
) -> bool:
    """Probe with cheap submits until one is ACCEPTED (proof a slot is free)
    or the bounded wait runs out. Any accepted probe is cancelled again so it
    doesn't hold the slot it just proved was available.

    Returns True if a probe was accepted, False if the window expired or the
    probes stopped being answerable. Never raises -- callers decide whether a
    False is an assertion failure (the cancel scenario) or merely a
    best-effort cleanup giving up (the concurrency scenario).
    """
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            probe = _cheap_submit(auth)
        except Exception:  # noqa: BLE001 - probing only
            return False
        if probe.status_code == 202:
            try:
                cancel(auth, probe.json()["job_id"])
            except Exception:  # noqa: BLE001 - cleanup only
                pass
            return True
        time.sleep(_SLOT_DRAIN_POLL_INTERVAL_S)
    return False


@pytest.fixture
def require_adapters() -> None:
    """Skip a scenario that needs a submit to be ACCEPTED (202).

    `table` submits must name the caller's own `llm` / `lite_llm` / `x2text`
    platform adapters, and the API validates each id against the Bearer key's
    organization and against its adapter type. Those are rows in the deployed
    stack's database carrying real provider credentials -- an e2e client cannot
    create them, so the ids come from the environment.

    Without them every submit is a 400 before dispatch, so this gate turns an
    unconfigured lane into an explicit skip rather than a wall of confusing
    failures. Scenarios that expect a rejection BEFORE the adapter gate -- a
    bad key (403), the rate limiter (429), an absent `extractors` field --
    deliberately do not take this fixture.

    This replaces what `AGENT_KV_LLM_API_KEY` used to provide for the table
    path: the credentials now live on the adapters, not in the executor's
    environment.
    """
    missing = missing_adapter_env()
    if missing:
        pytest.skip(
            "needs the caller's platform adapters so a submit can be accepted; "
            f"unset: {', '.join(missing)}. Create an LLM adapter, a cheaper "
            "LLM adapter and an LLMWhisperer X2TEXT adapter in the target org "
            "and export their ids."
        )


@pytest.fixture
def bad_llm_adapter() -> str:
    """An adapter id whose provider credential is deliberately INVALID.

    Replaces the old `AGENT_KV_E2E_BAD_KEY_JOB=1` + invalid
    `AGENT_KV_LLM_API_KEY` arrangement, which stopped working when the table
    path moved onto caller-supplied adapters: that env var is not read on this
    path at all, so the scenario it gated could no longer be produced. A test
    that declared a precondition the stack could not satisfy -- and then ran
    against a VALID credential, reaching `completed` and failing its own
    `status == "failed"` assertion.

    The credential now lives on an adapter row, so the trigger has to as well.
    Create one LLM adapter with a junk API key in the target org and export its
    id; nothing else about the lane changes.
    """
    adapter_id = os.environ.get("AGENT_KV_E2E_BAD_LLM_ADAPTER")
    if not adapter_id:
        pytest.skip(
            "needs AGENT_KV_E2E_BAD_LLM_ADAPTER: the id of an LLM adapter in "
            "this key's organization carrying a deliberately INVALID provider "
            "credential, so a job dispatches and then fails inside the engine"
        )
    return adapter_id


# ---------------------------------------------------------------------------
# 1. Auth
# ---------------------------------------------------------------------------


def test_submit_without_key_is_403(agent_kv_key: AgentKVAuth) -> None:
    resp = requests.post(
        agent_kv_key.exec_url,
        files={"file": ("invoice.pdf", _INVOICE_BYTES, "application/pdf")},
        data={"keys": '{"total": {"description": "Grand total"}}'},
        timeout=30,
    )
    assert resp.status_code == 403, resp.text


# ---------------------------------------------------------------------------
# 2. Validate
# ---------------------------------------------------------------------------


def test_table_extractor_happy_path(
    require_adapters: None, agent_kv_key: AgentKVAuth
) -> None:
    """A `table` entry runs the table engine and files its result under `table`.

    Before the job row recorded its extractor, every response keyed by the
    hardcoded `kv` name -- a table job's output would have been filed under the
    wrong extractor, which no unit test on either side would have caught.
    """
    job_id, status_url = submit(
        agent_kv_key,
        _RENT_ROLL_BYTES,
        "rent_roll.pdf",
        table_keys(),
        extractor="table",
    )
    assert status_url.endswith(job_id), status_url

    status_doc = poll(agent_kv_key, job_id, timeout_s=600)
    assert status_doc["status"] == "completed", status_doc
    # Keyed by the extractor that ran, and by that one only.
    assert set(status_doc["extractors"]) == {"table"}, status_doc

    # R7: the stage is recorded AND visible. StageReportView persists whatever
    # name the executor sends, so a KV-only stage-name filter would leave this
    # list empty while the job still completed.
    stages = {s["name"]: s for s in table_stages(status_doc)}
    assert "table_extraction" in stages, table_stages(status_doc)
    assert stages["table_extraction"]["status"] == "done", stages

    resp = result(agent_kv_key, job_id)
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["success"] is True, payload
    assert payload["status"] == "completed", payload

    body = table_result_body(resp)
    # Structure, not values: this lane runs under a mock LLM as well as a real
    # key, so field values are not assertable (see the module docstring).
    assert isinstance(body["tables"], list), body
    assert "page_count" in body, body
    assert "row_count" in body, body

    assert set(payload["usage_summary"]["by_extractor"]) == {"table"}, payload

    # Re-readable until TTL (D11), same contract as the kv path.
    again = result(agent_kv_key, job_id)
    assert again.status_code == 200, again.text
    assert again.json() == payload, "result must be stable on re-read"


def test_table_entry_without_a_target_table_is_400(agent_kv_key: AgentKVAuth) -> None:
    """Rejected at submit, before any paid work -- `target_table` is the
    engine's one required extraction parameter.
    """
    resp = submit_raw(
        agent_kv_key, _RENT_ROLL_BYTES, "rent_roll.pdf", {}, extractor="table"
    )
    assert resp.status_code == 400, resp.text
    assert "target_table" in resp.text, resp.text


def test_a_kv_option_on_a_table_entry_is_400(agent_kv_key: AgentKVAuth) -> None:
    """Per-extractor options exist so an option aimed at the wrong extractor
    cannot be silently dropped and change what the caller is billed for.
    """
    resp = submit_raw(
        agent_kv_key,
        _RENT_ROLL_BYTES,
        "rent_roll.pdf",
        table_keys(),
        extractor="table",
        qa=True,
    )
    assert resp.status_code == 400, resp.text
    assert "qa" in resp.text, resp.text


def test_an_unknown_extractor_is_400(agent_kv_key: AgentKVAuth) -> None:
    resp = submit_raw(
        agent_kv_key,
        _RENT_ROLL_BYTES,
        "rent_roll.pdf",
        table_keys(),
        extractor="nonexistent",
    )
    assert resp.status_code == 400, resp.text


# ---------------------------------------------------------------------------
# 4. Failure body (submit-time rejection)
# ---------------------------------------------------------------------------


def test_submit_unreadable_pdf_is_400(
    require_adapters: None, agent_kv_key: AgentKVAuth
) -> None:
    """A ``.pdf``-named file that isn't a real PDF is rejected before dispatch.

    Takes ``require_adapters`` even though it asserts a REJECTION. The claim
    that "scenarios expecting a rejection before the adapter gate keep working
    unchanged" holds only for the three raised inside ``validate_extractors``;
    this rejection comes from ``SubmitSerializer.validate()``, and DRF raises
    field-level errors from ``to_internal_value`` BEFORE ``validate()`` runs --
    with ``_validated_adapter_shape`` called from the field validator. So with
    the adapter vars unset (the documented default) the status assert still
    passed on a 400 and the attr assert then FAILED, blaming ``extractors``
    instead of ``file``. Red, not skipped.

    This is the submit-serializer's own page-count check
    (``pdfplumber.open()`` raising -> ``{"file": "Unreadable PDF"}``), which
    is deterministic and needs no LLM/engine work to reach. The executor's
    own FAILED-terminal path (a job that *dispatches* successfully but the
    engine later fails) has no deterministic trigger reachable without a
    real key/schema combination that's guaranteed to fail -- that path is
    covered by the unit suites instead (e.g.
    ``backend/agent_kv/tests/test_job_views.py``,
    ``backend/agent_kv/tests/test_dispatch.py``).
    """
    # The header gets it past the content-type check, so pdfplumber refuses it.
    garbage = b"%PDF-1.4\n" + b"this is not a pdf file, just garbage bytes" * 20
    resp = submit_raw(agent_kv_key, garbage, "garbage.pdf", table_keys())
    assert resp.status_code == 400, (
        f"expected 400 (a 501 here means the agent-kv engine plugin isn't "
        f"installed on this deployment): {resp.text}"
    )
    body = resp.json()
    assert "file" in _validation_error_attrs(body), body


# ---------------------------------------------------------------------------
# 5. Cancel
# ---------------------------------------------------------------------------


def test_cancel_mid_run(require_adapters: None, agent_kv_key: AgentKVAuth) -> None:
    job_id, _ = submit(
        agent_kv_key,
        _RENT_ROLL_BYTES,
        "rent_roll.pdf",
        table_keys(),
    )
    cancel_resp = cancel(agent_kv_key, job_id)
    # Either cancel won the race (200) or the job was already terminal by the
    # time it landed (409) -- both are correct per docs §7; either way the
    # status endpoint must agree with what cancel just reported.
    assert cancel_resp.status_code in (200, 409), cancel_resp.text
    cancel_body = cancel_resp.json()

    status_resp = requests.get(
        agent_kv_key.job_url(job_id), headers=agent_kv_key.headers, timeout=30
    )
    assert status_resp.status_code == 200, status_resp.text
    final_status = status_resp.json()["status"]  # lowercased, per docs §4

    if cancel_resp.status_code == 200:
        assert cancel_body == {"status": "cancelled"}, cancel_body
        assert final_status == "cancelled", status_resp.json()
    else:
        # Lowercased, like every other status field in this API. The docs and
        # this assertion both used to claim the 409 body carried the RAW
        # uppercase enum -- it does not: `JobCancelView` returns
        # `job.status.lower()`, and the unit test the docs cited as proof
        # (`test_cancel_on_completed_is_409_and_result_untouched`) asserts
        # `{"status": "completed"}`. This lane had never run, so the wrong
        # assertion was never executed. (2.6 in the branch review.)
        assert cancel_body["status"] == final_status, (cancel_body, final_status)


def test_cancelled_job_does_not_leak_its_concurrency_slot(
    require_adapters: None,
    agent_kv_key: AgentKVAuth,
) -> None:
    """A cancelled job must give its concurrency slot back.

    ``JobCancelView`` marks the job ``CANCELLED`` directly and never touches
    ``AgentKVConcurrencyLimiter``; the slot is released by the job's own
    *finalize* call, in a ``finally`` (docs/agent-kv-api.md §11a). So the
    release is asynchronous -- it lands whenever the executor that picked the
    job up notices the cancellation and calls back -- which is exactly the
    kind of path where a leak hides: nothing in the cancel request itself
    would fail if the release were dropped, and the only other backstop is
    the limiter's 6-hour slot TTL.

    This is a bounded probe, not a saturation test: it proves the limiter is
    still handing out slots after a cancel (i.e. a cancel cannot wedge it),
    and it reuses the same drain helper the concurrency scenario ends with.
    It deliberately does NOT saturate the org first -- doing so here would
    make every scenario defined after it flaky, which is why the one
    saturating scenario in this module is defined last. The saturated form of
    this check is that last scenario's own drain.
    """
    job_id, _ = submit(
        agent_kv_key,
        _RENT_ROLL_BYTES,
        "rent_roll.pdf",
        table_keys(),
    )
    cancel_resp = cancel(agent_kv_key, job_id)
    assert cancel_resp.status_code in (200, 409), cancel_resp.text

    assert _drain_until_slot_free(agent_kv_key), (
        f"no submit was accepted within {_SLOT_DRAIN_TIMEOUT_S}s of cancelling "
        f"job {job_id}; the limiter is refusing new work, which means a slot "
        f"was leaked rather than released by finalize"
    )


# ---------------------------------------------------------------------------
# 6. Delete
# ---------------------------------------------------------------------------


def test_delete_completed_job_then_result_404(
    require_adapters: None, agent_kv_key: AgentKVAuth
) -> None:
    job_id, _ = submit(
        agent_kv_key,
        _RENT_ROLL_BYTES,
        "rent_roll.pdf",
        table_keys(),
    )
    status_doc = poll(agent_kv_key, job_id, timeout_s=600)
    assert status_doc["status"] == "completed", status_doc

    del_resp = delete(agent_kv_key, job_id)
    assert del_resp.status_code == 204, del_resp.text

    after = result(agent_kv_key, job_id)
    assert after.status_code == 404, after.text


# ---------------------------------------------------------------------------
# 7. Page cap
# ---------------------------------------------------------------------------


def test_page_cap_rejects_oversized_document(
    require_adapters: None, agent_kv_key: AgentKVAuth
) -> None:
    """The page cap refuses an oversized document at submit.

    Takes ``require_adapters`` even though it asserts a REJECTION. The claim
    that "scenarios expecting a rejection before the adapter gate keep working
    unchanged" holds only for the three raised inside ``validate_extractors``;
    this rejection comes from ``SubmitSerializer.validate()``, and DRF raises
    field-level errors from ``to_internal_value`` BEFORE ``validate()`` runs --
    with ``_validated_adapter_shape`` called from the field validator. So with
    the adapter vars unset (the documented default) the status assert still
    passed on a 400 and the attr assert then FAILED, blaming ``extractors``
    instead of ``file``. Red, not skipped.

    Same defect as ``test_submit_unreadable_pdf_is_400``, but masked: the
    ``AGENT_KV_MAX_PAGES`` skip below usually fires first, so it would only
    have gone red on a lane that configured the cap.
    """
    fixture_pages = 2  # fixtures/rent_roll.pdf, the document submitted below
    cap_raw = os.environ.get("AGENT_KV_MAX_PAGES")
    # The serializer refuses `pages_total > cap`, so a cap EQUAL to the page
    # count accepts the document. Skipping only on `>` left `cap == 2` running
    # a scenario whose premise is false: the submit is correctly accepted and
    # the 400 assert reports a defect that is not there.
    if cap_raw is None or int(cap_raw) >= fixture_pages:
        pytest.skip(
            f"AGENT_KV_MAX_PAGES={cap_raw!r} does not refuse the fixture's "
            f"{fixture_pages} pages (the cap refuses pages_total > cap, so "
            f"equality passes); set AGENT_KV_MAX_PAGES<{fixture_pages} on the "
            "backend service to exercise the cap"
        )
    resp = submit_raw(agent_kv_key, _RENT_ROLL_BYTES, "rent_roll.pdf", table_keys())
    assert resp.status_code == 400, resp.text
    body = resp.json()
    assert "file" in _validation_error_attrs(body), body


# ---------------------------------------------------------------------------
# 8. Executor-side failure (operator-configured bad LLM key)
# ---------------------------------------------------------------------------


def _assert_user_safe_error(error: str) -> None:
    """No internals in a customer-visible error string (spec §8)."""
    lowered = error.lower()
    for leak in ("permission denied", "traceback", "errno", "sk-", "api_key"):
        assert leak not in lowered, f"internal detail {leak!r} leaked into: {error!r}"
    # No filesystem paths: the engine's own text used to carry the executor's
    # tempfile/page-image directories verbatim.
    for leak in ("/app/", "/tmp/", "/var/", "storage/processing", "\\"):
        assert leak not in error, f"a filesystem path leaked into: {error!r}"


def test_a_bad_adapter_credential_ends_failed(
    require_adapters: None, agent_kv_key: AgentKVAuth, bad_llm_adapter: str
) -> None:
    """A job that DISPATCHES and then fails in the executor ends ``failed``
    with a user-safe error.

    Every other failure scenario in this module is a request-time rejection
    (400/403/429) that never reaches the engine. This one covers the other
    half of the contract -- the terminal FAILED path -- and it needs the whole
    stack to be running with an adapter whose provider credential is
    deliberately invalid, which no test can mint for itself. Hence the explicit
    operator gate (see ``bad_llm_adapter``).

    It used to gate on ``AGENT_KV_E2E_BAD_KEY_JOB=1`` plus an invalid
    ``AGENT_KV_LLM_API_KEY``. That env var is not read on the table path any
    more, so an operator who set the stack up exactly as documented got a job
    that ran on the VALID adapter credential, reached ``completed``, and failed
    this test's own assertion. The trigger moved to where the credential now
    lives.

    The assertion is about SHAPE, not text: whatever went wrong inside the
    engine, the customer-visible ``error`` must not carry a filesystem path, a
    ``Permission denied``, or a provider response body -- spec §8 mandates the
    user-safe ``"<stage> failed: <class>"`` form (or one of the fixed strings
    ``cancelled`` / ``timed out``), which is what the executor now builds from
    the node listener's exception rather than echoing the engine's own text.
    """
    # The advanced-LLM role carries the junk credential; the other two stay
    # valid, so the run gets past OCR and fails where this test says it does.
    adapters = {**e2e_adapters(), "llm": bad_llm_adapter}

    job_id, _ = submit(
        agent_kv_key,
        _RENT_ROLL_BYTES,
        "rent_roll.pdf",
        table_keys(),
        adapters=adapters,
    )

    status_doc = poll(agent_kv_key, job_id, timeout_s=600)
    assert status_doc["status"] == "failed", status_doc
    assert "error" in status_doc, status_doc
    error = status_doc["error"]
    assert isinstance(error, str), status_doc
    assert error, status_doc

    _assert_user_safe_error(error)

    # The result endpoint reports the same failure, in the docs §5 shape.
    resp = result(agent_kv_key, job_id)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is False, body
    assert body["status"] == "failed", body
    _assert_user_safe_error(body["error"])


# ---------------------------------------------------------------------------
# 9. Document cache (spec §6.5 document tier)
# ---------------------------------------------------------------------------


def test_sync_wait_submit_returns_result_inline(
    require_adapters: None, agent_kv_key: AgentKVAuth
) -> None:
    """A submit with ``timeout`` seconds sync-waits: if the job reaches a
    terminal state inside the window, the response is 200 with the result
    payload itself (docs §3) -- no polling leg. Uses the same invoice as the
    happy path, so a warm document cache keeps the wait well inside the
    window; even a cold cache (~15 s pipeline) fits comfortably.
    """
    resp = submit_raw(
        agent_kv_key,
        _RENT_ROLL_BYTES,
        "rent_roll.pdf",
        table_keys(),
        timeout=120,
    )
    assert resp.status_code == 200, (
        f"sync-wait submit: HTTP {resp.status_code} (expected 200 with the "
        f"inline result): {resp.text}"
    )
    body = resp.json()
    # `success`/`status` are top level on every terminal payload; the engine's
    # own record is namespaced per extractor (spec §7.3).
    assert body.get("success") is True, body
    body = table_result_body(resp)
    assert isinstance(body["tables"], list), body
    assert "row_count" in body, body


# ---------------------------------------------------------------------------
# 9c. Excel input
# ---------------------------------------------------------------------------


def test_excel_submit_extracts(require_adapters: None, agent_kv_key: AgentKVAuth) -> None:
    """An .xlsx submit runs the whole pipeline. Excel has no pre-OCR page
    count (``pages_total`` stays None at submit) and takes the post-OCR
    virtual-page cap path instead. Structure-only assertions, like the
    happy path.
    """
    job_id, _ = submit(
        agent_kv_key, INVOICE_XLSX.read_bytes(), "invoice.xlsx", table_keys("Line items")
    )
    doc = poll(agent_kv_key, job_id)
    assert doc["status"] == "completed", doc
    resp = result(agent_kv_key, job_id)
    # `success` is top level, NOT inside the extractor's own record -- the
    # same shape the sync-wait scenario above asserts (spec §7.3). Reading it
    # off `table_result_body()` found None and failed a successful run.
    assert resp.json().get("success") is True, resp.json()
    body = table_result_body(resp)
    assert isinstance(body["tables"], list), body
    assert "page_count" in body, body


# ---------------------------------------------------------------------------
# 9d. Webhook delivery (operator-gated)
# ---------------------------------------------------------------------------


def test_webhook_delivered_on_completion(
    require_adapters: None, agent_kv_key: AgentKVAuth
) -> None:
    """Completion-webhook delivery, end to end: submit with a ``webhook_url``
    pointing at a receiver on the compose host and wait for the POST.

    Operator-gated: the worker's SSRF guards (https + public host, spec
    §6.7) refuse a host-local receiver unless the stack runs with
    ``AGENT_KV_WEBHOOK_INSECURE_ALLOW_HTTP_PRIVATE=1`` on the ide-callback
    worker (test/dev only), reached via ``host.docker.internal`` (compose
    host-gateway mapping). Skips unless the operator set the same env for
    the test run to declare that setup.
    """
    if os.environ.get("AGENT_KV_WEBHOOK_INSECURE_ALLOW_HTTP_PRIVATE", "").lower() not in (
        "1",
        "true",
        "yes",
    ):
        pytest.skip(
            "webhook e2e needs AGENT_KV_WEBHOOK_INSECURE_ALLOW_HTTP_PRIVATE=1 "
            "on both the ide-callback worker and this test run"
        )

    import http.server
    import threading

    hits: list[dict] = []

    class _Receiver(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802 - stdlib API name
            length = int(self.headers.get("Content-Length", "0"))
            hits.append(json.loads(self.rfile.read(length) or b"{}"))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):  # keep pytest output pristine
            pass

    server = http.server.HTTPServer(("0.0.0.0", 0), _Receiver)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        job_id, _ = submit(
            agent_kv_key,
            _RENT_ROLL_BYTES,
            "rent_roll.pdf",
            table_keys(),
            webhook_url=f"http://host.docker.internal:{port}/agent-kv-hook",
        )
        doc = poll(agent_kv_key, job_id)
        assert doc["status"] == "completed", doc
        deadline = time.time() + 30
        while time.time() < deadline and not hits:
            time.sleep(0.5)
        assert hits, "no webhook POST arrived within 30s of completion"
        assert hits[0] == {"job_id": job_id, "status": "completed"}, hits
    finally:
        server.shutdown()
        thread.join(timeout=5)


def test_concurrency_limit_queues_the_overflow(
    require_adapters: None, agent_kv_key: AgentKVAuth
) -> None:
    """Saturate the org's concurrency limiter; every other submit-based
    scenario in this module runs before this one, and ``tests/groups.yaml``
    pins this whole group ``parallel: false`` -- both for the same reason:

    ``JobCancelView`` releases a slot only for a job that never reached an
    executor; for one already running, only its own *finalize* call
    releases its slot (in a ``finally``, unconditional on whether the
    terminal-state guard actually won -- docs/agent-kv-api.md §11a), and
    that only happens once the executor that picked the job up actually
    runs it to completion/failure and calls back. So immediately after this
    test oversaturates the limiter, the org's concurrency budget stays
    genuinely exhausted for however long those accepted jobs take to
    finalize -- anywhere from seconds to the executor's task time limit.
    Any sibling submit-based test running concurrently with, or soon after,
    this one would risk being 429'd by *this* test's saturation rather than
    by anything it did itself. Running this scenario last (and the group
    serially) removes that risk entirely for this module; the cleanup below
    is a courtesy for whatever runs against this org after it, not a
    correctness requirement for this test itself -- the limiter's own 6h
    slot TTL (``AgentKVConcurrencyLimiter._SLOT_TTL_SECONDS``) is the
    ultimate backstop either way.
    """
    limit = int(os.environ.get("AGENT_KV_CONCURRENT_LIMIT", "5"))
    n = limit + 1

    def _submit(_i: int):
        return _cheap_submit(agent_kv_key)

    accepted_job_ids: list[str] = []
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=n) as pool:
            responses = list(pool.map(_submit, range(n)))

        statuses = [r.status_code for r in responses]
        assert all(s == 202 for s in statuses), (
            f"unexpected status among {n} concurrent submits "
            f"(a full ceiling QUEUES the job now, so every one is a 202): "
            f"{statuses}"
        )

        # This used to assert `429 in statuses`. A full ceiling no longer
        # refuses a submit -- it accepts it as PENDING and a promoter
        # dispatches it when a slot frees -- so the ceiling now shows up as
        # `queued: true` on exactly the submits that would have been refused.
        queued = [r.json().get("queued") for r in responses]
        assert queued.count(True) >= 1, (
            f"submitting {n} concurrent jobs against a limit of {limit} "
            f"queued none of them: {queued}"
        )
        assert queued.count(False) >= 1, (
            f"submitting {n} concurrent jobs against a limit of {limit} "
            f"dispatched none of them immediately: {queued}"
        )
        for r in responses:
            if r.status_code == 202:
                accepted_job_ids.append(r.json()["job_id"])
        assert len(accepted_job_ids) <= limit, accepted_job_ids
    finally:
        # Cancelling stops each job's eventual result from ever being
        # readable, but -- per the docstring above -- does NOT itself free
        # its concurrency slot; only that job's own finalize call does.
        for job_id in accepted_job_ids:
            try:
                cancel(agent_kv_key, job_id)
            except Exception:  # noqa: BLE001 - cleanup only, never fail the test on it
                pass

        # Best-effort drain: keep probing with a cheap submission until one
        # is actually accepted again (proof a slot freed up) or the bounded
        # wait runs out. The RESULT is deliberately ignored here -- see the
        # 6h-TTL backstop note in the docstring above; this is a courtesy for
        # whatever runs next, not a correctness requirement for this test.
        _drain_until_slot_free(agent_kv_key)
