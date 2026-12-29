"""The three response-shaping flags, and what they must never strip.

The flags are pure dict surgery over the §7.3 payload, so most of this file
needs no database and no view -- it shapes the result object the docs publish
and asserts what survives.

**The base fixture is PARSED OUT OF `docs/agent-kv-api.md` §5**, not written
here. That block is what an integrator copies and what `test_docs_examples.py`
already treats as the contract, so shaping the real documented object is the
difference between testing the code and testing a hand-made dict that happens
to agree with it. A key renamed in the engine and corrected in the doc shows up
here as a failure rather than as a test that keeps passing against a shape
nobody serves any more.

One value is NOT from the doc: `extracted_text`. No OSS code path writes it --
the cloud engine starts returning it in `engine_result` as the other half of
this change -- so the doc has nothing to parse. Its spelling comes from
`api_v2`, the endpoint this is ported from, where it is the key
`remove_result_metadata_keys(["extracted_text"])` strips and
`openapi_schema.py` publishes. On an OSS-only deployment
`include_extracted_text` is therefore a no-op, and that is the honest state
until the engine half lands.
"""

import json
import os
import pathlib
import re
import uuid
from datetime import timedelta
from unittest import mock

import django
import pytest
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from django.utils import timezone  # noqa: E402
from rest_framework.exceptions import ValidationError  # noqa: E402
from rest_framework.request import Request  # noqa: E402
from rest_framework.test import APIRequestFactory  # noqa: E402

from agent_kv import execution_views as ev  # noqa: E402
from agent_kv import execution_views_result as evr  # noqa: E402
from agent_kv import result_shape  # noqa: E402
from agent_kv.constants import V1_EXTRACTOR_NAME  # noqa: E402
from agent_kv.models import AgentKVJob, AgentKVKey, JobStatus  # noqa: E402
from agent_kv.tests._factories import kv_key  # noqa: E402

#: `backend/agent_kv/tests/` -> repo root, as `test_docs_examples.py` resolves it.
_DOC = pathlib.Path(__file__).resolve().parents[3] / "docs" / "agent-kv-api.md"

_FENCED_JSON = re.compile(r"```json\n(.*?)```", re.S)

#: The engine's advisory markers, every one of them documented in
#: `docs/agent-kv-api.md`. `test_the_advisory_markers_are_documented` pins that,
#: so a marker renamed in the doc cannot leave a stale name being "protected"
#: here against a key the engine no longer writes.
_ADVISORY_MARKERS = (
    "qa_passed",
    "qa_unchecked",
    "qa_partial",
    "extraction_degraded",
    "extraction_dropped",
    "budget_exhausted",
    "budget_skipped_stages",
    "challenge_passed",
)


def _drf_request(query=""):
    """A DRF request, which is what `from_request` reads.

    `APIRequestFactory` hands back a plain `WSGIRequest`; `query_params` is
    DRF's own alias for `GET` and only exists once the view has wrapped it. The
    endpoint tests further down go through `as_view()` and so get the real
    thing.
    """
    return Request(APIRequestFactory().get(f"/r{query}"))


def _documented_result() -> dict:
    """The §5 completed-result example from the docs.

    Identified by shape rather than by position -- the first fenced JSON block
    carrying both `extractors` and `usage_summary` -- so inserting a section
    above it does not silently re-point this at another block.
    """
    for block in _FENCED_JSON.findall(_DOC.read_text()):
        try:
            payload = json.loads(block)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict) and {"extractors", "usage_summary"} <= set(payload):
            return payload
    raise AssertionError(
        f"no completed-result example with `extractors` and `usage_summary` in {_DOC}"
    )


def _payload(**overrides) -> dict:
    """A fresh copy of the documented result, with `extracted_text` added.

    Fresh per call because `apply` mutates what it is given, which is the whole
    point of the contract test below -- a shared module-level dict would let one
    test's strip decide another test's result.
    """
    payload = _documented_result()
    block = payload["extractors"][V1_EXTRACTOR_NAME]
    block["extracted_text"] = "Quotation Q-10234\nAcme Corp\n"
    payload.update(overrides)
    return payload


# ---------------------------------------------------------------------------
# The fixture's own assumptions. If the doc stops carrying these, every
# assertion below is vacuous -- `pop` on a missing key is a no-op, so a test
# that strips a key the fixture never had passes without exercising anything.
# ---------------------------------------------------------------------------
def test_the_documented_example_carries_what_the_flags_strip():
    payload = _payload()
    assert "usage_summary" in payload
    block = payload["extractors"][V1_EXTRACTOR_NAME]
    assert "keys" in block, "§5's kv block must carry the per-key audit trail"
    assert "record" in block


def test_the_advisory_markers_are_documented():
    doc = _DOC.read_text()
    missing = [marker for marker in _ADVISORY_MARKERS if marker not in doc]
    assert not missing, f"not in {_DOC.name}: {missing}"


# ---------------------------------------------------------------------------
# Defaults. These are the opposite of `api_v2`'s and the reason is compatibility:
# this endpoint already returned the audit trail and the usage summary, so a
# caller who sends no flags must get them.
# ---------------------------------------------------------------------------
def test_the_default_shape_is_what_the_endpoint_returned_before_the_flags():
    shaped = result_shape.apply(_payload(), result_shape.ResultShape())
    assert "usage_summary" in shaped
    block = shaped["extractors"][V1_EXTRACTOR_NAME]
    assert "keys" in block
    # The one net-new field, and the only one opted out by default.
    assert "extracted_text" not in block


def test_the_dataclass_defaults_match_the_serializer_defaults():
    # Two declarations of the same three defaults -- a drift between them means
    # an internal caller (`result_payload(job)` with no shape) and an external
    # one (`GET result` with no query string) disagree about the same request.
    from_request = result_shape.from_request(_drf_request())
    assert from_request == result_shape.ResultShape()


# ---------------------------------------------------------------------------
# One flag at a time.
# ---------------------------------------------------------------------------
def test_include_metrics_false_drops_the_usage_summary_and_nothing_else():
    shaped = result_shape.apply(
        _payload(), result_shape.ResultShape(include_metrics=False)
    )
    assert "usage_summary" not in shaped
    assert shaped["success"] is True
    assert "keys" in shaped["extractors"][V1_EXTRACTOR_NAME]


def test_include_metadata_false_drops_the_audit_trail_and_keeps_the_answer():
    shaped = result_shape.apply(
        _payload(), result_shape.ResultShape(include_metadata=False)
    )
    block = shaped["extractors"][V1_EXTRACTOR_NAME]
    assert "keys" not in block
    # The whole claim of the flag: dropping the audit trail loses diagnostics,
    # never extracted value.
    assert "record" in block
    assert "normalized_record" in block
    assert "usage_summary" in shaped


def test_include_extracted_text_true_keeps_the_ocr_text():
    shaped = result_shape.apply(
        _payload(), result_shape.ResultShape(include_extracted_text=True)
    )
    assert "extracted_text" in shaped["extractors"][V1_EXTRACTOR_NAME]
    assert "keys" in shaped["extractors"][V1_EXTRACTOR_NAME]


def test_metrics_are_dropped_even_when_the_block_level_flags_ask_for_everything():
    # `apply` returns early once both block-level flags are satisfied, so the
    # metrics strip has to happen BEFORE that return. Move it after and this is
    # the only combination that notices.
    shaped = result_shape.apply(
        _payload(),
        result_shape.ResultShape(
            include_metadata=True, include_extracted_text=True, include_metrics=False
        ),
    )
    assert "usage_summary" not in shaped
    assert "extracted_text" in shaped["extractors"][V1_EXTRACTOR_NAME]


def test_the_smallest_shape_keeps_the_record_and_the_job_verdict():
    shaped = result_shape.apply(
        _payload(),
        result_shape.ResultShape(include_metadata=False, include_metrics=False),
    )
    assert "usage_summary" not in shaped
    assert shaped["success"] is True
    assert shaped["status"] == "completed"
    block = shaped["extractors"][V1_EXTRACTOR_NAME]
    assert "record" in block
    assert "keys" not in block
    assert "extracted_text" not in block


# ---------------------------------------------------------------------------
# Word boxes and section routing ride through. `keys[].word_boxes` is part of
# the per-key audit trail (so `include_metadata=False` drops it with `keys`);
# the extractor-level `word_boxes` counts and `section_routing` are answers
# about the run, not per-key diagnostics, so no flag strips them.
# ---------------------------------------------------------------------------
_EVERY_SHAPE = (
    result_shape.ResultShape(),
    result_shape.ResultShape(include_metrics=False),
    result_shape.ResultShape(include_extracted_text=True),
    result_shape.ResultShape(include_metadata=False),
    result_shape.ResultShape(include_metadata=False, include_metrics=False),
)


def test_word_boxes_pass_through_every_shape():
    documented = _payload()["extractors"][V1_EXTRACTOR_NAME]
    entry = documented["keys"][0]
    # The fixture is the doc's own example, so a doc that stops showing the
    # fields fails here rather than passing a test that strips nothing.
    assert entry["word_boxes"], "§5's kv example must show a boxed key"
    assert documented["word_boxes"], "§5's kv example must show the counts"

    default = result_shape.apply(_payload(), result_shape.ResultShape())
    block = default["extractors"][V1_EXTRACTOR_NAME]
    assert block["keys"][0]["word_boxes"] == entry["word_boxes"]
    assert block["word_boxes"] == documented["word_boxes"]

    for shape in _EVERY_SHAPE:
        block = result_shape.apply(_payload(), shape)["extractors"][V1_EXTRACTOR_NAME]
        assert block["word_boxes"] == documented["word_boxes"], shape
        if shape.include_metadata:
            assert block["keys"][0]["word_boxes"] == entry["word_boxes"], shape
        else:
            # The per-key boxes go with the audit trail; the counts stay.
            assert "keys" not in block, shape


def test_section_routing_passes_through_every_shape():
    routing = {
        "mode": "sections",
        "fields": 310,
        "lists": 4,
        "map": "ok",
        "absence_check": "agreed",
        "units": [
            {
                "section": "vendor",
                "part": 0,
                "fields": 40,
                "lists": 1,
                "present": True,
                "pages": [1, 2],
                "calls": 1,
                "failed": False,
            }
        ],
    }
    for shape in _EVERY_SHAPE:
        payload = _payload()
        payload["extractors"][V1_EXTRACTOR_NAME]["section_routing"] = dict(routing)
        block = result_shape.apply(payload, shape)["extractors"][V1_EXTRACTOR_NAME]
        assert block["section_routing"] == routing, shape


def test_a_result_without_word_boxes_is_served_unchanged():
    """No OCR words (a spreadsheet, a non-LLMWhisperer OCR, an older engine): the
    fields are absent, and serving the result neither raises nor adds them.
    """

    def without_boxes() -> dict:
        payload = _payload()
        block = payload["extractors"][V1_EXTRACTOR_NAME]
        block.pop("word_boxes")
        for entry in block["keys"]:
            entry.pop("word_boxes", None)
        return payload

    for shape in _EVERY_SHAPE:
        expected = without_boxes()
        block = expected["extractors"][V1_EXTRACTOR_NAME]
        if not shape.include_metrics:
            expected.pop("usage_summary")
        if not shape.include_metadata:
            block.pop("keys")
        if not shape.include_extracted_text:
            block.pop("extracted_text")
        shaped = result_shape.apply(without_boxes(), shape)
        assert shaped == expected, shape
        block = shaped["extractors"][V1_EXTRACTOR_NAME]
        assert "word_boxes" not in block
        assert all("word_boxes" not in e for e in block.get("keys", []))


# ---------------------------------------------------------------------------
# What no flag may strip.
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("marker", _ADVISORY_MARKERS)
def test_no_shape_strips_an_advisory_marker(marker):
    payload = _payload()
    payload["extractors"][V1_EXTRACTOR_NAME][marker] = True
    shaped = result_shape.apply(
        payload,
        result_shape.ResultShape(include_metadata=False, include_metrics=False),
    )
    # A caller branching on `extraction_degraded` to decide whether to trust a
    # record must not lose that by asking for a smaller response.
    assert shaped["extractors"][V1_EXTRACTOR_NAME][marker] is True


# ---------------------------------------------------------------------------
# Totality. `apply` runs on every terminal shape, including the ones with no
# `extractors` at all, so every lookup in it is guarded.
# ---------------------------------------------------------------------------
def test_an_ordinary_cancelled_payload_is_returned_unchanged():
    # `_terminal_payload`'s fourth exit: no `extractors`, no `usage_summary`.
    cancelled = {"success": False, "status": "cancelled"}
    assert (
        result_shape.apply(
            dict(cancelled),
            result_shape.ResultShape(include_metadata=False, include_metrics=False),
        )
        == cancelled
    )


def test_a_failed_payload_without_an_extraction_is_returned_unchanged():
    failed = {"success": False, "status": "failed", "error": "Job failed"}
    assert result_shape.apply(dict(failed), result_shape.ResultShape()) == failed


@pytest.mark.parametrize("extractors", [None, [], "kv", 7])
def test_a_non_dict_extractors_value_does_not_raise(extractors):
    payload = {"success": True, "status": "completed", "extractors": extractors}
    shaped = result_shape.apply(
        dict(payload), result_shape.ResultShape(include_metadata=False)
    )
    assert shaped["extractors"] == extractors


def test_a_non_dict_extractor_block_is_skipped_and_its_siblings_are_still_shaped():
    payload = _payload()
    payload["extractors"]["broken"] = "not a block"
    shaped = result_shape.apply(
        payload, result_shape.ResultShape(include_metadata=False)
    )
    assert shaped["extractors"]["broken"] == "not a block"
    assert "keys" not in shaped["extractors"][V1_EXTRACTOR_NAME]


def test_every_extractor_block_is_shaped_not_only_the_first():
    payload = _payload()
    payload["extractors"]["table"] = {
        "keys": [{"key_path": "target_table"}],
        "extracted_text": "x",
        "tables": [],
    }
    shaped = result_shape.apply(
        payload, result_shape.ResultShape(include_metadata=False)
    )
    for name in (V1_EXTRACTOR_NAME, "table"):
        assert "keys" not in shaped["extractors"][name], name
    assert shaped["extractors"]["table"]["tables"] == []


def test_apply_returns_the_object_it_was_given():
    # Documented contract, and what makes `result_payload` able to add its
    # echoes to the returned dict.
    payload = _payload()
    assert result_shape.apply(payload, result_shape.ResultShape()) is payload


# ---------------------------------------------------------------------------
# Reading the flags off a request.
# ---------------------------------------------------------------------------
def test_the_flags_are_read_from_the_query_string():
    request = _drf_request(
        "?include_metadata=false&include_metrics=false&include_extracted_text=true"
    )
    assert result_shape.from_request(request) == result_shape.ResultShape(
        include_metadata=False, include_metrics=False, include_extracted_text=True
    )


@pytest.mark.parametrize("falsey", ["false", "False", "0", "no"])
def test_the_query_string_spellings_a_client_actually_sends_are_accepted(falsey):
    request = _drf_request(f"?include_metrics={falsey}")
    assert result_shape.from_request(request).include_metrics is False


def test_an_unreadable_flag_value_is_refused_rather_than_read_as_false():
    # `?include_metadata=flase` must not quietly delete the audit trail.
    request = _drf_request("?include_metadata=flase")
    with pytest.raises(ValidationError) as refusal:
        result_shape.from_request(request)
    assert "include_metadata" in refusal.value.detail


def test_an_unrelated_query_parameter_is_ignored():
    # The result endpoint carries no other query parameters today, but a client
    # appending a cache-buster must not get a 400.
    request = _drf_request("?_=1733740000")
    assert result_shape.from_request(request) == result_shape.ResultShape()


# ---------------------------------------------------------------------------
# Through the endpoint. These prove the wiring: `apply` can be perfect and the
# view can still ignore the query string.
# ---------------------------------------------------------------------------
def _authed(query=""):
    request = APIRequestFactory().get(f"/api/v1/agentic-extract/x/result{query}")
    request.META["HTTP_AUTHORIZATION"] = "Bearer 123e4567-e89b-12d3-a456-426614174001"
    return request


def _completed_job(**kwargs):
    return AgentKVJob(
        extractor=V1_EXTRACTOR_NAME,
        status=JobStatus.COMPLETED,
        result_ref="org/o/agent_kv/j/result.json",
        expires_at=timezone.now() + timedelta(days=1),
        usage_summary={"pages": 3},
        **kwargs,
    )


def _engine_block() -> dict:
    """What `read_result` returns: ONE extractor's own engine blob."""
    return _payload()["extractors"][V1_EXTRACTOR_NAME]


@pytest.mark.parametrize(
    ("query", "usage", "audit", "text"),
    [
        ("", True, True, False),
        ("?include_metrics=false", False, True, False),
        ("?include_metadata=false", True, False, False),
        ("?include_extracted_text=true", True, True, True),
        (
            "?include_metadata=false&include_metrics=false&include_extracted_text=true",
            False,
            False,
            True,
        ),
    ],
)
@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_the_result_endpoint_honours_the_flags(
    m_keys, m_jobs, query, usage, audit, text
):
    m_keys.get.return_value = kv_key()
    m_jobs.get.return_value = _completed_job()
    with mock.patch.object(evr, "read_result", return_value=_engine_block()):
        resp = ev.JobResultView.as_view()(_authed(query), job_id=uuid.uuid4())

    assert resp.status_code == 200
    assert ("usage_summary" in resp.data) is usage
    block = resp.data["extractors"][V1_EXTRACTOR_NAME]
    assert ("keys" in block) is audit
    assert ("extracted_text" in block) is text


@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_an_unreadable_flag_on_the_result_endpoint_is_a_400(m_keys, m_jobs):
    m_keys.get.return_value = kv_key()
    m_jobs.get.return_value = _completed_job()
    with mock.patch.object(evr, "read_result", return_value=_engine_block()):
        resp = ev.JobResultView.as_view()(
            _authed("?include_metrics=flase"), job_id=uuid.uuid4()
        )
    assert resp.status_code == 400


@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_the_row_level_echoes_survive_the_smallest_shape(m_keys, m_jobs):
    # The shape is applied to the TERMINAL payload only. Every echo lives on
    # the job row, is small, and is what a purged job's response is made of --
    # so a caller asking for a smaller result must still be told what governed
    # their job.
    m_keys.get.return_value = kv_key()
    m_jobs.get.return_value = _completed_job(
        custom_data={"vendor": "Acme"},
        hitl_queue_name="review-q",
        hitl_pushed=True,
    )
    with mock.patch.object(evr, "read_result", return_value=_engine_block()):
        resp = ev.JobResultView.as_view()(
            _authed("?include_metadata=false&include_metrics=false"),
            job_id=uuid.uuid4(),
        )

    assert resp.status_code == 200
    assert resp.data["custom_data"] == {"vendor": "Acme"}
    assert resp.data["hitl_queue_name"] == "review-q"
    assert resp.data["hitl_pushed"] is True


def test_the_submit_sync_wait_branch_applies_the_shape():
    # Submit's `timeout` branch serves the same §7.3 body, so the same
    # `?include_metrics=false` has to work there -- without this, a caller who
    # waits inline gets a shape the polling caller cannot ask for.
    job = _completed_job()
    job.files_purged = False
    with (
        mock.patch.object(AgentKVJob, "refresh_from_db"),
        mock.patch.object(evr, "read_result", return_value=_engine_block()),
    ):
        resp = ev._sync_wait_response(
            job, 5, result_shape.ResultShape(include_metrics=False)
        )

    assert resp is not None
    assert resp.status_code == 200
    assert "usage_summary" not in resp.data
