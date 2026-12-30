"""Multi-file submit: N files -> N jobs, one batch id.

Two halves, in one file because the contract spans both: what the serializer
accepts for `file` / `files`, and what the view does with it.

The design decision these pin is "N files, N jobs". Each document keeps its
own job id, status, result, concurrency slot and billing attribution, and
`input_ref` / `result_ref` stay the scalars the frozen OSS<->cloud
`executor_params` contract requires. The only thing a batch adds to a row is
`batch_id`, and the only thing it adds to the API is the handle that opens it.
"""

import json
import os
import uuid
from unittest import mock

import django
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from django.core.files.uploadedfile import SimpleUploadedFile  # noqa: E402
from django.http import QueryDict  # noqa: E402
from django.test import override_settings  # noqa: E402
from rest_framework.test import APIRequestFactory  # noqa: E402

from agent_kv import execution_views as ev  # noqa: E402
from agent_kv.execution_serializers import SubmitSerializer  # noqa: E402
from agent_kv.models import AgentKVJob, AgentKVKey, JobStatus  # noqa: E402
from agent_kv.rate_limiter import SlotDecision  # noqa: E402
from agent_kv.tests._factories import kv_key  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")

TABLE_KEYS = {"target_table": "Rent roll"}
TABLE_ADAPTERS = {
    "llm": "11111111-1111-1111-1111-111111111111",
    "lite_llm": "22222222-2222-2222-2222-222222222222",
    "x2text": "33333333-3333-3333-3333-333333333333",
}

_EXTRACTORS = json.dumps(
    [
        {
            "name": "table",
            "keys": TABLE_KEYS,
            "adapters": TABLE_ADAPTERS,
            "options": {},
        }
    ]
)


def _pdf(name="doc.pdf"):
    with open(os.path.join(FIXTURES, "two_page.pdf"), "rb") as f:
        return SimpleUploadedFile(name, f.read(), content_type="application/pdf")


_XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _xlsx_upload(name="sheet.xlsx"):
    with open(os.path.join(FIXTURES, "table.xlsx"), "rb") as f:
        return SimpleUploadedFile(name, f.read(), content_type=_XLSX_MIME)


def _form(**fields):
    """A multipart-shaped QueryDict, which is what the real request data is.

    A plain dict would make `ListField.get_value` take its non-HTML branch and
    read `files` as a single value, so the batch path would never be exercised
    at all -- the thing this file exists to test.
    """
    data = QueryDict(mutable=True)
    for key, value in fields.items():
        data.setlist(key, value if isinstance(value, list) else [value])
    return data


def _errs(serializer) -> str:
    return json.dumps(serializer.errors, default=str)


# --------------------------------------------------------------------------
# Serializer: which spelling, how many, and whose error
# --------------------------------------------------------------------------


def test_the_legacy_single_file_field_still_validates():
    s = SubmitSerializer(data=_form(file=_pdf(), extractors=_EXTRACTORS))
    assert s.is_valid(), s.errors
    assert s.uploads_field == "file"
    assert len(s.validated_data["files"]) == 1
    assert s.file_specs[0]["pages_total"] == 2


def test_a_files_list_validates_and_keeps_request_order():
    s = SubmitSerializer(
        data=_form(
            files=[_pdf("a.pdf"), _pdf("b.pdf"), _pdf("c.pdf")],
            extractors=_EXTRACTORS,
        )
    )
    assert s.is_valid(), s.errors
    assert s.uploads_field == "files"
    assert [f.name for f in s.validated_data["files"]] == ["a.pdf", "b.pdf", "c.pdf"]
    assert [spec["pages_total"] for spec in s.file_specs] == [2, 2, 2]


def test_passing_both_spellings_is_refused_rather_than_concatenated():
    """`{"file": a, "files": [a]}` is the obvious shape mid-migration.

    Concatenating would submit and BILL the same document twice, so the
    ambiguity is refused instead of resolved.
    """
    s = SubmitSerializer(
        data=_form(file=_pdf(), files=[_pdf()], extractors=_EXTRACTORS)
    )
    assert not s.is_valid()
    assert "combines with nothing" in _errs(s)


def test_a_submit_with_no_document_at_all_is_refused():
    s = SubmitSerializer(data=_form(extractors=_EXTRACTORS))
    assert not s.is_valid()
    assert "at least one document is required" in _errs(s)


def test_more_than_the_cap_is_refused():
    cap = SubmitSerializer.MAX_FILES_ALLOWED
    uploads = [_pdf(f"f{i}.pdf") for i in range(cap + 1)]
    s = SubmitSerializer(data=_form(files=uploads, extractors=_EXTRACTORS))
    assert not s.is_valid()
    assert f"the maximum is {cap}" in _errs(s)


def test_exactly_the_cap_is_accepted():
    """The cap is the last ACCEPTED count, not the first refused one."""
    cap = SubmitSerializer.MAX_FILES_ALLOWED
    uploads = [_pdf(f"f{i}.pdf") for i in range(cap)]
    s = SubmitSerializer(data=_form(files=uploads, extractors=_EXTRACTORS))
    assert s.is_valid(), s.errors
    assert len(s.file_specs) == cap


def test_the_matching_cap_is_the_api_deployment_endpoints():
    """Pinned so the two endpoints cannot silently diverge.

    A caller who sized a batch for one endpoint must not have to resize it for
    the other; if `api_v2` ever changes its cap, this fails and forces the
    decision to be made deliberately on both sides.
    """
    from api_v2.serializers import ExecutionRequestSerializer

    assert SubmitSerializer.MAX_FILES_ALLOWED == (
        ExecutionRequestSerializer.MAX_FILES_ALLOWED
    )


def test_a_bad_file_in_a_batch_is_that_files_error():
    """Wrong type, unreadable or empty: the other documents still run."""
    s = SubmitSerializer(
        data=_form(
            files=[
                _pdf("good.pdf"),
                SimpleUploadedFile("bad.exe", b"MZ\x00\x00"),
                SimpleUploadedFile("broken.pdf", b"%PDF-1.4 not really"),
                SimpleUploadedFile("empty.pdf", b""),
            ],
            extractors=_EXTRACTORS,
        )
    )
    assert s.is_valid(), s.errors
    good, bad, broken, empty = s.file_specs
    assert "error" not in good
    assert good["pages_total"] == 2
    assert bad["error"].startswith("bad.exe: Unsupported file type")
    assert broken["error"].startswith("broken.pdf: ")
    assert empty["error"] == "empty.pdf: The submitted file is empty."


def test_a_batch_with_no_good_file_is_refused_by_index():
    s = SubmitSerializer(
        data=_form(
            files=[SimpleUploadedFile(f"{n}.exe", b"MZ\x00\x00") for n in "ab"],
            extractors=_EXTRACTORS,
        )
    )
    assert not s.is_valid()
    assert set(s.errors["files"]) == {0, 1}
    assert "Unsupported file type" in _errs(s)


def test_a_bad_single_file_is_still_refused_under_the_file_key():
    """The legacy error shape, unchanged: callers parse `errors["file"]`."""
    bad = SimpleUploadedFile("bad.exe", b"MZ\x00\x00")
    s = SubmitSerializer(data=_form(file=bad, extractors=_EXTRACTORS))
    assert not s.is_valid()
    assert "file" in s.errors
    assert "Unsupported file type" in _errs(s)


@override_settings(AGENT_KV_MAX_PAGES=1)
def test_the_page_cap_is_applied_per_document_and_names_the_offender():
    """A batch's SECOND document can be the one that blows the cap.

    With one `pages_total` for the whole request this could not be expressed:
    the count is per document even though the page range is per job.
    """
    # An Excel file first: it has no pre-OCR page concept, so it clears the
    # cap and the refusal can only come from the second upload.
    s = SubmitSerializer(
        data=_form(
            files=[_xlsx_upload("one.xlsx"), _pdf("two.pdf")],
            extractors=_EXTRACTORS,
        )
    )
    assert s.is_valid(), s.errors
    assert "error" not in s.file_specs[0]
    assert "two.pdf" in s.file_specs[1]["error"]
    assert "max is 1" in s.file_specs[1]["error"]




def test_sync_mode_is_refused_for_a_batch():
    """Holding the request open for N queued documents cannot work.

    Most of a batch is PENDING behind the per-org ceiling, so an inline wait
    outlives both AGENT_KV_MAX_TIMEOUT_SECONDS and any proxy in front of this,
    and the caller is left with a dropped connection and no handle to jobs
    that are already running and being billed.
    """
    s = SubmitSerializer(
        data=_form(
            files=[_pdf("a.pdf"), _pdf("b.pdf")],
            extractors=_EXTRACTORS,
            timeout="30",
        )
    )
    assert not s.is_valid()
    assert "sync mode needs the `file` field" in _errs(s)


def test_sync_mode_is_refused_for_one_document_sent_as_files():
    """Inverted deliberately: this used to assert the opposite.

    `files` answers the BATCH body whatever its length, and the batch body has
    no inline result to put a sync answer in. So the serializer validated
    `files=@a.pdf timeout=60`, the view returned an immediate 202, and the
    caller's 60-second wait was dropped on the floor -- the
    accepted-and-ignored failure this API refuses everywhere else. The old
    test asserted only that the serializer validated; it never drove the view,
    so the discard was uncovered by a test whose name said it worked.

    Sync mode lives on the `file` field, which is the one that answers the
    flat handle. The test below pins that half.
    """
    s = SubmitSerializer(
        data=_form(files=[_pdf()], extractors=_EXTRACTORS, timeout="30")
    )

    assert not s.is_valid()
    assert "sync mode needs the `file` field" in _errs(s)


def test_sync_mode_is_allowed_on_the_file_field():
    """The half that must keep working: `file` answers the flat handle, which
    is where an inline result can go.
    """
    s = SubmitSerializer(data=_form(file=_pdf(), extractors=_EXTRACTORS, timeout="30"))

    assert s.is_valid(), s.errors
    assert s.uploads_field == "file"


# --------------------------------------------------------------------------
# View: N jobs, one batch id, per-file outcomes
# --------------------------------------------------------------------------


def _plugin_with_gate(denial=None):
    gate = mock.Mock()
    gate.check.return_value = denial
    return {"module": object(), "service_class": lambda: gate}


def _authed_post(query: str = ""):
    path = "/api/v1/agentic-extract/" + (f"?{query}" if query else "")
    req = APIRequestFactory().post(path, {}, format="multipart")
    req.META["HTTP_AUTHORIZATION"] = "Bearer 123e4567-e89b-12d3-a456-426614174001"
    return req


def _validated(n: int):
    return {
        # REAL uploads, not `mock.Mock(name=...)`: `name=` is the mock's repr
        # label, not a `.name` attribute, and `_accept_one_file` now reads
        # `document_name(upload)` per file. Distinct names, so a test can tell
        # which job recorded which document.
        "files": [
            SimpleUploadedFile(f"upload{i}.pdf", b"%PDF") for i in range(n)
        ],
        "extractors": [
            {
                "name": "table",
                "keys": TABLE_KEYS,
                "adapters": {},
                "options": {
                    "instructions": "",
                    "json_structure": "",
                    "enable_header_mapping": False,
                    "correct_number_separators": False,
                    "number_format": "US",
                },
            }
        ],
        "page_start": 1,
        "page_end": None,
        # Always present in real validated data: the serializer field carries
        # `default="text"`, so DRF populates it whether or not the request did.
        "extraction_priority": "text",
        "timeout": 0,
        "tags": [],
        "custom_data": None,
        "webhook_url": "",
        "hitl_queue_name": "",
        "hitl_rules": None,
    }


def _mock_serializer(m_cls, n: int, *, uploads_field="files"):
    instance = m_cls.return_value
    instance.is_valid.return_value = True
    instance.validated_data = _validated(n)
    instance.uploads_field = uploads_field
    instance.file_specs = [
        {"upload": f, "url": None, "pages_total": 3, "pages_selected": 3}
        for f in instance.validated_data["files"]
    ]
    return instance


def _stamp_created_at(job, *a, **kw):
    """`save` is mocked, so `created_at`'s `auto_now_add` never fires."""
    from django.utils import timezone

    job.created_at = timezone.now()


def _submit(m_serializer_cls, m_keys, n, query: str = "", **kw):
    m_keys.get.return_value = kv_key()
    _mock_serializer(m_serializer_cls, n, **kw)
    return ev.SubmitView.as_view()(_authed_post(query))


@mock.patch.object(ev, "dispatch_job")
@mock.patch.object(AgentKVJob, "save", autospec=True)
@mock.patch.object(ev, "stage_input", return_value="org/o/agent_kv/j/input.pdf")
@mock.patch.object(ev, "AgentKVConcurrencyLimiter")
@mock.patch.object(ev, "SubmitSerializer")
@mock.patch.object(ev, "check_key_rate", return_value=True)
@mock.patch.object(ev, "get_plugin", return_value=_plugin_with_gate())
@mock.patch.object(AgentKVKey, "objects")
def test_three_files_become_three_jobs_under_one_batch_id(
    m_keys, m_plugin, m_rate, m_serializer_cls, m_limiter, m_stage, m_save, m_dispatch
):
    m_limiter.acquire_slot.return_value = SlotDecision(
        acquired=True, limit_type=None, limit=5
    )
    m_save.side_effect = _stamp_created_at

    resp = _submit(m_serializer_cls, m_keys, 3)

    assert resp.status_code == 202
    assert resp.data["submitted"] == 3
    assert resp.data["accepted"] == 3
    assert len(resp.data["jobs"]) == 3
    # Three distinct job ids, not one id reported three times.
    assert len({j["job_id"] for j in resp.data["jobs"]}) == 3
    # One slot, one staged input and one dispatch EACH. A batch sharing a
    # single slot would let one organisation run N documents on one unit of
    # its ceiling.
    assert m_limiter.acquire_slot.call_count == 3
    assert m_stage.call_count == 3
    assert m_dispatch.call_count == 3
    # Every row carries the SAME batch id, which is what the handle looks up.
    batch_ids = {c.args[0].batch_id for c in m_save.call_args_list}
    assert len(batch_ids) == 1
    assert str(batch_ids.pop()) == resp.data["batch_id"]
    assert resp.data["batch_url"].endswith(f"/batches/{resp.data['batch_id']}")
    # And each row records ITS OWN document. `input_name` was carried over
    # from the single-file path, where one name per request was the only
    # possibility -- so the single-file assertion in `test_submit_view` passes
    # just as well if this is set once from the first upload, which would
    # label every document in a batch with the first one's file name. The
    # names come from `_validated`, which builds `upload{i}.pdf`.
    assert [c.args[0].input_name for c in m_save.call_args_list] == [
        "upload0.pdf",
        "upload1.pdf",
        "upload2.pdf",
    ]


@mock.patch.object(ev, "dispatch_job")
@mock.patch.object(AgentKVJob, "save", autospec=True)
@mock.patch.object(ev, "stage_input", return_value="org/o/agent_kv/j/input.pdf")
@mock.patch.object(ev, "AgentKVConcurrencyLimiter")
@mock.patch.object(ev, "SubmitSerializer")
@mock.patch.object(ev, "check_key_rate", return_value=True)
@mock.patch.object(ev, "get_plugin", return_value=_plugin_with_gate())
@mock.patch.object(AgentKVKey, "objects")
def test_a_legacy_single_file_submit_gets_no_batch_id(
    m_keys, m_plugin, m_rate, m_serializer_cls, m_limiter, m_stage, m_save, m_dispatch
):
    """NULL, not the job's own id.

    A non-NULL `batch_id` means "this job came from a batch submit", and this
    caller was never given a batch id to look it up by -- so answering
    `GET /batches/{id}` for it would be answering a question nobody can ask.
    """
    m_limiter.acquire_slot.return_value = SlotDecision(
        acquired=True, limit_type=None, limit=5
    )
    m_save.side_effect = _stamp_created_at

    resp = _submit(m_serializer_cls, m_keys, 1, uploads_field="file")

    assert resp.status_code == 202
    # The flat body, unchanged: no `batch_id`, no `jobs`, no `error`.
    assert set(resp.data) == {
        "job_id",
        "status",
        "status_url",
        "created_at",
        "queued",
    }
    saved_job = m_save.call_args_list[0].args[0]
    assert saved_job.batch_id is None


@mock.patch.object(ev, "dispatch_job")
@mock.patch.object(AgentKVJob, "save", autospec=True)
@mock.patch.object(ev, "stage_input", return_value="org/o/agent_kv/j/input.pdf")
@mock.patch.object(ev, "AgentKVConcurrencyLimiter")
@mock.patch.object(ev, "SubmitSerializer")
@mock.patch.object(ev, "check_key_rate", return_value=True)
@mock.patch.object(ev, "get_plugin", return_value=_plugin_with_gate())
@mock.patch.object(AgentKVKey, "objects")
def test_one_file_through_the_files_field_still_gets_the_batch_body(
    m_keys, m_plugin, m_rate, m_serializer_cls, m_limiter, m_stage, m_save, m_dispatch
):
    """The shape follows the REQUEST field, not the count.

    A caller that always posts `files` gets one response shape to parse,
    whether it sent one document or thirty-two.
    """
    m_limiter.acquire_slot.return_value = SlotDecision(
        acquired=True, limit_type=None, limit=5
    )
    m_save.side_effect = _stamp_created_at

    resp = _submit(m_serializer_cls, m_keys, 1)

    assert resp.status_code == 202
    assert resp.data["submitted"] == 1
    assert resp.data["batch_id"]


@mock.patch.object(ev, "queued_ahead_of", return_value=0)
@mock.patch.object(ev, "queue_has_room", return_value=(True, 35))
@mock.patch.object(ev, "dispatch_job")
@mock.patch.object(AgentKVJob, "save", autospec=True)
@mock.patch.object(ev, "stage_input", return_value="org/o/agent_kv/j/input.pdf")
@mock.patch.object(ev, "AgentKVConcurrencyLimiter")
@mock.patch.object(ev, "SubmitSerializer")
@mock.patch.object(ev, "check_key_rate", return_value=True)
@mock.patch.object(ev, "get_plugin", return_value=_plugin_with_gate())
@mock.patch.object(AgentKVKey, "objects")
def test_a_batch_beyond_the_ceiling_queues_the_rest_rather_than_refusing_it(
    m_keys, m_plugin, m_rate, m_serializer_cls, m_limiter, m_stage, m_save, m_dispatch
, m_room, m_ahead):
    """The whole reason queueing had to land before multi-file.

    With a ceiling of 2 and a batch of 5, refusing on a full ceiling would
    have rejected three of the five documents at the door.
    """
    m_limiter.acquire_slot.side_effect = [
        SlotDecision(acquired=True, limit_type=None, limit=2),
        SlotDecision(acquired=True, limit_type=None, limit=2),
        SlotDecision(acquired=False, limit_type="organization", limit=2),
        SlotDecision(acquired=False, limit_type="organization", limit=2),
        SlotDecision(acquired=False, limit_type="organization", limit=2),
    ]
    m_save.side_effect = _stamp_created_at

    resp = _submit(m_serializer_cls, m_keys, 5)

    assert resp.status_code == 202
    assert resp.data["accepted"] == 5
    assert [j["queued"] for j in resp.data["jobs"]] == [False, False, True, True, True]
    # Only the two that got a slot were dispatched; a promoter sends the rest.
    assert m_dispatch.call_count == 2
    # ...and only the queued three persist a dispatch payload, which is what
    # keeps a 32-file batch from storing 32 copies of a 256 KiB schema.
    payloads = [c.args[0].dispatch_payload for c in m_save.call_args_list]
    assert [p is not None for p in payloads] == [False, False, True, True, True]


@mock.patch.object(ev, "dispatch_job")
@mock.patch.object(AgentKVJob, "save", autospec=True)
@mock.patch.object(ev, "stage_input", return_value="org/o/a")
@mock.patch.object(ev, "AgentKVConcurrencyLimiter")
@mock.patch.object(ev, "check_key_rate", return_value=True)
@mock.patch.object(ev, "_resolved_adapters", side_effect=lambda entry, key: {})
@mock.patch.object(ev, "get_plugin", return_value=_plugin_with_gate())
@mock.patch.object(AgentKVKey, "objects")
def test_a_bad_file_takes_no_slot_and_the_rest_of_the_batch_runs(
    m_keys, m_plugin, m_adapters, m_rate, m_limiter, m_stage, m_save, m_dispatch
):
    """The whole request, through the real serializer."""
    m_keys.get.return_value = kv_key()
    m_limiter.acquire_slot.return_value = SlotDecision(
        acquired=True, limit_type=None, limit=5
    )
    m_save.side_effect = _stamp_created_at
    req = APIRequestFactory().post(
        "/api/v1/agentic-extract/",
        {
            "files": [SimpleUploadedFile("bad.exe", b"MZ\x00\x00"), _pdf("good.pdf")],
            "extractors": _EXTRACTORS,
        },
        format="multipart",
    )
    req.META["HTTP_AUTHORIZATION"] = "Bearer 123e4567-e89b-12d3-a456-426614174001"

    resp = ev.SubmitView.as_view()(req)

    assert resp.status_code == 202, resp.data
    assert (resp.data["submitted"], resp.data["accepted"]) == (2, 1)
    bad, good = resp.data["jobs"]
    assert "Unsupported file type" in bad["error"]
    assert bad["status"] == "failed"
    assert good["error"] is None
    assert m_limiter.acquire_slot.call_count == 1
    assert m_save.call_count == 1
    assert m_dispatch.call_count == 1


@mock.patch.object(ev, "dispatch_job")
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "save", autospec=True)
@mock.patch.object(ev, "stage_input")
@mock.patch.object(ev, "AgentKVConcurrencyLimiter")
@mock.patch.object(ev, "SubmitSerializer")
@mock.patch.object(ev, "check_key_rate", return_value=True)
@mock.patch.object(ev, "get_plugin", return_value=_plugin_with_gate())
@mock.patch.object(AgentKVKey, "objects")
def test_one_files_staging_failure_does_not_refuse_the_whole_batch(
    m_keys,
    m_plugin,
    m_rate,
    m_serializer_cls,
    m_limiter,
    m_stage,
    m_save,
    m_terminal,
    m_dispatch,
):
    """By the time file 2 fails, file 1 is staged, dispatched and being billed.

    There is nothing to roll back, so refusing the request wholesale would
    leave the caller with no handle for work that is already running. The
    failure is reported in that file's own entry instead, and its slot is
    released.
    """
    m_limiter.acquire_slot.return_value = SlotDecision(
        acquired=True, limit_type=None, limit=5
    )
    m_stage.side_effect = ["org/o/a", OSError("bucket gone"), "org/o/c"]
    m_save.side_effect = _stamp_created_at

    resp = _submit(m_serializer_cls, m_keys, 3)

    assert resp.status_code == 202
    assert resp.data["submitted"] == 3
    assert resp.data["accepted"] == 2
    errors = [j["error"] for j in resp.data["jobs"]]
    assert errors[0] is None and errors[2] is None
    assert errors[1] == ev._NOT_ACCEPTED
    assert resp.data["jobs"][1]["status"] == JobStatus.FAILED.lower()
    # The failed file's slot went back; holding it would shrink the
    # organisation's ceiling by one for the slot's whole TTL.
    assert m_limiter.release.call_count == 1


@mock.patch.object(ev, "dispatch_job")
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "save", autospec=True)
@mock.patch.object(ev, "stage_input", side_effect=OSError("bucket gone"))
@mock.patch.object(ev, "AgentKVConcurrencyLimiter")
@mock.patch.object(ev, "SubmitSerializer")
@mock.patch.object(ev, "check_key_rate", return_value=True)
@mock.patch.object(ev, "get_plugin", return_value=_plugin_with_gate())
@mock.patch.object(AgentKVKey, "objects")
def test_a_batch_where_nothing_was_accepted_is_a_500(
    m_keys,
    m_plugin,
    m_rate,
    m_serializer_cls,
    m_limiter,
    m_stage,
    m_save,
    m_terminal,
    m_dispatch,
):
    """202 would claim work was accepted when none was."""
    m_limiter.acquire_slot.return_value = SlotDecision(
        acquired=True, limit_type=None, limit=5
    )

    resp = _submit(m_serializer_cls, m_keys, 2)

    assert resp.status_code == 500
    assert resp.data["accepted"] == 0
    assert all(j["error"] == ev._NOT_ACCEPTED for j in resp.data["jobs"])


@mock.patch.object(ev, "dispatch_job")
@mock.patch.object(AgentKVJob, "save", autospec=True)
@mock.patch.object(ev, "stage_input", return_value="org/o/agent_kv/j/input.pdf")
@mock.patch.object(ev, "AgentKVConcurrencyLimiter")
@mock.patch.object(ev, "SubmitSerializer")
@mock.patch.object(ev, "check_key_rate", return_value=True)
@mock.patch.object(ev, "get_plugin", return_value=_plugin_with_gate())
@mock.patch.object(AgentKVKey, "objects")
def test_an_unusable_limiter_on_the_first_file_429s_the_whole_request(
    m_keys, m_plugin, m_rate, m_serializer_cls, m_limiter, m_stage, m_save, m_dispatch
):
    """Nothing is accepted yet, so the clean answer is a retryable 429."""
    m_limiter.acquire_slot.return_value = SlotDecision(
        acquired=False, limit_type="unavailable", limit=5
    )

    resp = _submit(m_serializer_cls, m_keys, 3)

    assert resp.status_code == 429
    assert m_save.call_count == 0
    assert m_stage.call_count == 0


@mock.patch.object(ev, "dispatch_job")
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "save", autospec=True)
@mock.patch.object(ev, "stage_input", return_value="org/o/agent_kv/j/input.pdf")
@mock.patch.object(ev, "AgentKVConcurrencyLimiter")
@mock.patch.object(ev, "SubmitSerializer")
@mock.patch.object(ev, "check_key_rate", return_value=True)
@mock.patch.object(ev, "get_plugin", return_value=_plugin_with_gate())
@mock.patch.object(AgentKVKey, "objects")
def test_an_unusable_limiter_mid_batch_fails_that_file_and_keeps_the_rest(
    m_keys,
    m_plugin,
    m_rate,
    m_serializer_cls,
    m_limiter,
    m_stage,
    m_save,
    m_terminal,
    m_dispatch,
):
    """Raising here would hand the caller a 429 and no handle at all.

    File 1 is already dispatched and already costing money by then, so the
    request must still answer 202 with that handle in it.
    """
    m_limiter.acquire_slot.side_effect = [
        SlotDecision(acquired=True, limit_type=None, limit=5),
        SlotDecision(acquired=False, limit_type="unavailable", limit=5),
    ]
    m_save.side_effect = _stamp_created_at

    resp = _submit(m_serializer_cls, m_keys, 2)

    assert resp.status_code == 202
    assert resp.data["accepted"] == 1
    assert resp.data["jobs"][1]["error"] == "Concurrency limiter unavailable"
    # No row for the refused file: it never reached `save`.
    assert m_save.call_count == 1


@mock.patch.object(ev, "dispatch_job")
@mock.patch.object(AgentKVJob, "save", autospec=True)
@mock.patch.object(ev, "stage_input", return_value="org/o/agent_kv/j/input.pdf")
@mock.patch.object(ev, "AgentKVConcurrencyLimiter")
@mock.patch.object(ev, "SubmitSerializer")
@mock.patch.object(ev, "check_key_rate", return_value=True)
@mock.patch.object(ev, "get_plugin", return_value=_plugin_with_gate())
@mock.patch.object(AgentKVKey, "objects")
def test_the_subscription_gate_is_consulted_once_for_the_whole_batch(
    m_keys, m_plugin, m_rate, m_serializer_cls, m_limiter, m_stage, m_save, m_dispatch
):
    """Deliberate: the gate tests the org's SUBSCRIPTION, not units of work.

    `get_subscription` reads one row and `verify_subscription` tests
    is_active / is_paid / end_date against it -- no counter, nothing consumed.
    Calls 2..N would hit the database for an answer identical to call 1. When
    quota admission does land (UN-4216) it will need a COUNT, not a repeated
    boolean, and this test is where that decision gets revisited.
    """
    gate = mock.Mock()
    gate.check.return_value = None
    m_plugin.return_value = {"module": object(), "service_class": lambda: gate}
    m_limiter.acquire_slot.return_value = SlotDecision(
        acquired=True, limit_type=None, limit=5
    )
    m_save.side_effect = _stamp_created_at

    _submit(m_serializer_cls, m_keys, 4)

    assert gate.check.call_count == 1


@mock.patch.object(ev, "dispatch_job")
@mock.patch.object(AgentKVJob, "save", autospec=True)
@mock.patch.object(ev, "stage_input", return_value="org/o/agent_kv/j/input.pdf")
@mock.patch.object(ev, "AgentKVConcurrencyLimiter")
@mock.patch.object(ev, "SubmitSerializer")
@mock.patch.object(ev, "check_key_rate", return_value=True)
@mock.patch.object(ev, "get_plugin", return_value=_plugin_with_gate())
@mock.patch.object(AgentKVKey, "objects")
def test_every_batch_entry_carries_every_key(
    m_keys, m_plugin, m_rate, m_serializer_cls, m_limiter, m_stage, m_save, m_dispatch
):
    """Accepted and failed entries have the SAME key set.

    The discipline `FileExecutionResult` follows on the API-deployment
    endpoint: a caller reads one field per item rather than probing for which
    keys exist on which kind of entry.
    """
    m_limiter.acquire_slot.side_effect = [
        SlotDecision(acquired=True, limit_type=None, limit=5),
        SlotDecision(acquired=False, limit_type="unavailable", limit=5),
    ]
    m_save.side_effect = _stamp_created_at

    resp = _submit(m_serializer_cls, m_keys, 2)

    # `code` is the refusal's code where it has one (a page-cap refusal), and
    # null otherwise -- present on every item all the same.
    expected = {
        "job_id",
        "status",
        "status_url",
        "created_at",
        "queued",
        "error",
        "code",
    }
    assert [set(j) for j in resp.data["jobs"]] == [expected, expected]


# --------------------------------------------------------------------------
# The batch handle
# --------------------------------------------------------------------------


def _authed_get(batch_id):
    req = APIRequestFactory().get(f"/api/v1/agentic-extract/batches/{batch_id}")
    req.META["HTTP_AUTHORIZATION"] = "Bearer 123e4567-e89b-12d3-a456-426614174001"
    return req


def _job_row(batch_id, **over):
    from django.utils import timezone

    job = AgentKVJob(
        id=over.pop("id", uuid.uuid4()),
        batch_id=batch_id,
        extractor="table",
        status=over.pop("status", JobStatus.PENDING),
        created_at=over.pop("created_at", timezone.now()),
    )
    for key, value in over.items():
        setattr(job, key, value)
    return job


@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_the_batch_endpoint_returns_a_status_document_per_job(m_keys, m_jobs):
    """The SAME document `GET /{job_id}` serves, not a reduced summary.

    The point of a batch handle is that the caller kept one id instead of N; a
    summary would send them back to N requests to learn anything useful.
    """
    m_keys.get.return_value = kv_key()
    batch_id = uuid.uuid4()
    rows = [_job_row(batch_id), _job_row(batch_id), _job_row(batch_id)]
    m_jobs.filter.return_value.order_by.return_value = rows

    resp = ev.BatchStatusView.as_view()(_authed_get(batch_id), batch_id=batch_id)

    assert resp.status_code == 200
    assert resp.data["batch_id"] == str(batch_id)
    assert [j["job_id"] for j in resp.data["jobs"]] == [str(r.id) for r in rows]
    # Full status documents: `extractors` is the tell, since a summary would
    # not carry per-extractor stages.
    assert all("extractors" in j for j in resp.data["jobs"])


@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_the_batch_endpoint_is_org_scoped(m_keys, m_jobs):
    """Another org's batch and a batch that never existed are the same 404."""
    key = kv_key()
    m_keys.get.return_value = key
    batch_id = uuid.uuid4()
    m_jobs.filter.return_value.order_by.return_value = []

    resp = ev.BatchStatusView.as_view()(_authed_get(batch_id), batch_id=batch_id)

    # The org predicate is in the query, so another org's batch never reaches
    # the response at all -- and with no rows the answer is the same 404 an
    # unknown batch gets, which is what makes the two indistinguishable.
    m_jobs.filter.assert_called_once_with(
        batch_id=batch_id, organization_id=key.organization_id
    )
    assert resp.status_code == 404


@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_an_unknown_batch_is_a_404(m_keys, m_jobs):
    m_keys.get.return_value = kv_key()
    m_jobs.filter.return_value.order_by.return_value = []

    unknown = uuid.uuid4()
    resp = ev.BatchStatusView.as_view()(_authed_get(unknown), batch_id=unknown)

    assert resp.status_code == 404


@mock.patch.object(AgentKVJob, "objects")
@mock.patch.object(AgentKVKey, "objects")
def test_the_batch_order_breaks_ties_on_id(m_keys, m_jobs):
    """`created_at` alone is not a stable order within one batch.

    All N rows are inserted inside a single request and `auto_now_add` can
    stamp two of them identically, which would make the response order vary
    between calls for no reason the caller could see.
    """
    m_keys.get.return_value = kv_key()
    batch_id = uuid.uuid4()
    m_jobs.filter.return_value.order_by.return_value = [_job_row(batch_id)]

    ev.BatchStatusView.as_view()(_authed_get(batch_id), batch_id=batch_id)

    m_jobs.filter.return_value.order_by.assert_called_once_with("created_at", "id")


# ---------------------------------------------------------------------------
# The result-shaping flags are resolved with the other pre-acceptance gates.
# Resolving them at the `_sync_wait_response` call site instead meant Python
# evaluated them AFTER the accept loop: a typo'd flag answered 400 for a
# document already staged, dispatched and billed, and the body carried no
# `job_id` to cancel or poll with.
# ---------------------------------------------------------------------------


@mock.patch.object(ev, "dispatch_job")
@mock.patch.object(AgentKVJob, "save", autospec=True)
@mock.patch.object(ev, "stage_input", return_value="org/o/agent_kv/j/input.pdf")
@mock.patch.object(ev, "AgentKVConcurrencyLimiter")
@mock.patch.object(ev, "SubmitSerializer")
@mock.patch.object(ev, "check_key_rate", return_value=True)
@mock.patch.object(ev, "get_plugin", return_value=_plugin_with_gate())
@mock.patch.object(AgentKVKey, "objects")
def test_a_malformed_shaping_flag_is_refused_before_anything_is_accepted(
    m_keys, m_plugin, m_rate, m_serializer_cls, m_limiter, m_stage, m_save, m_dispatch
):
    """The spec documents this 400 as "nothing was started and nothing is
    billed". A single-`file` submit mints no batch id, so a 400 carrying no
    `job_id` left a running job with no handle at all.
    """
    m_limiter.acquire_slot.return_value = SlotDecision(
        acquired=True, limit_type=None, limit=5
    )

    resp = _submit(m_serializer_cls, m_keys, 1, query="include_metadata=flase")

    assert resp.status_code == 400
    assert m_save.call_count == 0
    assert m_stage.call_count == 0
    assert not m_dispatch.called
    assert not m_limiter.acquire_slot.called


@mock.patch.object(ev, "dispatch_job")
@mock.patch.object(AgentKVJob, "save", autospec=True)
@mock.patch.object(ev, "stage_input", return_value="org/o/agent_kv/j/input.pdf")
@mock.patch.object(ev, "AgentKVConcurrencyLimiter")
@mock.patch.object(ev, "SubmitSerializer")
@mock.patch.object(ev, "check_key_rate", return_value=True)
@mock.patch.object(ev, "get_plugin", return_value=_plugin_with_gate())
@mock.patch.object(AgentKVKey, "objects")
def test_a_batch_refuses_a_malformed_shaping_flag_too(
    m_keys, m_plugin, m_rate, m_serializer_cls, m_limiter, m_stage, m_save, m_dispatch
):
    """The batch form returned before the flags were ever read, so a typo was
    silently accepted there while the same typo 400'd a single-file submit.
    The parameters are declared on the operation, so one answer for both.
    """
    m_limiter.acquire_slot.return_value = SlotDecision(
        acquired=True, limit_type=None, limit=5
    )

    resp = _submit(m_serializer_cls, m_keys, 3, query="include_metrics=yes-please")

    assert resp.status_code == 400
    assert m_save.call_count == 0
    assert m_stage.call_count == 0
    assert not m_dispatch.called


@mock.patch.object(ev, "dispatch_job")
@mock.patch.object(AgentKVJob, "save", autospec=True)
@mock.patch.object(ev, "stage_input", return_value="org/o/agent_kv/j/input.pdf")
@mock.patch.object(ev, "AgentKVConcurrencyLimiter")
@mock.patch.object(ev, "SubmitSerializer")
@mock.patch.object(ev, "check_key_rate", return_value=True)
@mock.patch.object(ev, "get_plugin", return_value=_plugin_with_gate())
@mock.patch.object(AgentKVKey, "objects")
def test_well_formed_shaping_flags_still_accept_the_submit(
    m_keys, m_plugin, m_rate, m_serializer_cls, m_limiter, m_stage, m_save, m_dispatch
):
    """Moving the gate earlier must not start refusing valid flags."""
    m_limiter.acquire_slot.return_value = SlotDecision(
        acquired=True, limit_type=None, limit=5
    )
    m_save.side_effect = _stamp_created_at

    resp = _submit(m_serializer_cls, m_keys, 2, query="include_metadata=false")

    assert resp.status_code == 202
    assert resp.data["accepted"] == 2


def test_a_submit_with_no_document_is_reported_against_file():
    """`file` is the spelling this endpoint shipped with and the only one a
    pre-batch caller has ever sent, so reporting their forgotten upload under
    `files` named a field they do not use -- and a form-mapping client would
    attach the message to an input that is not there.
    """
    s = SubmitSerializer(data=_form(extractors=_EXTRACTORS))

    assert not s.is_valid()
    assert "file" in s.errors
    assert "files" not in s.errors
    assert "at least one document is required" in str(s.errors["file"])
