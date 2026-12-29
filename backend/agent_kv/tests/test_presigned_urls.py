"""`presigned_urls`: which URLs are allowed, how they are fetched, and when.

Three halves: the URL gate (a 400 at submit, before anything is billed), the
fetch itself (bounds, timeouts, and never echoing a signature), and the view's
ordering -- the concurrency slot is held BEFORE the download, so a caller
cannot pull 32 documents through a worker with no claim on their
organisation's capacity.
"""

import json
import os
from unittest import mock

import django
import time

import traceback

import pytest
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

import requests
import urllib3  # noqa: E402
from django.core.files.uploadedfile import SimpleUploadedFile  # noqa: E402
from django.http import QueryDict  # noqa: E402
from django.test import override_settings  # noqa: E402
from rest_framework.test import APIRequestFactory  # noqa: E402

from agent_kv import execution_views as ev  # noqa: E402
from agent_kv import presigned  # noqa: E402
from agent_kv.execution_serializers import SubmitSerializer  # noqa: E402
from agent_kv.hitl_config import ResolvedHitl  # noqa: E402
from agent_kv.models import AgentKVJob, AgentKVKey, JobStatus  # noqa: E402
from agent_kv.rate_limiter import SlotDecision  # noqa: E402
from agent_kv.tests._factories import kv_key  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")

#: A signature-shaped query string. Nothing in a message or a log line may
#: ever contain it -- that is the whole point of `presigned.sanitized`.
SIG = "X-Amz-Credential=AKIAEXAMPLE&X-Amz-Signature=deadbeefcafe"
URL = f"https://my-bucket.s3.us-east-1.amazonaws.com/invoices/doc.pdf?{SIG}"

TABLE_ADAPTERS = {
    "llm": "11111111-1111-1111-1111-111111111111",
    "lite_llm": "22222222-2222-2222-2222-222222222222",
    "x2text": "33333333-3333-3333-3333-333333333333",
}
_EXTRACTORS = json.dumps(
    [
        {
            "name": "table",
            "keys": {"target_table": "Rent roll"},
            "adapters": TABLE_ADAPTERS,
            "options": {},
        }
    ]
)


def _pdf_bytes() -> bytes:
    with open(os.path.join(FIXTURES, "two_page.pdf"), "rb") as f:
        return f.read()


def _pdf(name="doc.pdf"):
    return SimpleUploadedFile(name, _pdf_bytes(), content_type="application/pdf")


def _form(**fields):
    data = QueryDict(mutable=True)
    for key, value in fields.items():
        data.setlist(key, value if isinstance(value, list) else [value])
    return data


def _errs(s) -> str:
    return json.dumps(s.errors, default=str)


# --------------------------------------------------------------------------
# The URL gate
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "https://s3.amazonaws.com/bucket/doc.pdf",
        "https://my-bucket.s3.amazonaws.com/doc.pdf",
        "https://my-bucket.s3.us-east-1.amazonaws.com/doc.pdf",
        "https://my-bucket.s3-us-west-2.amazonaws.com/doc.pdf",
    ],
)
def test_s3_endpoints_are_allowed(url):
    assert presigned.url_refusal(url) is None


def test_an_explicit_default_port_is_still_an_s3_endpoint():
    """This is the case that makes `hostname` rather than `netloc` load-bearing.

    `netloc` carries the port, so `my-bucket.s3.amazonaws.com:443` does not
    end in `.amazonaws.com` and a perfectly ordinary presigned URL would be
    refused. The userinfo trick in the refusal table below is caught by the
    shared egress guard before the host check runs, so it does not exercise
    this distinction at all.
    """
    assert presigned.url_refusal("https://my-bucket.s3.amazonaws.com:443/doc.pdf") is None


@pytest.mark.parametrize(
    "url,because",
    [
        ("http://my-bucket.s3.amazonaws.com/doc.pdf", "https"),
        ("https://storage.googleapis.com/bucket/doc.pdf", "S3 endpoint"),
        ("https://evil.com/doc.pdf", "S3 endpoint"),
        # `netloc` ends in the allowed suffix; the request goes to evil.com.
        # This is why the host comes from `hostname`, not from `netloc`.
        ("https://s3.amazonaws.com@evil.com/doc.pdf", "("),
        # Not an S3 host even though it is AWS, and not AWS even though it
        # contains "s3" -- the two predicates are independent on purpose.
        ("https://lambda.us-east-1.amazonaws.com/doc.pdf", "S3 endpoint"),
        ("https://s3.amazonaws.com.evil.com/doc.pdf", "S3 endpoint"),
        ("https://127.0.0.1/doc.pdf", "("),
        ("https://localhost/doc.pdf", "("),
    ],
)
def test_everything_else_is_refused(url, because):
    refusal = presigned.url_refusal(url)
    assert refusal is not None
    assert because in refusal


def test_a_refusal_never_contains_the_signature():
    refusal = presigned.url_refusal(f"https://evil.com/doc.pdf?{SIG}")
    assert refusal is not None
    assert "X-Amz-Signature" not in refusal


def test_sanitized_drops_the_query_string():
    assert presigned.sanitized(URL) == (
        "https://my-bucket.s3.us-east-1.amazonaws.com/invoices/doc.pdf"
    )


def test_the_validator_keys_each_refusal_by_index():
    s = SubmitSerializer(
        data=_form(
            presigned_urls=[URL, "https://evil.com/x.pdf", URL],
            extractors=_EXTRACTORS,
        )
    )
    assert not s.is_valid()
    assert set(s.errors["presigned_urls"]) == {1}


def test_urls_alone_make_a_batch_with_nothing_measured_yet():
    s = SubmitSerializer(data=_form(presigned_urls=[URL, URL], extractors=_EXTRACTORS))
    assert s.is_valid(), s.errors
    # A batch, so the batch response shape -- `presigned_urls` has nowhere to
    # report a second document in the flat single-job body.
    assert s.uploads_field == "files"
    assert [spec["url"] for spec in s.file_specs] == [URL, URL]
    # Not yet fetched, so there is nothing to count. The view measures them
    # after it has a slot.
    assert all(spec["upload"] is None for spec in s.file_specs)
    assert all(spec["pages_total"] is None for spec in s.file_specs)


def test_uploads_come_before_urls_in_request_order():
    s = SubmitSerializer(
        data=_form(files=[_pdf("a.pdf")], presigned_urls=[URL], extractors=_EXTRACTORS)
    )
    assert s.is_valid(), s.errors
    assert s.file_specs[0]["upload"] is not None and s.file_specs[0]["url"] is None
    assert s.file_specs[1]["upload"] is None and s.file_specs[1]["url"] == URL


def test_the_cap_counts_uploads_and_urls_together():
    """What the cap bounds is DOCUMENTS per request, not uploads per request.

    Counting them separately would let 32 uploads plus 32 URLs through as 64
    documents and 64 billable jobs.
    """
    cap = SubmitSerializer.MAX_FILES_ALLOWED
    s = SubmitSerializer(
        data=_form(
            files=[_pdf(f"f{i}.pdf") for i in range(cap - 1)],
            presigned_urls=[URL, URL],
            extractors=_EXTRACTORS,
        )
    )
    assert not s.is_valid()
    assert f"{cap + 1} documents were submitted" in _errs(s)


def test_the_legacy_file_field_does_not_combine_with_urls():
    """1 + N documents answered with the flat single-job body is incoherent.

    The flat body has exactly one job in it and nowhere to report the others.
    """
    s = SubmitSerializer(
        data=_form(file=_pdf(), presigned_urls=[URL], extractors=_EXTRACTORS)
    )
    assert not s.is_valid()
    assert "combines with nothing" in _errs(s)


def test_sync_mode_is_refused_once_urls_push_past_one_document():
    s = SubmitSerializer(
        data=_form(
            files=[_pdf()], presigned_urls=[URL], extractors=_EXTRACTORS, timeout="30"
        )
    )
    assert not s.is_valid()
    assert "sync mode needs the `file` field" in _errs(s)


# --------------------------------------------------------------------------
# The fetch
# --------------------------------------------------------------------------


class _FakeResponse:
    def __init__(self, *, status=200, headers=None, chunks=()):
        self.status_code = status
        self.headers = headers or {}
        self._chunks = list(chunks)
        self.chunks_read = 0

        self.read1_calls: list[tuple] = []
        self.raise_on_read = None
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    @property
    def raw(self):
        # `fetch` reads through `resp.raw.read1`, not `iter_content`: the
        # deadline has to be evaluated per SOCKET READ, and
        # `iter_content(chunk_size=N)` blocks until a full N bytes are
        # assembled while every read resets the socket timeout. This fake
        # models `read1`'s contract -- return what has arrived, which may be
        # less than asked for, and b"" at EOF.
        return self

    def read1(self, amt=None, decode_content=None):
        # Both arguments RECORDED and `amt` HONOURED. Accepting and discarding
        # them let two mutations survive the whole suite: dropping
        # `decode_content=True` (a gzip-encoded body is then written to the
        # temp file still compressed and the MIME gate refuses the caller's
        # valid PDF -- the exact consequence `presigned.py` says the argument
        # is there for), and dropping `_CHUNK_BYTES` (real `read1(None)`
        # returns everything buffered, so the running byte count sees one
        # large read instead of <=1 MiB increments and the refuse-before-much-
        # is-on-disk property is gone). Honouring `amt` is what lets a body
        # larger than the ceiling arrive in more than one read, as it would in
        # production.
        self.read1_calls.append((amt, decode_content))
        if self.raise_on_read is not None:
            raise self.raise_on_read
        if not self._chunks:
            return b""
        self.chunks_read += 1
        head = self._chunks.pop(0)
        if amt is not None and len(head) > amt:
            self._chunks.insert(0, head[amt:])
            return head[:amt]
        return head


def _get(resp):
    return mock.patch.object(presigned.requests, "get", return_value=resp)


def test_a_fetched_document_comes_back_as_an_upload_named_from_the_path():
    body = _pdf_bytes()
    resp = _FakeResponse(headers={"Content-Length": str(len(body))}, chunks=[body])
    with _get(resp) as m_get:
        upload = presigned.fetch(URL)
    try:
        assert upload.name == "doc.pdf"
        assert upload.size == len(body)
        # Rewound, because every reader after this starts at the beginning.
        assert upload.tell() == 0
        assert upload.read() == body
        # Spilled to disk, not held in the worker's heap: 32 documents at the
        # 50 MB cap would be 1.6 GB per request in memory.
        assert upload.temporary_file_path()
    finally:
        upload.close()
    # No redirects, and separate connect/read timeouts.
    assert m_get.call_args.kwargs["allow_redirects"] is False
    assert m_get.call_args.kwargs["timeout"] == (5, 30)
    assert m_get.call_args.kwargs["stream"] is True


@override_settings(AGENT_KV_MAX_FILE_SIZE_MB=1)
def test_an_honest_content_length_is_refused_before_a_byte_is_read():
    resp = _FakeResponse(
        headers={"Content-Length": str(2 * 1024 * 1024)}, chunks=[b"x" * 1024]
    )
    with _get(resp), pytest.raises(presigned.PresignedFetchError) as exc:
        presigned.fetch(URL)
    assert "1MB limit" in exc.value.message
    # The point of the pre-check: nothing was downloaded at all.
    assert resp.chunks_read == 0


@override_settings(AGENT_KV_MAX_FILE_SIZE_MB=1)
def test_a_body_that_declares_nothing_is_still_bounded():
    """A chunked response has no `Content-Length`, so the running count is
    the only check standing between the caller and an unbounded download."""
    resp = _FakeResponse(chunks=[b"x" * (1024 * 1024)] * 3)
    with _get(resp), pytest.raises(presigned.PresignedFetchError) as exc:
        presigned.fetch(URL)
    assert "1MB limit" in exc.value.message
    # Stopped at the first chunk that crossed the bound, not after all three.
    assert resp.chunks_read == 2


@override_settings(AGENT_KV_MAX_FILE_SIZE_MB=1)
def test_a_lying_content_length_is_caught_by_the_running_count():
    resp = _FakeResponse(
        headers={"Content-Length": "10"}, chunks=[b"x" * (1024 * 1024)] * 3
    )
    with _get(resp), pytest.raises(presigned.PresignedFetchError):
        presigned.fetch(URL)


def test_a_non_integer_content_length_falls_through_to_the_running_count():
    body = _pdf_bytes()
    resp = _FakeResponse(headers={"Content-Length": "banana"}, chunks=[body])
    with _get(resp):
        upload = presigned.fetch(URL)
    try:
        assert upload.size == len(body)
    finally:
        upload.close()


@pytest.mark.parametrize("status", [301, 302, 307, 403, 404, 500])
def test_only_http_200_is_accepted(status):
    """`raise_for_status()` alone passes a 3xx through.

    With redirects disabled the "document" would then be the redirect page's
    body -- refused later for its content type, with a message that says
    nothing about the redirect that actually happened.
    """
    resp = _FakeResponse(status=status, chunks=[b"<html>moved</html>"])
    with _get(resp), pytest.raises(presigned.PresignedFetchError) as exc:
        presigned.fetch(URL)
    assert f"HTTP {status}" in exc.value.message


def test_a_timeout_is_reported_as_one():
    with mock.patch.object(
        presigned.requests, "get", side_effect=requests.ConnectTimeout("boom")
    ), pytest.raises(presigned.PresignedFetchError) as exc:
        presigned.fetch(URL)
    assert "timed out" in exc.value.message


def test_a_transport_failure_is_described_by_class_not_by_its_text():
    """`str(exc)` from `requests` can quote the request URL, signature included."""
    with mock.patch.object(
        presigned.requests,
        "get",
        side_effect=requests.ConnectionError(f"failed for url: {URL}"),
    ), pytest.raises(presigned.PresignedFetchError) as exc:
        presigned.fetch(URL)
    assert "ConnectionError" in exc.value.message
    assert "X-Amz-Signature" not in exc.value.message


@pytest.mark.parametrize(
    "failure",
    [
        requests.ConnectTimeout(f"HTTPSConnectionPool: Max retries exceeded with url: {URL}"),
        requests.ConnectionError(f"HTTPSConnectionPool: Max retries exceeded with url: {URL}"),
    ],
    ids=["connect-timeout", "connection-error"],
)
def test_the_signature_cannot_reach_a_log_through_the_exception_chain(failure):
    """The message is clean, and so is `__cause__` -- both halves are needed.

    `middleware/exception.py` logs `traceback.format_exc()` at ERROR on a path
    not gated on DEBUG, and a traceback renders the chained cause. urllib3's
    own text for these two embeds `Max retries exceeded with url:
    /<key>?X-Amz-Signature=...`, so `raise ... from exc` put the customer's
    complete live presigned URL into our logs -- the bearer credential itself,
    written there by any customer whose S3 endpoint hiccups.

    Asserting only on `.message` passes with the chain restored, which is why
    this walks the chain instead. Fails if either raise goes back to
    `from exc`.
    """
    with mock.patch.object(
        presigned.requests, "get", side_effect=failure
    ), pytest.raises(presigned.PresignedFetchError) as exc:
        presigned.fetch(URL)

    assert "X-Amz-Signature" not in exc.value.message
    # Rendered the way the middleware renders it -- `traceback.format_exc()`
    # on the live exception -- rather than by walking the chain by hand. The
    # distinction is the whole point: `from None` leaves `__context__` set and
    # only clears `__cause__`, so a hand-walk that reads `__context__` finds
    # the signature and reports a leak that no log line can actually contain.
    # A real traceback honours `__suppress_context__` and stops.
    rendered = "".join(
        traceback.format_exception(type(exc.value), exc.value, exc.value.__traceback__)
    )
    assert "X-Amz-Signature" not in rendered, rendered
    assert exc.value.__cause__ is None
    assert exc.value.__suppress_context__


@pytest.mark.parametrize(
    "failure",
    [
        {"status": 404, "chunks": []},
        {"headers": {"Content-Length": str(500 * 1024 * 1024)}, "chunks": []},
    ],
)
def test_no_refusal_leaks_the_signature(failure):
    with _get(_FakeResponse(**failure)), pytest.raises(
        presigned.PresignedFetchError
    ) as exc:
        presigned.fetch(URL)
    assert "X-Amz-Signature" not in exc.value.message
    assert "X-Amz-Credential" not in exc.value.message


def test_a_refused_fetch_leaves_no_temporary_file_behind():
    """Nothing else will delete it: this file was not created by Django's
    upload handling, so it is not in the request's cleanup."""
    created = []
    real = presigned.TemporaryUploadedFile

    def _track(*args, **kwargs):
        f = real(*args, **kwargs)
        created.append(f)
        return f

    resp = _FakeResponse(status=404)
    with mock.patch.object(presigned, "TemporaryUploadedFile", _track), _get(resp):
        with pytest.raises(presigned.PresignedFetchError):
            presigned.fetch(URL)

    assert len(created) == 1
    assert not os.path.exists(created[0].file.name)


# --------------------------------------------------------------------------
# The view: slot first, then download
# --------------------------------------------------------------------------


def _plugin_with_gate(denial=None):
    gate = mock.Mock()
    gate.check.return_value = denial
    return {"module": object(), "service_class": lambda: gate}


def _authed_post():
    req = APIRequestFactory().post("/api/v1/agentic-extract/", {}, format="multipart")
    req.META["HTTP_AUTHORIZATION"] = "Bearer 123e4567-e89b-12d3-a456-426614174001"
    return req


def _mock_serializer(m_cls, specs):
    instance = m_cls.return_value
    instance.is_valid.return_value = True
    instance.validated_data = {
        "files": [s["upload"] for s in specs if s["upload"] is not None],
        "extractors": [
            {
                "name": "table",
                "keys": {"target_table": "Rent roll"},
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
    instance.uploads_field = "files"
    instance.file_specs = specs
    return instance


def _url_spec(url=URL):
    return {"upload": None, "url": url, "pages_total": None, "pages_selected": None}


def _stamp_created_at(job, *a, **kw):
    from django.utils import timezone

    job.created_at = timezone.now()


@mock.patch.object(ev, "dispatch_job")
@mock.patch.object(AgentKVJob, "save", autospec=True)
@mock.patch.object(ev, "stage_input", return_value="org/o/agent_kv/j/input.pdf")
@mock.patch.object(ev.presigned, "fetch")
@mock.patch.object(ev, "AgentKVConcurrencyLimiter")
@mock.patch.object(ev, "SubmitSerializer")
@mock.patch.object(ev, "check_key_rate", return_value=True)
@mock.patch.object(ev, "get_plugin", return_value=_plugin_with_gate())
@mock.patch.object(AgentKVKey, "objects")
def test_the_slot_is_taken_before_the_download(
    m_keys,
    m_plugin,
    m_rate,
    m_serializer_cls,
    m_limiter,
    m_fetch,
    m_stage,
    m_save,
    m_dispatch,
):
    """Downloading first would let a caller pull 32 documents through this
    worker with no claim on their organisation's capacity -- a bandwidth and
    memory cost with no ceiling in front of it.

    The REST deployment view fetches first, but only because it already holds
    the uploaded bytes by then; `mcp_server/tools/execution.py` takes the slot
    first and is the ordering copied here.
    """
    order = []
    m_keys.get.return_value = kv_key()
    _mock_serializer(m_serializer_cls, [_url_spec()])
    m_limiter.acquire_slot.side_effect = lambda *a, **k: (
        order.append("slot") or SlotDecision(acquired=True, limit_type=None, limit=5)
    )
    # `**kwargs` because submit now passes a batch-wide `batch_deadline`; the
    # assertion below checks it arrives rather than just tolerating it.
    m_fetch.side_effect = lambda url, **kwargs: (order.append("fetch") or _pdf())
    m_save.side_effect = _stamp_created_at

    resp = ev.SubmitView.as_view()(_authed_post())

    assert resp.status_code == 202
    assert order == ["slot", "fetch"]
    # The shared budget reaches the fetch: without it each file restarts its
    # own 60s clock and a 32-file batch has no aggregate bound at all.
    assert m_fetch.call_args.kwargs.get("batch_deadline") is not None


@mock.patch.object(ev, "dispatch_job")
@mock.patch.object(AgentKVJob, "save", autospec=True)
@mock.patch.object(ev, "stage_input", return_value="org/o/agent_kv/j/input.pdf")
@mock.patch.object(ev.presigned, "fetch")
@mock.patch.object(ev, "AgentKVConcurrencyLimiter")
@mock.patch.object(ev, "SubmitSerializer")
@mock.patch.object(ev, "check_key_rate", return_value=True)
@mock.patch.object(ev, "get_plugin", return_value=_plugin_with_gate())
@mock.patch.object(AgentKVKey, "objects")
def test_a_fetched_document_gets_its_page_count_onto_the_row(
    m_keys,
    m_plugin,
    m_rate,
    m_serializer_cls,
    m_limiter,
    m_fetch,
    m_stage,
    m_save,
    m_dispatch,
):
    """The serializer could not measure it; there was nothing to measure yet.

    `pages_total` is what metering and the status document report, so a
    presigned job with a NULL count would look like an Excel job.
    """
    m_keys.get.return_value = kv_key()
    _mock_serializer(m_serializer_cls, [_url_spec()])
    m_limiter.acquire_slot.return_value = SlotDecision(
        acquired=True, limit_type=None, limit=5
    )
    m_fetch.return_value = _pdf()
    m_save.side_effect = _stamp_created_at

    ev.SubmitView.as_view()(_authed_post())

    assert m_save.call_args_list[0].args[0].pages_total == 2


@mock.patch.object(ev, "dispatch_job")
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "save", autospec=True)
@mock.patch.object(ev, "stage_input", return_value="org/o/agent_kv/j/input.pdf")
@mock.patch.object(ev.presigned, "fetch")
@mock.patch.object(ev, "AgentKVConcurrencyLimiter")
@mock.patch.object(ev, "SubmitSerializer")
@mock.patch.object(ev, "check_key_rate", return_value=True)
@mock.patch.object(ev, "get_plugin", return_value=_plugin_with_gate())
@mock.patch.object(AgentKVKey, "objects")
def test_a_failed_fetch_is_that_documents_error_and_releases_its_slot(
    m_keys,
    m_plugin,
    m_rate,
    m_serializer_cls,
    m_limiter,
    m_fetch,
    m_stage,
    m_save,
    m_terminal,
    m_dispatch,
):
    """The URL passed validation; the signature expired between then and now.

    Reported with the reason so the caller can tell a bad signature from a bad
    document, and the slot goes back -- holding it would shrink the
    organisation's ceiling by one for the slot's whole TTL.
    """
    m_keys.get.return_value = kv_key()
    _mock_serializer(m_serializer_cls, [_url_spec(), _url_spec()])
    m_limiter.acquire_slot.return_value = SlotDecision(
        acquired=True, limit_type=None, limit=5
    )
    m_fetch.side_effect = [
        _pdf(),
        presigned.PresignedFetchError("Fetching https://b/doc.pdf returned HTTP 403"),
    ]
    m_save.side_effect = _stamp_created_at

    resp = ev.SubmitView.as_view()(_authed_post())

    assert resp.status_code == 202
    assert resp.data["accepted"] == 1
    assert "HTTP 403" in resp.data["jobs"][1]["error"]
    assert resp.data["jobs"][1]["status"] == JobStatus.FAILED.lower()
    # No row for the refused document, and its slot released.
    assert m_save.call_count == 1
    assert m_limiter.release.call_count == 1


@mock.patch.object(ev, "dispatch_job")
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "save", autospec=True)
@mock.patch.object(ev, "stage_input", return_value="org/o/agent_kv/j/input.pdf")
@mock.patch.object(ev.presigned, "fetch")
@mock.patch.object(ev, "AgentKVConcurrencyLimiter")
@mock.patch.object(ev, "SubmitSerializer")
@mock.patch.object(ev, "check_key_rate", return_value=True)
@mock.patch.object(ev, "get_plugin", return_value=_plugin_with_gate())
@mock.patch.object(AgentKVKey, "objects")
def test_a_fetched_document_runs_the_same_gates_as_an_upload(
    m_keys,
    m_plugin,
    m_rate,
    m_serializer_cls,
    m_limiter,
    m_fetch,
    m_stage,
    m_save,
    m_terminal,
    m_dispatch,
):
    """A URL is a way of handing over a document, not a way around §6.1.

    The content type is read from the BYTES, so a `.pdf` path serving an
    executable is refused exactly as an uploaded one is -- and the message
    names the URL, minus its query string, because in a batch the index alone
    would not say which URL it was.
    """
    m_keys.get.return_value = kv_key()
    _mock_serializer(m_serializer_cls, [_url_spec()])
    m_limiter.acquire_slot.return_value = SlotDecision(
        acquired=True, limit_type=None, limit=5
    )
    m_fetch.return_value = SimpleUploadedFile("doc.pdf", b"MZ\x00\x00" * 64)

    resp = ev.SubmitView.as_view()(_authed_post())

    assert resp.status_code == 500  # nothing was accepted
    error = resp.data["jobs"][0]["error"]
    assert "does not match its '.pdf' extension" in error
    assert presigned.sanitized(URL) in error
    assert "X-Amz-Signature" not in error
    assert m_stage.call_count == 0


@mock.patch.object(ev, "dispatch_job")
@mock.patch.object(AgentKVJob, "save", autospec=True)
@mock.patch.object(ev, "stage_input", return_value="org/o/agent_kv/j/input.pdf")
@mock.patch.object(ev.presigned, "fetch")
@mock.patch.object(ev, "AgentKVConcurrencyLimiter")
@mock.patch.object(ev, "SubmitSerializer")
@mock.patch.object(ev, "check_key_rate", return_value=True)
@mock.patch.object(ev, "get_plugin", return_value=_plugin_with_gate())
@mock.patch.object(AgentKVKey, "objects")
def test_the_temporary_file_is_dropped_once_the_document_is_staged(
    m_keys,
    m_plugin,
    m_rate,
    m_serializer_cls,
    m_limiter,
    m_fetch,
    m_stage,
    m_save,
    m_dispatch,
):
    """`stage_input` has already copied the bytes to the bucket by then, and
    dispatch needs only `input_ref` -- so there is nothing left to read."""
    m_keys.get.return_value = kv_key()
    _mock_serializer(m_serializer_cls, [_url_spec()])
    m_limiter.acquire_slot.return_value = SlotDecision(
        acquired=True, limit_type=None, limit=5
    )
    fetched = mock.Mock(name="fetched", size=1024)
    fetched.name = "doc.pdf"
    m_fetch.return_value = fetched
    m_save.side_effect = _stamp_created_at

    with mock.patch.object(ev, "validated_upload"), mock.patch.object(
        ev, "page_counts", return_value=(2, 2)
    ):
        resp = ev.SubmitView.as_view()(_authed_post())

    assert resp.status_code == 202
    fetched.close.assert_called_once_with()


@mock.patch.object(ev, "dispatch_job")
@mock.patch.object(AgentKVJob, "mark_terminal", return_value=True)
@mock.patch.object(AgentKVJob, "save", autospec=True)
@mock.patch.object(ev, "stage_input", return_value="org/o/agent_kv/j/input.pdf")
@mock.patch.object(ev.presigned, "fetch")
@mock.patch.object(ev, "AgentKVConcurrencyLimiter")
@mock.patch.object(ev, "SubmitSerializer")
@mock.patch.object(ev, "check_key_rate", return_value=True)
@mock.patch.object(ev, "get_plugin", return_value=_plugin_with_gate())
@mock.patch.object(AgentKVKey, "objects")
def test_a_document_refused_after_being_fetched_is_still_dropped(
    m_keys,
    m_plugin,
    m_rate,
    m_serializer_cls,
    m_limiter,
    m_fetch,
    m_stage,
    m_save,
    m_terminal,
    m_dispatch,
):
    """Otherwise a batch of 32 refused documents leaks 32 temporary files."""
    m_keys.get.return_value = kv_key()
    _mock_serializer(m_serializer_cls, [_url_spec()])
    m_limiter.acquire_slot.return_value = SlotDecision(
        acquired=True, limit_type=None, limit=5
    )
    fetched = mock.Mock(name="fetched", size=1024)
    fetched.name = "doc.exe"
    fetched.read.return_value = b"MZ\x00\x00"
    m_fetch.return_value = fetched

    resp = ev.SubmitView.as_view()(_authed_post())

    assert resp.status_code == 500
    assert "Unsupported file type" in resp.data["jobs"][0]["error"]
    fetched.close.assert_called_once_with()


@mock.patch.object(ev, "dispatch_job")
@mock.patch.object(AgentKVJob, "save", autospec=True)
@mock.patch.object(ev, "stage_input", return_value="org/o/agent_kv/j/input.pdf")
@mock.patch.object(ev.presigned, "fetch")
@mock.patch.object(ev, "AgentKVConcurrencyLimiter")
@mock.patch.object(ev, "SubmitSerializer")
@mock.patch.object(ev, "check_key_rate", return_value=True)
@mock.patch.object(ev, "get_plugin", return_value=_plugin_with_gate())
@mock.patch.object(AgentKVKey, "objects")
def test_an_uploaded_document_is_never_closed_by_this_code(
    m_keys,
    m_plugin,
    m_rate,
    m_serializer_cls,
    m_limiter,
    m_fetch,
    m_stage,
    m_save,
    m_dispatch,
):
    """It belongs to the request, which closes it. Closing it here would also
    close it for anything later in the request that still holds it."""
    m_keys.get.return_value = kv_key()
    upload = mock.Mock(name="upload", size=1024)
    upload.name = "doc.pdf"
    _mock_serializer(
        m_serializer_cls,
        [{"upload": upload, "url": None, "pages_total": 2, "pages_selected": 2}],
    )
    m_limiter.acquire_slot.return_value = SlotDecision(
        acquired=True, limit_type=None, limit=5
    )
    m_save.side_effect = _stamp_created_at

    ev.SubmitView.as_view()(_authed_post())

    assert m_fetch.call_count == 0
    assert upload.close.call_count == 0


def test_a_trickling_server_is_refused_by_the_wall_clock_deadline():
    """`_TIMEOUTS`' read timeout is PER-READ, so every chunk resets it.

    A server dripping one byte at a time trips neither that timeout nor the
    size cap, and the concurrency slot is taken BEFORE the download, so the
    hold lasted the whole fetch -- up to SLOT_TTL_SECONDS (6h). Five such
    submits held an organisation's whole default ceiling; with
    AGENT_KV_GLOBAL_CONCURRENT_LIMIT set the same members sit in the platform
    set, so one tenant could starve every other.

    Simulated by advancing a fake clock as chunks arrive, so the test proves
    the deadline without sleeping.
    """
    clock = {"t": 1000.0}
    resp = _FakeResponse(chunks=[b"x"] * 50)

    def tick():
        # Two seconds per chunk: never a stall, so the read timeout cannot
        # fire, which is exactly the case the deadline exists for.
        clock["t"] += 2.0
        return clock["t"]

    with mock.patch.object(presigned.time, "monotonic", side_effect=tick), _get(resp):
        with pytest.raises(presigned.PresignedFetchError) as exc:
            presigned.fetch(URL)

    assert "exceeded" in str(exc.value)
    # Refused part-way, not after reading the whole body.
    assert resp.chunks_read < 50


def test_a_prompt_fetch_is_not_refused_by_the_deadline():
    """The guard must not fire on an ordinary transfer: 50 MiB needs well
    under a second at any plausible S3 throughput.
    """
    resp = _FakeResponse(chunks=[b"abc", b"def"])

    with _get(resp):
        upload = presigned.fetch(URL)

    assert upload.size == 6


def test_the_success_log_does_not_carry_the_object_key(caplog):
    """`sanitized()` strips the QUERY -- where a presigned URL's credential
    lives -- but the object KEY is in the path, and an object key routinely
    carries the customer's own filename. That belongs in an error the caller
    reads, not in a log line retained for every successful fetch.
    """
    import logging

    resp = _FakeResponse(chunks=[b"abc"])
    url = (
        "https://acme-invoices.s3.amazonaws.com/2026/legal/"
        "Acme-vs-Globex-settlement.pdf?X-Amz-Signature=deadbeef"
    )

    with caplog.at_level(logging.INFO, logger=presigned.logger.name), _get(resp):
        presigned.fetch(url)

    assert "Acme-vs-Globex-settlement" not in caplog.text
    assert "deadbeef" not in caplog.text
    # The host is still there, which is what an operator needs. Asserted
    # against the logged ARGUMENTS rather than `in caplog.text`: equality on a
    # whole argument pins that the host was logged as the host, where a
    # substring of the formatted line would also be satisfied by the host
    # appearing inside some longer string -- a path or a query among them,
    # which is the very thing this test exists to rule out.
    # Counted, not `in`: `x in list_of_args` is equality already, but CodeQL
    # reads any `<host literal> in <expr>` as substring sanitization and
    # py/incomplete-url-substring-sanitization is a BLOCKING check, so the
    # pattern cannot be used here whatever it means. `count(...) == 1` says the
    # stronger thing anyway -- logged exactly once, as a whole argument.
    logged_args = [a for r in caplog.records for a in (r.args or ())]
    assert logged_args.count("acme-invoices.s3.amazonaws.com") == 1


def test_an_error_message_may_still_name_the_path():
    """The caller owns the URL they sent, so echoing its path back to THEM is
    how they identify which of 32 URLs failed. Only the credential is removed.
    """
    url = "https://acme.s3.amazonaws.com/a/b/invoice-42.pdf?X-Amz-Signature=deadbeef"

    safe = presigned.sanitized(url)

    assert "invoice-42.pdf" in safe
    assert "deadbeef" not in safe


# ---------------------------------------------------------------------------
# The two `read1` arguments, and the urllib3 errors reading `resp.raw` can
# raise. Both are consequences of moving off `iter_content`: that iterator was
# what bounded each read AND what translated urllib3's body-phase exceptions
# into `requests` ones. Reading the raw stream does neither for us.
# ---------------------------------------------------------------------------
def test_each_read_is_bounded_and_decoded():
    """`_CHUNK_BYTES` and `decode_content=True` are both load-bearing.

    Without the ceiling the running byte count sees one large read instead of
    <=1 MiB increments, so a body that lies about its `Content-Length` is only
    caught after all of it is on disk. Without `decode_content` the stream is
    the undecoded one, and a `Content-Encoding: gzip` object is written
    compressed and then refused by the MIME gate as not being a PDF.
    """
    # Sized FROM the ceiling, not from a guessed byte count: at a 1 MiB
    # `_CHUNK_BYTES` a 220 KB body arrives in a single read and the bound is
    # unobservable, which is how the original fake passed while discarding it.
    head = _pdf_bytes()
    body = head + b"\0" * (presigned._CHUNK_BYTES * 3)
    resp = _FakeResponse(headers={"Content-Length": str(len(body))}, chunks=[body])
    with _get(resp):
        upload = presigned.fetch(URL)
    try:
        assert resp.read1_calls, "fetch never called read1"
        for amt, decode_content in resp.read1_calls:
            assert amt == presigned._CHUNK_BYTES
            assert decode_content is True
        # More than one read, because the fake now honours `amt` -- which is
        # what makes the ceiling observable at all.
        assert len(resp.read1_calls) > 2
    finally:
        upload.close()


@pytest.mark.parametrize(
    "exc,expected",
    [
        (urllib3.exceptions.ReadTimeoutError(None, URL, "timed out"), "timed out"),
        (urllib3.exceptions.ProtocolError("connection broken"), "ProtocolError"),
        (urllib3.exceptions.DecodeError("bad gzip"), "DecodeError"),
    ],
)
def test_a_urllib3_body_error_is_reported_as_a_fetch_failure(exc, expected):
    """These are not `requests.RequestException` subclasses.

    `iter_content` wrapped them; `resp.raw.read1` does not, so before they were
    caught here they escaped `fetch()` into `_accept_one_file`'s generic
    `except Exception`. The caller was told "Job could not be accepted" rather
    than that the fetch failed, and every flaky S3 read logged a full
    traceback as a backend fault.
    """
    body = _pdf_bytes()
    resp = _FakeResponse(headers={"Content-Length": str(len(body))}, chunks=[body])
    resp.raise_on_read = exc
    with _get(resp):
        with pytest.raises(presigned.PresignedFetchError) as caught:
            presigned.fetch(URL)
    assert expected in str(caught.value)


def test_the_whole_submit_shares_one_fetch_budget():
    """`_DEADLINE_SECONDS` bounds ONE fetch; submit does up to 32 of them.

    Each fetch restarted its own 60s clock, so 32 origins trickling just inside
    that bound held one worker thread for ~32 minutes -- against a gunicorn
    worker count far below 32, and with nothing above this layer bounding it:
    the rows are not yet saved so no sweep sees them, and the slot is already
    held per file.

    Asserted by passing a batch deadline that has ALREADY expired, which is the
    state a late file in a slow batch is in.
    """
    fake = _FakeResponse(
        headers={"Content-Type": "application/pdf"}, chunks=[b"x" * 16]
    )
    with mock.patch.object(presigned.requests, "get", return_value=fake) as m_get:
        with pytest.raises(presigned.PresignedFetchError) as exc:
            presigned.fetch(
                "https://b.s3.amazonaws.com/k.pdf",
                batch_deadline=time.monotonic() - 1,
            )

    # THE ASSERTION THAT SEPARATES THE TWO GUARDS, and the whole point of the
    # pre-request one. The in-loop check raises a message carrying both
    # substrings below, so without this line the test passed identically with
    # the pre-request refusal deleted -- and the cost it exists to avoid is
    # exactly the round trip this proves was never made. A 32-URL submit
    # against a stalling origin otherwise pays 31 further connect + header
    # round trips, holding a worker ~21 min against a 180s budget.
    m_get.assert_not_called()

    # Names the budget that was actually exceeded: a caller told "exceeded 60s"
    # for a file whose own fetch had barely started cannot act on it.
    assert str(presigned._BATCH_DEADLINE_SECONDS) in str(exc.value)
    assert "whole submit" in str(exc.value)


def test_a_fresh_batch_budget_does_not_shorten_a_single_fetch():
    """The batch bound is a ceiling, not a replacement.

    `min(own, batch)` is only correct if a batch deadline further out than the
    per-fetch one leaves that fetch's own 60s intact -- otherwise every first
    file in a batch would inherit the batch's remaining time as its own.
    """
    fake = _FakeResponse(
        headers={"Content-Type": "application/pdf"}, chunks=[b"%PDF-1.4 " + b"x" * 16]
    )
    with mock.patch.object(presigned.requests, "get", return_value=fake):
        upload = presigned.fetch(
            "https://b.s3.amazonaws.com/k.pdf",
            batch_deadline=time.monotonic() + presigned._BATCH_DEADLINE_SECONDS,
        )
    assert upload.size > 0


# ---------------------------------------------------------------------------
# The multi-extractor path's ordering, which is a SECOND copy of the rule the
# test above pins for the single-file path -- and which had it backwards: the
# document was fetched at the top of `_accept_multi`, before any slot existed,
# so a caller naming two extractors could pull documents through this worker
# with no claim on their organisation's capacity at all.
# ---------------------------------------------------------------------------
def _multi_v():
    """Validated data naming two extractors, which is what routes to `_accept_multi`."""
    return {
        "files": [],
        "extractors": [
            {"name": "table", "keys": {"target_table": "Rent roll"}, "adapters": {}},
            {"name": "kv", "keys": {"keys": []}, "adapters": {}},
        ],
        "page_start": 1,
        "page_end": None,
        "extraction_priority": "text",
        "timeout": 0,
        "tags": [],
        "custom_data": None,
        "webhook_url": "",
        "hitl_queue_name": "",
        "hitl_rules": None,
    }


@mock.patch.object(ev, "_entry_options", return_value={})
@mock.patch.object(ev, "promote_after_release")
@mock.patch.object(ev, "_document_for")
@mock.patch.object(ev, "AgentKVConcurrencyLimiter")
def test_a_multi_extractor_submit_takes_its_slot_before_the_download(
    m_limiter, m_document_for, m_promote, m_options
):
    """Same rule as the single-file path above, on the path that broke it.

    Asserted through a refused fetch rather than a completed submit: the
    release is only reachable if the slot was taken FIRST, so moving the
    acquisition back below the fetch makes `release` unreachable and fails
    this -- which a happy-path ordering assertion alone would not, since it
    needs the whole staging and dispatch path mocked out to reach.
    """
    order = []
    m_limiter.acquire_slot.side_effect = lambda *a, **k: (
        order.append("slot") or SlotDecision(acquired=True, limit_type=None, limit=5)
    )

    def _refuse(*a, **k):
        order.append("fetch")
        raise presigned.PresignedFetchError("the signature has expired")

    m_document_for.side_effect = _refuse

    from rest_framework.exceptions import ValidationError

    with pytest.raises(ValidationError) as caught:
        ev._accept_multi(
            agent_kv_key=kv_key(),
            org_id="o",
            v=_multi_v(),
            hitl=ResolvedHitl(queue_name="", rules=None, ttl_hours=None),
            spec={"upload": None, "url": URL, "pages_total": None},
        )

    assert order == ["slot", "fetch"]
    # The reason reaches the caller rather than becoming a bare 500.
    assert "signature" in str(caught.value)
    # And the slot does not sit held for SLOT_TTL_SECONDS: no row exists for it,
    # so no finalize, cancel or sweep would ever release it.
    assert m_limiter.release.call_count == 1
    assert m_limiter.release.call_args.args[1] == m_limiter.acquire_slot.call_args.args[1]
    m_promote.assert_called_once()


# ---------------------------------------------------------------------------
# A signed link whose path does not end in a file extension
# ---------------------------------------------------------------------------
def _fetched_document(url, name, content):
    """`_document_for` on a fetched document called `name`."""
    v = {"page_start": 1, "page_end": None}
    with mock.patch.object(
        presigned, "fetch", return_value=SimpleUploadedFile(name, content)
    ):
        return ev._document_for(_url_spec(url), v)


@pytest.mark.parametrize("name", ["3f2a9c", "invoice.v2"])
def test_a_link_without_an_extension_is_accepted_by_its_content(name):
    upload, error = _fetched_document(URL, name, _pdf_bytes())
    assert error is None
    # Staging and the page count both read the extension off the name.
    assert upload.name == f"{name}.pdf"


def test_an_excel_link_without_an_extension_is_accepted_too():
    with open(os.path.join(FIXTURES, "table.xlsx"), "rb") as f:
        upload, error = _fetched_document(URL, "3f2a9c", f.read())
    assert error is None
    assert upload.name == "3f2a9c.xlsx"


def test_a_link_without_an_extension_is_refused_when_its_content_is():
    _, error = _fetched_document(URL, "3f2a9c", b"MZ\x00\x00" * 64)
    assert "Unsupported file type" in error


def test_a_supported_extension_still_has_to_match_the_content():
    _, error = _fetched_document(URL, "sheet.xlsx", _pdf_bytes())
    assert "does not match its '.xlsx' extension" in error


def test_a_link_to_a_key_ending_in_a_slash_can_be_fetched():
    fake = _FakeResponse(headers={}, chunks=[_pdf_bytes()])
    with mock.patch.object(presigned.requests, "get", return_value=fake):
        upload = presigned.fetch("https://b.s3.amazonaws.com/folder/")
    assert upload.name == "presigned-document"
