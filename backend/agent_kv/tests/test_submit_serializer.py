"""Submit-serializer rules, exercised mostly through the `table` extractor.

Both extractors are routed (`EXTRACTOR_ROUTES`), but the request-level rules --
file type, size, page cap, page range, timeout, the extractor-scoped wire
format -- are the same for either, so most cases here name `table` and drive
them through that one.

The `kv` cases that do exist carry
`@override_settings(AGENT_KV_KV_EXTRACTOR_ENABLED=True)`: routing `kv` is not
the same as accepting it, and the production default is off until a deployment
states that its fleet drains `celery_executor_agentic_kv`.

`KVOptionsSerializer` is additionally tested *directly*, which is how it was
covered while `kv` was unroutable and remains the cheaper way to exercise the
option grammar without building a whole submit.
"""

import hashlib
import io
import json
import os
import struct
import zipfile
from unittest import mock

import django
import pytest
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from django.conf import settings  # noqa: E402
from django.core.files.uploadedfile import (  # noqa: E402
    SimpleUploadedFile,
    TemporaryUploadedFile,
)
from django.http import QueryDict  # noqa: E402
from django.test import override_settings  # noqa: E402
from rest_framework import serializers  # noqa: E402

from agent_kv.constants import TABLE_EXTRACTOR_NAME, V1_EXTRACTOR_NAME  # noqa: E402
from agent_kv.execution_serializers import (  # noqa: E402
    DepthGuardedJSONField,
    ExtractorSerializer,
    KVOptionsSerializer,
    SubmitSerializer,
    reject_unstorable_json,
)

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")

#: The table extractor's `keys`: the thing being asked for is a table, named.
TABLE_KEYS = {"target_table": "Rent roll"}


def _pdf_upload(name="doc.pdf"):
    with open(os.path.join(FIXTURES, "two_page.pdf"), "rb") as f:
        return SimpleUploadedFile(name, f.read(), content_type="application/pdf")


# Fields that describe the REQUEST rather than an extractor (spec §7.1).
# Anything else passed to _data() is routed into the table extractor's options,
# so each test still reads as "submit with this one thing changed".
_JOB_LEVEL = {
    "file",
    "extractors",
    "page_start",
    "page_end",
    "extraction_priority",
    "timeout",
    "tags",
    "custom_data",
    "webhook_url",
    # Job-level, not per-extractor: the review push is a property of the job,
    # not of one extractor's options.
    "hitl_queue_name",
    "hitl_rules",
    "hitl_packet_id",
}


#: The platform adapters a `table` submit must name. All three are REQUIRED --
#: the engine needs two LLMs and an OCR source, and this API resolves them from
#: the caller's own adapter instances rather than from operator env vars.
#: Ownership and type are checked in the VIEW against the Bearer key's org
#: (`execution_views._resolved_adapters`); the serializer only checks shape, so
#: these can be any UUIDs here.
TABLE_ADAPTERS = {
    "llm": "11111111-1111-1111-1111-111111111111",
    "lite_llm": "22222222-2222-2222-2222-222222222222",
    "x2text": "33333333-3333-3333-3333-333333333333",
}


@pytest.fixture(autouse=True)
def _review_app_present():
    """These tests describe a deployment that can evaluate review rules.

    `AGENT_KV_HITL_ENABLED` says the feature is wanted; the review app being
    installed is the other half, and it is not installed in this repo's test
    environment at all. Without this, every `hitl_rules` submit below would
    be refused by the availability probe rather than by the thing the test is
    about. `test_rules_are_refused_when_the_evaluator_is_absent` patches it
    the other way, which is the case this stands in for the absence of.
    """
    with mock.patch("agent_kv.hitl.rules_gate_available", return_value=True):
        yield


def _data(**over):
    """Build a submit payload in the extractor-scoped wire format (§7.0)."""
    keys = over.pop("keys", TABLE_KEYS)
    adapters = over.pop("adapters", TABLE_ADAPTERS)
    options = {k: over.pop(k) for k in list(over) if k not in _JOB_LEVEL}
    d = {
        "file": _pdf_upload(),
        "extractors": json.dumps(
            [
                {
                    "name": "table",
                    "keys": keys,
                    "adapters": adapters,
                    "options": options,
                }
            ]
        ),
    }
    d.update(over)
    return d


#: `_data()` builds a `table` extractor. Conditions address the per-key audit
#: entries only `kv` returns, so a conditions test must submit `kv` or it is
#: testing the refusal rather than the rule.
_KV_SCHEMA = {"keys": {"invoice_total": {"description": "the total"}}}


def _kv_data(**over):
    d = _data(**over)
    d["extractors"] = json.dumps(
        [{"name": "kv", "keys": _KV_SCHEMA, "adapters": TABLE_ADAPTERS, "options": {}}]
    )
    return d


def _errs(s):
    """All validation errors as one string.

    Per-extractor failures surface nested under `extractors`, so asserting on a
    specific top-level key would just be asserting on DRF's nesting shape rather
    than on the rejection actually happening.
    """
    return str(s.errors)


def _defaults(m):
    """Set every AGENT_KV_* attribute the serializer reads to its production default."""
    m.AGENT_KV_MAX_FILE_SIZE_MB = 50
    m.AGENT_KV_MAX_PAGES = 100
    m.AGENT_KV_MAX_SCHEMA_BYTES = 262_144
    m.AGENT_KV_MAX_CALCULATIONS_BYTES = 20_000
    m.AGENT_KV_MAX_TIMEOUT_SECONDS = 300
    m.AGENT_KV_CALCULATIONS_ENABLED = False
    m.AGENT_KV_STRUCTURED_OUTPUT_ENABLED = False
    # Production default. `kv` is routed but not accepted until a deployment
    # says its fleet drains the queue -- see `enabled_extractors()`.
    m.AGENT_KV_KV_EXTRACTOR_ENABLED = False


# ---------------------------------------------------------------------------
# The routing this deployment actually ships
# ---------------------------------------------------------------------------
@override_settings(AGENT_KV_KV_EXTRACTOR_ENABLED=True)
def test_a_kv_submit_is_accepted_through_the_same_endpoint():
    """One API, one selector: `extractors[].name` picks the engine.

    This is the whole of the feature. The payload differs from a `table` submit
    in three places -- the name, a schema-shaped `keys` instead of
    `{"target_table": ...}`, and KV's own options -- and in nothing else: same
    endpoint, same file part, same staging, same page cap, same adapters block.

    It replaces `test_a_kv_submit_is_refused_at_the_serializer`, which asserted
    the 400 that stood while the engine shipped on its own branch and nothing
    drained `celery_executor_agentic_kv`. That refusal was never the intended
    end state; it was load-bearing for exactly as long as the queue was
    undrained, and `test_queue_wiring_is_derived.py` now derives that
    precondition from `EXTRACTOR_ROUTES` on every run.
    """
    s = SubmitSerializer(
        data=_data(
            extractors=json.dumps(
                [
                    {
                        "name": "kv",
                        "keys": {"total": {"description": "Grand total"}},
                        "adapters": TABLE_ADAPTERS,
                        "options": {"qa": False},
                    }
                ]
            )
        )
    )
    assert s.is_valid(), _errs(s)
    entry = s.validated_data["extractors"][0]
    assert entry["name"] == "kv"
    assert entry["options"]["qa"] is False


@override_settings(AGENT_KV_KV_EXTRACTOR_ENABLED=True)
def test_a_kv_submit_without_adapters_is_refused_at_submit():
    """The KV executor requires all three roles
    (`agentic_kv.constants.ParamKeys.REQUIRED_ADAPTERS`) and fails the job
    naming whichever is missing. That failure costs a concurrency slot and the
    staging it already billed, so the same requirement is enforced here, before
    any of that -- the same bargain the table extractor already made.
    """
    s = SubmitSerializer(
        data=_data(
            extractors=json.dumps(
                [{"name": "kv", "keys": {"total": {"description": "Grand total"}}}]
            )
        )
    )
    assert not s.is_valid()
    errs = _errs(s)
    assert "llm" in errs and "x2text" in errs


def test_both_extractors_are_supported():
    from agent_kv.execution_serializers import SUPPORTED_EXTRACTORS

    assert set(SUPPORTED_EXTRACTORS) == {"kv", "table"}


# ---------------------------------------------------------------------------
# Request-level rules, exercised through the extractor this deployment serves
# ---------------------------------------------------------------------------
def test_valid_submit_counts_pages_and_defaults_its_options():
    s = SubmitSerializer(data=_data())
    assert s.is_valid(), s.errors
    assert s.file_specs[0]["pages_total"] == 2
    entry = s.validated_data["extractors"][0]
    assert entry["name"] == "table"
    assert entry["keys"]["target_table"] == "Rent roll"
    assert entry["options"]["number_format"] == "US"
    assert entry["options"]["enable_header_mapping"] is False


def test_a_table_entry_without_a_target_table_is_rejected():
    """`target_table` is the engine's one required extraction parameter; the
    caller's actual mistake is not naming the table.
    """
    s = SubmitSerializer(data=_data(keys={}))
    assert not s.is_valid()
    assert "target_table" in _errs(s)


def test_disallowed_extension_rejected():
    bad = SimpleUploadedFile("doc.exe", b"MZ", content_type="application/x-dos")
    s = SubmitSerializer(data=_data(file=bad))
    assert not s.is_valid()
    assert "file" in s.errors


def _fixture_upload(fixture, name, content_type="application/octet-stream"):
    with open(os.path.join(FIXTURES, fixture), "rb") as f:
        return SimpleUploadedFile(name, f.read(), content_type=content_type)


def _zip_bytes(members):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members:
            z.writestr(name, data)
    return buf.getvalue()


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(_zip_bytes([("payload.txt", b"hello")]), id="zip"),
        pytest.param(b"MZ\x90\x00" + b"\x00" * 60 + b"PE\x00\x00", id="executable"),
        pytest.param(b"<html><script>alert(1)</script></html>", id="html"),
    ],
)
def test_content_that_is_not_a_pdf_is_rejected_despite_its_pdf_name(body):
    """The extension and the declared content type are the caller's claim; a
    file renamed `.pdf` must be refused on what its bytes are (CASA 5.2.1).
    """
    spoofed = SimpleUploadedFile("doc.pdf", body, content_type="application/pdf")
    s = SubmitSerializer(data=_data(file=spoofed))
    assert not s.is_valid()
    assert "does not match its '.pdf' extension" in str(s.errors["file"])


def test_a_pdf_renamed_to_a_spreadsheet_extension_is_rejected():
    s = SubmitSerializer(data=_data(file=_pdf_upload(name="doc.xlsx")))
    assert not s.is_valid()
    assert "does not match its '.xlsx' extension" in str(s.errors["file"])


@pytest.mark.parametrize(
    "fixture,name",
    [("table.xlsx", "table.xlsx"), ("table.xls", "table.xls")],
)
def test_real_spreadsheets_pass_the_content_check(fixture, name):
    # `table.xls` reads as a wrapper type from its first 8 KiB (`CDFV2` or
    # `x-ole-storage`, depending on the libmagic version), like real-world
    # workbooks do, so this also covers the path re-classification.
    s = SubmitSerializer(data=_data(file=_fixture_upload(fixture, name)))
    assert s.is_valid(), s.errors
    assert s.validated_data["files"][0].tell() == 0


def test_an_xlsx_whose_content_types_member_is_not_first_still_passes():
    """Such a package reads as `application/zip` from a sample, so it is
    identified from its declared main part instead.
    """
    with zipfile.ZipFile(os.path.join(FIXTURES, "table.xlsx")) as src:
        members = [(n, src.read(n)) for n in src.namelist()]
    members.sort(key=lambda m: m[0] == "[Content_Types].xml")
    upload = SimpleUploadedFile("table.xlsx", _zip_bytes(members))
    s = SubmitSerializer(data=_data(file=upload))
    assert s.is_valid(), s.errors


def _metadata_first_xlsx():
    """The `table.xlsx` fixture laid out as some carriers' exporters write it:
    declaration members first, then `docProps/` and a large `customXml/`
    item, then `xl/`. libmagic names a package only when the main part's
    directory is among its first few members, so it calls this one
    "Microsoft OOXML", which has no MIME -- `application/octet-stream`.
    """
    with zipfile.ZipFile(os.path.join(FIXTURES, "table.xlsx")) as src:
        members = {n: src.read(n) for n in src.namelist()}
    members["customXml/item1.xml"] = (
        b'<?xml version="1.0"?><root>' + b"<v>0</v>" * 1750 + b"</root>"
    )
    order = [
        "[Content_Types].xml",
        "_rels/.rels",
        "docProps/app.xml",
        "docProps/core.xml",
    ]
    order.append("customXml/item1.xml")
    order += sorted(n for n in members if n.startswith("xl/"))
    assert set(order) == set(members)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name in order:
            stored = name.startswith("customXml/")
            z.writestr(
                name,
                members[name],
                compress_type=zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED,
            )
    return buf.getvalue()


def test_an_xlsx_libmagic_calls_octet_stream_still_passes(tmp_path):
    """Such a package used to be refused: only a file libmagic called
    `application/zip` was opened to find its main part.
    """
    from agent_kv import execution_serializers

    body = _metadata_first_xlsx()
    path = tmp_path / "table.xlsx"
    path.write_bytes(body)
    # The precondition, so this fails on a classifier that opens only zips.
    assert (
        execution_serializers.magic.from_file(str(path), mime=True)
        == "application/octet-stream"
    )

    upload = SimpleUploadedFile(
        "table.xlsx", body, content_type="application/octet-stream"
    )
    s = SubmitSerializer(data=_data(file=upload))
    assert s.is_valid(), s.errors
    assert s.validated_data["files"][0].tell() == 0


def test_an_octet_stream_file_that_is_not_a_zip_is_still_rejected():
    """Opening an octet-stream file as a zip finds nothing, so it stays refused."""
    # Hash output: no format's magic, so "data" on every libmagic build.
    body = b"".join(hashlib.sha256(bytes([i])).digest() for i in range(128))
    s = SubmitSerializer(data=_data(file=SimpleUploadedFile("table.xlsx", body)))
    assert not s.is_valid()
    assert "does not match its '.xlsx' extension" in str(s.errors["file"])


def _ooxml_shaped_zip_with_patched_headers(local_offset, central_offset, value):
    """A zip naming the OOXML declaration members, with one header field set
    in every local and central entry -- `zipfile` will not write these itself.
    """
    body = bytearray(
        _zip_bytes([("[Content_Types].xml", b"<x/>"), ("_rels/.rels", b"<x/>")])
    )
    for signature, offset in (
        (b"PK\x03\x04", local_offset),
        (b"PK\x01\x02", central_offset),
    ):
        at = 0
        while (at := body.find(signature, at)) != -1:
            body[at + offset : at + offset + 2] = struct.pack("<H", value)
            at += len(signature)
    return bytes(body)


def _ooxml_shaped_zip_with_corrupt_declaration():
    """A zip naming the OOXML declaration members, whose deflated
    `[Content_Types].xml` data is overwritten so `zlib` cannot inflate it.
    """
    body = bytearray(
        _zip_bytes([("[Content_Types].xml", b"<Types/>" * 512), ("_rels/.rels", b"<x/>")])
    )
    name_length, extra_length = struct.unpack("<HH", body[26:30])
    data_at = 30 + name_length + extra_length
    body[data_at : data_at + 4] = b"\xff\xff\xff\xff"
    return bytes(body)


@pytest.mark.parametrize(
    "body",
    [
        # Corrupt deflate data: reading the member raises `zlib.error`.
        pytest.param(_ooxml_shaped_zip_with_corrupt_declaration(), id="corrupt-data"),
        # General-purpose flag bit 0: `zipfile` raises RuntimeError on open.
        pytest.param(_ooxml_shaped_zip_with_patched_headers(6, 8, 0x1), id="encrypted"),
        # Compression method 99: `zipfile` raises NotImplementedError on open.
        pytest.param(
            _ooxml_shaped_zip_with_patched_headers(8, 10, 99), id="unknown-compression"
        ),
    ],
)
def test_an_unreadable_package_is_a_file_error_not_a_server_error(body):
    upload = SimpleUploadedFile("table.xlsx", body)
    s = SubmitSerializer(data=_data(file=upload))
    assert not s.is_valid()
    assert "does not match its '.xlsx' extension" in str(s.errors["file"])


def test_any_error_reading_the_package_is_a_file_error():
    # A truncated stream raises EOFError, and the next archive quirk will
    # raise something else; none of them may surface as a 500.
    upload = SimpleUploadedFile(
        "table.xlsx", _ooxml_shaped_zip_with_patched_headers(6, 8, 0x0)
    )
    with mock.patch(
        "agent_kv.execution_serializers.identify_zip_container",
        side_effect=EOFError("truncated"),
    ):
        s = SubmitSerializer(data=_data(file=upload))
        assert not s.is_valid()
    assert "does not match its '.xlsx' extension" in str(s.errors["file"])


def test_a_large_upload_is_classified_from_its_temporary_file():
    """Uploads over Django's memory limit arrive as temp files; the wrapper
    re-classification reads that path rather than spilling a second copy.
    """
    with open(os.path.join(FIXTURES, "table.xls"), "rb") as f:
        body = f.read()
    upload = TemporaryUploadedFile(
        "table.xls", "application/vnd.ms-excel", len(body), None
    )
    upload.write(body)
    upload.seek(0)
    try:
        from agent_kv import execution_serializers

        with mock.patch.object(
            execution_serializers.magic,
            "from_file",
            wraps=execution_serializers.magic.from_file,
        ) as from_file:
            s = SubmitSerializer(data=_data(file=upload))
            assert s.is_valid(), s.errors
        from_file.assert_called_once_with(upload.temporary_file_path(), mime=True)
    finally:
        upload.close()


def test_oversize_file_rejected():
    with mock.patch("agent_kv.execution_serializers.settings") as m:
        _defaults(m)
        m.AGENT_KV_MAX_FILE_SIZE_MB = 0
        s = SubmitSerializer(data=_data())
        assert not s.is_valid()
        assert "file" in s.errors


def test_page_cap_rejected():
    """No range given, so the whole document is the selection."""
    with mock.patch("agent_kv.execution_serializers.settings") as m:
        _defaults(m)
        m.AGENT_KV_MAX_PAGES = 1
        s = SubmitSerializer(data=_data())
        assert not s.is_valid()
        assert "pages" in str(s.errors).lower()


def _blank_pdf_upload(pages: int, name="long.pdf"):
    """A real PDF of `pages` empty pages, built by hand (no PDF library needed)."""
    objs = ["<< /Type /Catalog /Pages 2 0 R >>"]
    kids = " ".join(f"{3 + i} 0 R" for i in range(pages))
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {pages} >>")
    objs += ["<< /Type /Page /Parent 2 0 R /MediaBox [0 0 72 72] >>"] * pages
    out = b"%PDF-1.4\n"
    offsets = []
    for n, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n{body}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += (
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n"
    ).encode()
    return SimpleUploadedFile(name, out, content_type="application/pdf")


def test_page_cap_default_is_500():
    """Reads the real settings module: no fixture sets the cap here."""
    assert settings.AGENT_KV_MAX_PAGES == 500


def test_a_500_page_pdf_is_accepted_and_501_refused():
    """With the default cap, not a fixture's: 500 pages pass, 501 do not."""
    ok = SubmitSerializer(data=_data(file=_blank_pdf_upload(500)))
    assert ok.is_valid(), ok.errors
    assert ok.file_specs[0]["pages_total"] == 500
    over = SubmitSerializer(data=_data(file=_blank_pdf_upload(501)))
    assert not over.is_valid()
    assert "Document has 501 pages; max is 500" in str(over.errors)


def test_the_cap_counts_the_WHOLE_document_even_for_a_one_page_range():
    """A page range does not reduce what is OCR'd, so it must not reduce the cap.

    This test previously asserted the opposite, on the premise that "one page
    of a two-page document is one page of OCR". The engine disagrees: it
    renders every page (`convert_pdf_to_images(file_content, dir)`) and OCRs
    the whole file -- `X2Text.process` takes `input_file_path` and no range --
    then `load_pages(starting_page=, ending_page=)` filters which rendered
    pages the agents read. A range selects what is EXTRACTED, never what is
    scanned or billed.

    It also disagreed with the worker, which refuses on `pages_total`, so the
    caller got a 202, a slot and a staged upload before being failed anyway.
    Caught in review on #2317 / unstract-cloud#1828; the Greptile finding the
    old version cited had the same false premise.
    """
    with mock.patch("agent_kv.execution_serializers.settings") as m:
        _defaults(m)
        m.AGENT_KV_MAX_PAGES = 1
        s = SubmitSerializer(data=_data(page_start=1, page_end=1))

        assert not s.is_valid()
        assert "Document has 2 pages" in _errs(s)
        assert "does not reduce this" in _errs(s)


def test_an_open_ended_range_is_capped_at_the_last_page():
    """`page_end` past the end selects to the end, it does not inflate the count.

    `pages_selected` is still computed and still correct -- it is the honest
    count of what will be extracted, and the refusal message uses it. It is
    simply not what the cap compares against.
    """
    with mock.patch("agent_kv.execution_serializers.settings") as m:
        _defaults(m)
        m.AGENT_KV_MAX_PAGES = 2
        s = SubmitSerializer(data=_data(page_start=2, page_end=999))
        assert s.is_valid(), s.errors
        assert s.file_specs[0]["pages_selected"] == 1
        assert s.file_specs[0]["pages_total"] == 2


def test_the_submit_cap_and_the_worker_cap_compare_the_same_quantity():
    """The cross-repo half of the bug, pinned so the two cannot drift again.

    `dispatch.py` sends `pages_total` and `max_pages`; the cloud worker
    refuses when `pages_total > max_pages`. If this side ever caps something
    else, a submit it accepts is one the worker rejects -- after the 202,
    after the slot, after the upload.
    """
    with mock.patch("agent_kv.execution_serializers.settings") as m:
        _defaults(m)
        m.AGENT_KV_MAX_PAGES = 1
        s = SubmitSerializer(data=_data(page_start=1, page_end=2))

        assert not s.is_valid()
        # Same comparison the worker makes: measured document pages vs the cap.
        assert "Document has 2 pages" in _errs(s)


def test_page_start_past_the_end_of_the_document_is_rejected():
    """Otherwise the selection is empty and the job runs over nothing, billed."""
    s = SubmitSerializer(data=_data(page_start=5))
    assert not s.is_valid()
    assert "past the end" in _errs(s)


def test_extraction_priority_defaults_to_text():
    s = SubmitSerializer(data=_data())
    assert s.is_valid(), s.errors
    assert s.validated_data["extraction_priority"] == "text"


def test_extraction_priority_image_is_accepted():
    s = SubmitSerializer(data=_data(extraction_priority="image"))
    assert s.is_valid(), s.errors
    assert s.validated_data["extraction_priority"] == "image"


def test_an_unknown_extraction_priority_is_rejected():
    s = SubmitSerializer(data=_data(extraction_priority="vision"))
    assert not s.is_valid()
    assert "extraction_priority" in s.errors


@override_settings(AGENT_KV_KV_EXTRACTOR_ENABLED=True)
@pytest.mark.parametrize("name", ["kv", "table"])
def test_extraction_priority_inside_options_is_pointed_at_the_top_level(name):
    """It is job-wide, so an extractor's options refuse it with a clear reason."""
    if name == "kv":
        entry = {"name": "kv", "keys": _KV_SCHEMA, "adapters": TABLE_ADAPTERS}
    else:
        entry = {"name": "table", "keys": TABLE_KEYS, "adapters": TABLE_ADAPTERS}
    entry["options"] = {"extraction_priority": "image"}
    s = SubmitSerializer(data=_data(extractors=json.dumps([entry])))
    assert not s.is_valid()
    assert "top-level submit field" in _errs(s)


def test_extractors_not_json_rejected():
    s = SubmitSerializer(data=_data(extractors="{not json"))
    assert not s.is_valid()
    assert "extractors" in s.errors


#: Nesting depth that makes CPython's JSON scanner give up. NOT
#: `sys.getrecursionlimit()`: the C scanner keeps its own accounting and
#: swallows 2000 levels without complaint -- a first cut of the test below
#: used that and passed against the UNFIXED code, which is the whole failure
#: mode these tests exist to catch. 100k levels is 200 KB, comfortably inside
#: the 256 KiB `AGENT_KV_MAX_SCHEMA_BYTES` cap, and the test asserts both of
#: those facts rather than trusting this comment.
_JSON_OVERFLOW_DEPTH = 100_000


def test_deeply_nested_extractors_is_a_400_not_a_500():
    """`RecursionError` is a RuntimeError, so the ValueError/TypeError clause
    around `json.loads` never caught it and the request 500'd on an input the
    caller controls entirely. Reported by Greptile on PR #2317.
    """
    nested = "[" * _JSON_OVERFLOW_DEPTH + "]" * _JSON_OVERFLOW_DEPTH

    # The payload has to stay INSIDE the byte cap, or this proves only that
    # the cap works -- which it already did.
    assert len(nested.encode()) < settings.AGENT_KV_MAX_SCHEMA_BYTES
    # And it has to actually trip the decoder, or the test passes for the
    # wrong reason on a future interpreter that parses it happily.
    with pytest.raises(RecursionError):
        json.loads(nested)

    s = SubmitSerializer(data=_data(extractors=nested))

    assert not s.is_valid()
    assert "extractors" in s.errors


def test_timeout_bounds():
    s = SubmitSerializer(data=_data(timeout=301))
    assert not s.is_valid()
    s2 = SubmitSerializer(data=_data(timeout=0))
    assert s2.is_valid(), s2.errors


def test_page_range_validation():
    s = SubmitSerializer(data=_data(page_start=5, page_end=2))
    assert not s.is_valid()


def test_unreadable_pdf_is_field_error_and_stream_is_rewound():
    # A PDF header, so the content check passes and pdfplumber is what refuses.
    body = b"%PDF-1.4\nnot a pdf"
    bad = SimpleUploadedFile("doc.pdf", body, content_type="application/pdf")
    s = SubmitSerializer(data=_data(file=bad))
    assert not s.is_valid()
    assert "Unreadable PDF" in str(s.errors["file"])
    # The `finally: f.seek(0)` in validate() must run on the error path too,
    # so a downstream reader (e.g. the view persisting the upload) still sees
    # the whole stream from the start.
    assert bad.tell() == 0
    assert bad.read() == body


# ---------------------------------------------------------------------------
# Extractor-scoped wire format (spec §7.0/§7.1). These rules exist so a caller
# learns immediately that something is unsupported, rather than having the
# request quietly run as something other than what they asked for.
# ---------------------------------------------------------------------------
def test_unknown_extractor_name_rejected():
    s = SubmitSerializer(
        data=_data(extractors=json.dumps([{"name": "bogus", "keys": TABLE_KEYS}]))
    )
    assert not s.is_valid()
    assert "unknown extractor" in _errs(s)


def test_the_same_extractor_twice_is_rejected():
    """Results and stages are keyed by extractor name, so a repeat has nowhere to go."""
    two = [
        {"name": "table", "keys": TABLE_KEYS, "adapters": TABLE_ADAPTERS},
        {"name": " table ", "keys": TABLE_KEYS, "adapters": TABLE_ADAPTERS},
    ]
    s = SubmitSerializer(data=_data(extractors=json.dumps(two)))
    assert not s.is_valid()
    # Compared after trimming: " table " is `table`.
    assert "each extractor may appear once per job" in _errs(s)


def test_more_entries_than_extractors_is_refused_before_any_is_compiled():
    many = [{"name": "kv", "keys": {}}] * 50
    with mock.patch.object(
        ExtractorSerializer, "is_valid", side_effect=AssertionError("compiled")
    ):
        s = SubmitSerializer(data=_data(extractors=json.dumps(many)))
        assert not s.is_valid()
    assert "one of each" in _errs(s)


@override_settings(AGENT_KV_KV_EXTRACTOR_ENABLED=True)
def test_kv_and_table_together_are_accepted():
    both = [
        {"name": "kv", "keys": _KV_SCHEMA["keys"], "adapters": TABLE_ADAPTERS},
        {"name": "table", "keys": TABLE_KEYS, "adapters": TABLE_ADAPTERS},
    ]
    s = SubmitSerializer(data=_data(extractors=json.dumps(both)))
    assert s.is_valid(), _errs(s)
    assert [e["name"] for e in s.validated_data["extractors"]] == ["kv", "table"]


@override_settings(AGENT_KV_KV_EXTRACTOR_ENABLED=True)
def test_extractors_of_one_job_must_share_the_ocr_adapter():
    """The document is OCR'd once and shared; a second adapter would OCR it again."""
    other = {**TABLE_ADAPTERS, "x2text": "99999999-9999-4999-8999-999999999999"}
    both = [
        {"name": "kv", "keys": _KV_SCHEMA["keys"], "adapters": TABLE_ADAPTERS},
        {"name": "table", "keys": TABLE_KEYS, "adapters": other},
    ]
    s = SubmitSerializer(data=_data(extractors=json.dumps(both)))
    assert not s.is_valid()
    assert "same x2text adapter" in _errs(s)


@override_settings(
    AGENT_KV_KV_EXTRACTOR_ENABLED=True, AGENT_KV_PLATFORM_MODELS_ENABLED=True
)
def test_kv_on_platform_ocr_beside_table_with_its_own_ocr_says_how_to_fix_it():
    """`kv` names no x2text (platform OCR) while `table` names one: refused, and the
    message tells the caller to name that same x2text in the `kv` entry.
    """
    both = [
        {"name": "kv", "keys": _KV_SCHEMA["keys"]},
        {"name": "table", "keys": TABLE_KEYS, "adapters": TABLE_ADAPTERS},
    ]
    s = SubmitSerializer(data=_data(extractors=json.dumps(both)))
    assert not s.is_valid()
    errs = _errs(s)
    assert "same x2text adapter" in errs
    assert "names none" in errs
    assert "platform OCR" in errs


@override_settings(AGENT_KV_KV_EXTRACTOR_ENABLED=True)
def test_the_language_models_may_differ_between_extractors():
    other = {**TABLE_ADAPTERS, "llm": "99999999-9999-4999-8999-999999999999"}
    both = [
        {"name": "kv", "keys": _KV_SCHEMA["keys"], "adapters": TABLE_ADAPTERS},
        {"name": "table", "keys": TABLE_KEYS, "adapters": other},
    ]
    s = SubmitSerializer(data=_data(extractors=json.dumps(both)))
    assert s.is_valid(), _errs(s)


def test_empty_or_non_list_extractors_rejected():
    for bad in ("[]", '{"name": "table"}', '"table"'):
        s = SubmitSerializer(data=_data(extractors=bad))
        assert not s.is_valid(), bad
        assert "non-empty JSON array" in _errs(s)


def test_unknown_option_is_rejected_not_silently_dropped():
    """DRF drops unknown fields by default; for per-extractor options that would
    mean a typo'd or misaddressed knob silently changing what the job runs.
    """
    s = SubmitSerializer(data=_data(number_formatt="EU"))  # typo for `number_format`
    assert not s.is_valid()
    assert "unknown options for extractor 'table'" in _errs(s)
    assert "number_formatt" in _errs(s)


def test_a_kv_option_on_a_table_entry_is_rejected():
    """The cross-extractor case the per-extractor serializers exist for: `qa`
    is a KV pipeline knob and means nothing to the table engine. Dropped
    silently, the caller would believe they had turned something off.
    """
    s = SubmitSerializer(data=_data(qa=False))
    assert not s.is_valid()
    assert "unknown options for extractor 'table'" in _errs(s)
    assert "qa" in _errs(s)


def test_old_flat_format_is_no_longer_accepted():
    """Hard switch (§7.1): the pre-§7.0 shape has no alias. A caller still
    sending the flat form must get a clear 400, not a job that silently ran
    with default options.
    """
    s = SubmitSerializer(
        data={
            "file": _pdf_upload(),
            "keys": json.dumps(TABLE_KEYS),
            "number_format": "EU",
        }
    )
    assert not s.is_valid()
    assert "extractors" in s.errors  # the now-required field is missing


def test_unknown_key_on_the_extractor_entry_is_rejected():
    """`options` rejects unknowns; the entry itself must too.

    DRF drops unrecognised keys, so a near-miss like `option` (singular) for
    `options` would be discarded whole: `options` defaults to {}, the job runs
    with every default, and the caller gets a 202 with no sign their
    configuration was ignored.
    """
    s = SubmitSerializer(
        data=_data(
            extractors=json.dumps(
                [{"name": "table", "keys": TABLE_KEYS, "option": {"number_format": "EU"}}]
            )
        )
    )
    assert not s.is_valid()
    assert "unknown keys on extractor entry" in _errs(s)
    assert "option" in _errs(s)


# ---------------------------------------------------------------------------
# KVOptionsSerializer, tested directly.
#
# Reached through a real submit now that `kv` is routable (see
# `test_a_kv_submit_is_accepted_through_the_same_endpoint`); these exercise the
# serializer directly because its rules are easier to state one at a time than
# through a multipart payload.
#
# This section was written while the class was DORMANT -- `kv` was unroutable,
# so nothing reached it through a submit -- on the reasoning that dormant and
# untested is how a one-line re-enable turns into a regression. That one line
# has now been added, and these tests are why it was one line.
# ---------------------------------------------------------------------------
def _kv_options(**over):
    s = KVOptionsSerializer(data=over)
    return s


def test_kv_options_default_qa_and_challenge_on():
    with mock.patch("agent_kv.execution_serializers.settings") as m:
        _defaults(m)
        s = _kv_options()
        assert s.is_valid(), s.errors
        assert s.validated_data["qa"] is True
        assert s.validated_data["challenge"] is True
        assert s.validated_data["extraction_mode"] == "whole-doc"


def test_kv_calculations_rejected_when_disabled():
    with mock.patch("agent_kv.execution_serializers.settings") as m:
        _defaults(m)
        m.AGENT_KV_CALCULATIONS_ENABLED = False
        s = _kv_options(calculations="annualize rent")
        assert not s.is_valid()
        assert "not available" in str(s.errors)


def test_kv_calculations_accepted_when_enabled():
    with mock.patch("agent_kv.execution_serializers.settings") as m:
        _defaults(m)
        m.AGENT_KV_CALCULATIONS_ENABLED = True
        assert _kv_options(calculations="annualize rent").is_valid()


def test_kv_calculations_cap():
    # AGENT_KV_CALCULATIONS_ENABLED must be mocked True here: real settings
    # default it False, so an unmocked run hits the feature-gate branch (a
    # different error) instead of the byte-size cap this test is named for.
    with mock.patch("agent_kv.execution_serializers.settings") as m:
        _defaults(m)
        m.AGENT_KV_CALCULATIONS_ENABLED = True
        s = _kv_options(calculations="x" * 30_000)
        assert not s.is_valid()
        assert "calculations" in str(s.errors)
        assert "20000 bytes" in str(s.errors)


def test_kv_key_notes_takes_a_form_with_its_own_copies_of_each_field():
    with mock.patch("agent_kv.execution_serializers.settings") as m:
        _defaults(m)
        assert _kv_options(key_notes="x" * 25_726).is_valid()
        # a form that spells out each of its own copies of a field
        assert _kv_options(key_notes="x" * 161_492).is_valid()


def test_kv_key_notes_cap():
    with mock.patch("agent_kv.execution_serializers.settings") as m:
        _defaults(m)
        s = _kv_options(key_notes="x" * 200_001)
        assert not s.is_valid()
        assert "key_notes" in str(s.errors)


def test_kv_structured_output_rejected_when_disabled():
    with mock.patch("agent_kv.execution_serializers.settings") as m:
        _defaults(m)
        m.AGENT_KV_STRUCTURED_OUTPUT_ENABLED = False
        s = _kv_options(structured_output=True)
        assert not s.is_valid()
        assert "structured_output" in str(s.errors)


def test_kv_empty_calculations_and_false_structured_output_pass_when_disabled():
    with mock.patch("agent_kv.execution_serializers.settings") as m:
        _defaults(m)
        assert _kv_options(calculations="", structured_output=False).is_valid()


def test_kv_unknown_option_is_rejected():
    with mock.patch("agent_kv.execution_serializers.settings") as m:
        _defaults(m)
        s = _kv_options(qaa=True)  # typo for `qa`
        assert not s.is_valid()
        assert "unknown options for extractor 'kv'" in str(s.errors)


# ---------------------------------------------------------------------------
# Extractor identity must be decided ONCE.
#
# `validate_keys` used to branch on raw `initial_data["name"]` while
# `validate_name` saw the value DRF had already trimmed
# (`CharField.trim_whitespace` defaults True). So `" table "` passed the name
# check as `table` and then took the **kv** branch for keys, never running
# `TableKeysSerializer`.
#
# A kv-shaped payload compiles cleanly as a KV schema, so the submit returned
# 202 and dispatched to `agentic_table` with a `target_table` that is a dict
# rather than the string the binding requires -- staged, billed, then failed at
# the executor.
#
# Reported as 2.1 in the branch review.
# ---------------------------------------------------------------------------
def test_a_padded_extractor_name_still_validates_keys_as_that_extractor():
    s = SubmitSerializer(
        data=_data(
            extractors=json.dumps(
                [
                    {
                        # Trimmed to "table" by validate_name...
                        "name": " table ",
                        # ...but this is a KV-shaped schema, not a table one. It
                        # compiles fine as KV, which is how it used to reach 202.
                        "keys": {"target_table": {"description": "Grand total"}},
                    }
                ]
            )
        )
    )

    assert not s.is_valid(), (
        "a kv-shaped keys payload was accepted for the table extractor; the "
        "job would stage, bill and then fail at the executor on target_table"
    )
    assert "target_table" in _errs(s)


def test_a_padded_name_is_still_normalised_for_routing():
    """The trim itself is fine and worth keeping -- the bug was deciding
    identity twice, not accepting whitespace.
    """
    s = SubmitSerializer(
        data=_data(
            extractors=json.dumps(
                [{"name": " table ", "keys": TABLE_KEYS, "adapters": TABLE_ADAPTERS}]
            )
        )
    )

    assert s.is_valid(), s.errors
    assert s.validated_data["extractors"][0]["name"] == "table"


def test_table_keys_are_validated_through_the_keys_serializer():
    """Reaching TableKeysSerializer is what rejects unknown members; the kv
    fallback would have compiled them as a schema instead.
    """
    s = SubmitSerializer(
        data=_data(
            extractors=json.dumps(
                [{"name": "table", "keys": {"target_table": "T", "bogus": 1}}]
            )
        )
    )

    assert not s.is_valid()
    assert "unknown keys for extractor 'table'" in _errs(s)


# ---------------------------------------------------------------------------
# 2.20: `compile_schema` is called in the no-keys-serializer fall-through for
# what it REFUSES, not for what it returns.
#
# The `CompiledSchema` used to be stashed on `ExtractorSerializer.compiled` and
# collected into `SubmitSerializer.compiled`, which no non-test code read --
# `dispatch_job` sends the raw `keys` dict and the engine recompiles. Deleting
# the attribute must not quietly delete the 400, which is the only reason the
# call is there.
#
# `kv` is the one extractor with no entry in `_KEYS_SERIALIZERS`, deliberately:
# its `keys` IS a compiled schema rather than a fixed field set, so it falls
# through to the compiler. That fallthrough is live -- a `kv` submit reaches it
# -- and it is also the contract for any future extractor added without a keys
# serializer.
#
# It used to be unreachable through a submit (`validate_name` refused `kv`
# before `_validated_keys` ran) and was tested by calling it directly. The
# direct calls are kept: they state one rule at a time.
# ---------------------------------------------------------------------------


def test_the_schema_compiler_fallthrough_still_rejects_a_bad_schema():
    ser = ExtractorSerializer()

    with pytest.raises(serializers.ValidationError) as exc:
        # A leaf with no `description` is refused by the ported compiler.
        ser._validated_keys("some_future_extractor", {"total": {}})

    assert "keys" in exc.value.detail


def test_the_schema_compiler_fallthrough_returns_the_raw_spec():
    """What reaches `dispatch_job` is the submitted dict, unchanged."""
    ser = ExtractorSerializer()
    spec = {"total": {"description": "The grand total", "format": "currency"}}

    assert ser._validated_keys("some_future_extractor", spec) is spec


def test_neither_serializer_still_carries_a_compiled_attribute():
    """A `compiled` that is populated and never read reads as plumbing."""
    for cls in (ExtractorSerializer, SubmitSerializer):
        assert not hasattr(cls, "compiled"), (
            f"{cls.__name__}.compiled was dead: `dispatch_job` sends the raw "
            "keys dict, and the compiled form cannot cross the queue anyway"
        )


# ---------------------------------------------------------------------------
# webhook_url: refuse at submit what the sink refuses at delivery.
# ---------------------------------------------------------------------------
#
# `URLField` alone accepts `http://`, `localhost` and private literals, and
# `send_webhook` is called without `allow_http`, so the sink allows https to
# public hosts only. The caller got a 202 and a webhook that never arrived —
# and on the cancel path the refusal looked like a delivery failure, so
# `agent_kv_cancelled` retried a URL that could never work until it poisoned.
# Reported by @athul-rs on #2317.


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com/hook",  # scheme the sink will not dial
        "https://localhost/hook",
        "https://127.0.0.1/hook",
        "https://10.0.0.5/hook",
        "https://user:pw@example.com/hook",  # credentials in the URL
    ],
)
def test_a_webhook_url_the_sink_would_refuse_is_rejected_at_submit(url):
    s = SubmitSerializer(data=_data(webhook_url=url))

    assert not s.is_valid()
    assert "webhook_url" in s.errors


@pytest.mark.parametrize("url", ["https://example.com/hook", ""])
def test_a_deliverable_webhook_url_is_accepted(url):
    """Including the empty string: the field is optional and blank means
    "do not notify", which must not become a validation error.
    """
    s = SubmitSerializer(data=_data(webhook_url=url))

    assert s.is_valid(), s.errors


def test_the_submit_check_matches_what_the_sink_allows():
    """Guards the pair. The sink calls `send_webhook` with no `allow_http`, so
    it permits https only; if this side ever widened to http the caller would
    be back to a 202 and silence.
    """
    import inspect

    from agent_kv import execution_serializers

    source = inspect.getsource(execution_serializers.check_webhook_url)

    assert 'allowed_schemes=("https",)' in source
    # DNS stays off the request thread; `getaddrinfo` honours no timeout.
    assert "resolve=False" in source


@pytest.mark.parametrize(
    ("extractor", "keys"),
    [
        (V1_EXTRACTOR_NAME, {"total": {"description": "Grand total"}}),
        (TABLE_EXTRACTOR_NAME, {"target_table": "Line items"}),
    ],
)
@override_settings(AGENT_KV_KV_EXTRACTOR_ENABLED=True)
def test_an_unknown_adapter_role_is_refused_and_names_its_extractor(extractor, keys):
    """Pins the `extractor_name` indirection the adapters refactor introduced.

    The unknown-adapters message used to interpolate a hardcoded
    `TABLE_EXTRACTOR_NAME`; it now reads a base-class attribute that defaults
    to `""`. Nothing exercised that path for either subclass, so setting
    BOTH subclasses' `extractor_name` to `""` left the whole suite green and
    the API would have reported `unknown adapters for extractor '': [...]`.

    The refusal itself matters as much as the name: an adapter role the caller
    named and the engine will not use is a resource silently ignored behind a
    202 -- the same shape the entry-level unknown-key check exists to prevent.
    """
    adapters = dict(TABLE_ADAPTERS)
    adapters["embedding"] = "7f3c1a90-0000-4000-8000-000000000009"
    s = SubmitSerializer(
        data=_data(
            extractors=json.dumps(
                [{"name": extractor, "keys": keys, "adapters": adapters}]
            )
        )
    )
    assert not s.is_valid()
    msg = str(s.errors)
    assert "embedding" in msg, msg
    assert f"'{extractor}'" in msg, msg


# ---------------------------------------------------------------------------
# `custom_data` substitution, driven through the serializer
# ---------------------------------------------------------------------------
class TestCustomDataSubstitutionThroughTheSerializer:
    """Driven through `SubmitSerializer`, not through the resolver helpers.

    The dialect itself is pinned in `test_custom_data_resolution.py` and the
    helpers in `test_custom_data_and_highlight_options.py`. Neither runs the
    serializer, so **deleting the substitution block from
    `SubmitSerializer.validate` left both green** — and a submit would then
    have dispatched its templates verbatim, placeholders and all, into billed
    prompt text. These are the cases that fail for that.
    """

    def test_the_resolved_text_is_what_validation_produces(self):
        s = SubmitSerializer(
            data=_data(
                instructions="rows for {{custom_data.vendor}}",
                custom_data={"vendor": "Acme Corp"},
            )
        )

        assert s.is_valid(), _errs(s)
        entry = s.validated_data["extractors"][0]
        assert entry["options"]["instructions"] == "rows for Acme Corp"

    def test_a_missing_key_is_refused_before_anything_is_staged(self):
        s = SubmitSerializer(
            data=_data(
                instructions="rows for {{custom_data.vendor}}",
                custom_data={"something_else": "x"},
            )
        )

        assert not s.is_valid()
        assert "custom_data" in _errs(s)
        assert "vendor" in _errs(s)

    def test_a_submit_with_no_placeholders_is_untouched_and_not_refused(self):
        """The gate, through the serializer.

        Without it every request carrying instruction text and no custom data
        would hit the "no custom_data was sent" branch and 400.
        """
        s = SubmitSerializer(data=_data(instructions="rows for the vendor"))

        assert s.is_valid(), _errs(s)
        entry = s.validated_data["extractors"][0]
        assert entry["options"]["instructions"] == "rows for the vendor"

    def test_substitution_cannot_expand_past_the_payload_cap(self):
        """Amplification: both halves within their caps, the product far over.

        `validate_extractors` measures the payload as SENT. Substitution then
        expands it by up to the whole `custom_data` allowance PER placeholder,
        and the expanded text is what is held in memory, dispatched, and
        billed as prompt tokens. Here a 600-byte template and a 13 KB value
        resolve to ~390 KB.
        """
        value = "a" * 13_000
        template = "{{custom_data.x}}" * 30
        data = _data(instructions=template, custom_data={"x": value})

        # The template really is well inside the cap it is measured against --
        # otherwise this test would be pinning the pre-existing check.
        assert (
            len(data["extractors"].encode("utf-8")) < settings.AGENT_KV_MAX_SCHEMA_BYTES
        )
        assert (
            len(json.dumps({"x": value}).encode("utf-8"))
            < settings.AGENT_KV_MAX_CUSTOM_DATA_BYTES
        )

        s = SubmitSerializer(data=data)

        assert not s.is_valid()
        errs = _errs(s)
        assert "resolves to" in errs, errs
        assert str(settings.AGENT_KV_MAX_SCHEMA_BYTES) in errs

    def test_a_resolved_payload_inside_the_cap_is_accepted(self):
        """The bound must not refuse ordinary substitution."""
        s = SubmitSerializer(
            data=_data(
                instructions="{{custom_data.x}}" * 30,
                custom_data={"x": "a" * 100},
            )
        )

        assert s.is_valid(), _errs(s)


# ---------------------------------------------------------------------------
# hitl_rules
# ---------------------------------------------------------------------------
_RULES = {
    "conditions": [{"key": "*", "metric": "qa_status", "op": "eq", "value": "failed"}]
}


def test_rules_without_a_queue_are_NO_LONGER_a_serializer_error(settings):
    """The check moved to the view, because only the view can answer it.

    A queue may come from the key's review configuration or the organisation
    default, which this serializer cannot see -- so rules with no
    `hitl_queue_name` on the request are now legitimate, and refusing them
    here would reject a working arrangement.

    `SubmitView.post` applies the check after `hitl_config.resolve` has
    reconciled all three sources; `test_submit_view.py` covers both the
    refusal and the inherited-queue case. This test exists so the move is
    visible rather than looking like lost coverage.
    """
    settings.AGENT_KV_HITL_ENABLED = True
    settings.AGENT_KV_KV_EXTRACTOR_ENABLED = True
    s = SubmitSerializer(data=_kv_data(hitl_rules=_RULES))
    assert s.is_valid(), _errs(s)


def test_hitl_rules_with_a_queue_is_accepted(settings):
    settings.AGENT_KV_HITL_ENABLED = True
    settings.AGENT_KV_KV_EXTRACTOR_ENABLED = True
    s = SubmitSerializer(data=_kv_data(hitl_rules=_RULES, hitl_queue_name="invoices"))
    assert s.is_valid(), s.errors
    assert s.validated_data["hitl_rules"] == _RULES


def test_the_page_range_check_still_runs(settings):
    """The other half of the merge: proves the original check survived."""
    settings.AGENT_KV_HITL_ENABLED = True
    settings.AGENT_KV_KV_EXTRACTOR_ENABLED = True
    s = SubmitSerializer(data=_data(page_start=9, page_end=2))
    assert not s.is_valid()


def test_a_malformed_rule_is_a_400_naming_the_problem(settings):
    settings.AGENT_KV_HITL_ENABLED = True
    settings.AGENT_KV_KV_EXTRACTOR_ENABLED = True
    bad = {"conditions": [{"metric": "snr", "op": "eq", "value": 1}]}
    s = SubmitSerializer(data=_kv_data(hitl_rules=bad, hitl_queue_name="invoices"))
    assert not s.is_valid()
    assert "snr" in str(_errs(s))


def test_rules_are_refused_when_the_feature_is_off(settings):
    """Asserting only `not is_valid()` here proves nothing.

    The payload also carries `hitl_queue_name`, which `validate_hitl_queue_name`
    refuses on its own while the flag is off -- so deleting the gate from
    `validate_hitl_rules` left the suite green. The field assertion is what
    makes this test about the gate it names.
    """
    settings.AGENT_KV_HITL_ENABLED = False
    s = SubmitSerializer(data=_kv_data(hitl_rules=_RULES, hitl_queue_name="invoices"))
    assert not s.is_valid()
    assert "hitl_rules" in s.errors


_CONFIDENCE_RULES = {
    "conditions": [{"key": "*", "metric": "confidence", "op": "lt", "value": 80}]
}


def test_a_confidence_rule_is_accepted(settings):
    """No separate gate: the engine scales a 0-1 confidence to 0-100 itself."""
    settings.AGENT_KV_HITL_ENABLED = True
    settings.AGENT_KV_KV_EXTRACTOR_ENABLED = True
    s = SubmitSerializer(
        data=_kv_data(hitl_rules=_CONFIDENCE_RULES, hitl_queue_name="invoices")
    )
    assert s.is_valid(), _errs(s)


def test_rules_are_capped_by_bytes(settings):
    """Stored on the job row for its life, and echoed as decision text.

    Uncapped, the only ceiling is Django's 2.5 MB request-body limit. Same
    reason `custom_data` and `calculations` are capped.
    """
    settings.AGENT_KV_HITL_ENABLED = True
    settings.AGENT_KV_KV_EXTRACTOR_ENABLED = True
    settings.AGENT_KV_MAX_HITL_RULES_BYTES = 200
    huge = {
        "conditions": [
            {"key": f"k{n}", "metric": "qa_status", "op": "eq", "value": "failed"}
            for n in range(50)
        ]
    }
    s = SubmitSerializer(data=_kv_data(hitl_rules=huge, hitl_queue_name="invoices"))
    assert not s.is_valid()
    assert "over the" in str(_errs(s))


def test_a_rules_object_within_the_cap_is_accepted(settings):
    settings.AGENT_KV_HITL_ENABLED = True
    settings.AGENT_KV_KV_EXTRACTOR_ENABLED = True
    settings.AGENT_KV_MAX_HITL_RULES_BYTES = 20_000
    s = SubmitSerializer(data=_kv_data(hitl_rules=_RULES, hitl_queue_name="invoices"))
    assert s.is_valid(), _errs(s)


def test_conditions_on_a_table_submit_are_refused(settings):
    """`table` returns no per-key entries, so a condition can never match.

    Accepted, such a job is billed and never reviewed, for the life of the
    integration. The repo's settled answer for a kv-only field named on a
    `table` submit is a 400 -- `enable_word_confidence` already gets it.
    """
    settings.AGENT_KV_HITL_ENABLED = True
    settings.AGENT_KV_KV_EXTRACTOR_ENABLED = True
    s = SubmitSerializer(data=_data(hitl_rules=_RULES, hitl_queue_name="invoices"))
    assert not s.is_valid()
    assert "conditions are not supported" in str(_errs(s))
    # Keyed on the field, not raised as a bare string: `drf_standardized_errors`
    # renders a bare one with `attr: null`, leaving a form-mapping caller
    # nothing to attach the message to.
    assert "hitl_rules" in s.errors


@pytest.mark.parametrize(
    "rules",
    [
        {"rule_json": {"properties": {"field": "filterByValue.total"}}},
        # `conditions` alone is the refused shape; alongside a selector that
        # does work on `table`, under the default `match: "any"`, the request
        # selects jobs as written and is not refused.
        {
            "conditions": [{"metric": "qa_status", "op": "eq", "value": "failed"}],
            "rule_json": {"properties": {"field": "filterByValue.total"}},
        },
    ],
    ids=["rule_json", "conditions-with-a-working-selector"],
)
def test_forms_that_stay_allowed_on_table(settings, rules):
    """Only `conditions` as the SOLE selector are kv-only."""
    settings.AGENT_KV_HITL_ENABLED = True
    settings.AGENT_KV_KV_EXTRACTOR_ENABLED = True
    s = SubmitSerializer(data=_data(hitl_rules=rules, hitl_queue_name="invoices"))
    assert s.is_valid(), _errs(s)


@pytest.mark.parametrize(
    "rules",
    [
        # `match: "all"` -- a working selector does not rescue `conditions`
        # there, because both have to pass and a condition never can.
        {
            "match": "all",
            "rule_json": {"properties": {"field": "filterByValue.total"}},
            "conditions": [{"metric": "qa_status", "op": "eq", "value": "failed"}],
        },
    ],
    ids=["match-all"],
)
def test_conditions_are_still_refused_when_nothing_else_can_select(settings, rules):
    settings.AGENT_KV_HITL_ENABLED = True
    settings.AGENT_KV_KV_EXTRACTOR_ENABLED = True
    s = SubmitSerializer(data=_data(hitl_rules=rules, hitl_queue_name="invoices"))
    assert not s.is_valid()
    assert "hitl_rules" in s.errors


def test_a_deeply_nested_hitl_rules_is_a_400_not_a_500(settings):
    """The parse DRF does for us must not escape as a `RecursionError`.

    `hitl_rules` is a `JSONField`, and on the multipart submit -- the only
    shape that carries a file -- DRF marks the part as a JSON string and
    `json.loads`es it inside a clause that catches only
    `(TypeError, ValueError)`. `RecursionError` is a `RuntimeError`, so it
    escaped as a 500 before this field was given a guard.

    The depth is deliberately chosen to sit UNDER the byte cap: at 9998 the
    payload is 19,996 bytes against a 20,000-byte limit, so neither the cap
    nor the feature flag is what refuses it. Measured on the pinned 3.12;
    the figure is the interpreter's, so the test asserts the response rather
    than the threshold.
    """
    depth = 9998
    raw = "[" * depth + "]" * depth
    assert len(raw.encode()) < settings.AGENT_KV_MAX_HITL_RULES_BYTES

    # The field, not the whole serializer: a `QueryDict` cannot carry the file
    # upload a full submit needs, and the hazard is entirely inside the
    # field's own decode. `get_value` against a `QueryDict` is what tags the
    # part as a JSON string, which is the branch that calls `json.loads`.
    #
    # Constructed here rather than taken off the serializer, so this pins the
    # CLASS. That the serializer declares it is pinned separately, by
    # `test_the_DECLARED_json_fields_are_depth_guarded`.
    field = DepthGuardedJSONField()
    field.bind("hitl_rules", SubmitSerializer())
    source = QueryDict(mutable=True)
    source["hitl_rules"] = raw
    value = field.get_value(source)
    assert getattr(value, "is_json_string", False)

    with pytest.raises(serializers.ValidationError) as caught:
        field.to_internal_value(value)
    assert "nested too deeply" in str(caught.value)


def test_a_nul_anywhere_in_hitl_rules_is_a_400(settings):
    """Including inside `rule_json`, which no per-key check can see into."""
    settings.AGENT_KV_HITL_ENABLED = True
    for rules in (
        {
            "conditions": [
                {"key": "a\u0000b", "metric": "found", "op": "eq", "value": True}
            ]
        },
        {"rule_json": {"properties": {"value": ["a\u0000b"]}}},
    ):
        s = SubmitSerializer(data=_data(hitl_rules=rules, hitl_queue_name="invoices"))
        assert not s.is_valid(), rules
        assert "hitl_rules" in s.errors


def test_rules_are_refused_when_the_evaluator_is_absent(settings):
    """The flag says the feature is wanted, not that this build can apply it.

    The two halves merge from separate repositories, and the finalize gate
    fails open -- so a build with the push entry point but no rules gate
    would accept rules and then push every job, ignoring them.
    """
    settings.AGENT_KV_HITL_ENABLED = True
    with mock.patch("agent_kv.hitl.rules_gate_available", return_value=False):
        s = SubmitSerializer(
            data=_data(hitl_rules={"rule_json": {"id": "r"}}, hitl_queue_name="invoices")
        )
        assert not s.is_valid()
        assert "not available" in str(s.errors["hitl_rules"])


@pytest.mark.parametrize(
    "raw,expected",
    [
        ('{"rule_json": {"v": -1e400}}', "Infinity or NaN"),
        ('{"rule_json": {"v": 1e400}}', "Infinity or NaN"),
        (
            '{"conditions": [{"key": "\\ud800", "metric": "found", "op": "eq", "value": true}]}',
            "unpaired surrogates",
        ),
        ('{"rule_json": {"v": "\\ud800"}}', "unpaired surrogates"),
    ],
    ids=[
        "-inf-in-rule-json",
        "inf-in-rule-json",
        "surrogate-in-key",
        "surrogate-in-rule-json",
    ],
)
def test_values_postgres_cannot_store_are_a_400_not_a_500(settings, raw, expected):
    """`json.loads` accepts all of these; the `jsonb` column stores none.

    Left to `job.save()` each is a 500, after the concurrency slot has been
    taken and the input staged.

    **Only the multipart path is exposed, which is why the value is produced
    through the field's decode rather than written as a literal.** DRF's own
    `json` wrapper sets `parse_constant` to reject the `Infinity`/`NaN`
    *literals* on the way in, and disallows them on the way out -- so the
    plain-dict branch (`json.dumps`) refuses them with a generic "Value must
    be valid JSON" before any validator runs. `1e400` is not a literal
    though: it is a number token that overflows to `inf` inside `json.loads`,
    so it slips through on the `is_json_string` branch, which is the branch a
    multipart submit takes. The surrogate does the same.
    """
    settings.AGENT_KV_HITL_ENABLED = True

    field = DepthGuardedJSONField()
    field.bind("hitl_rules", SubmitSerializer())
    source = QueryDict(mutable=True)
    source["hitl_rules"] = raw
    parsed = field.to_internal_value(field.get_value(source))

    # The field validator, not the whole serializer: that is where the guard
    # is, and a full submit would have to come through `_data()`'s plain dict
    # and so take the branch DRF already refuses.
    with pytest.raises(serializers.ValidationError) as caught:
        SubmitSerializer().validate_hitl_rules(parsed)
    assert expected in str(caught.value)


@pytest.mark.parametrize(
    "raw,expected",
    [
        ('{"a": 1e400}', "Infinity or NaN"),
        ('{"a": "\\ud800"}', "unpaired surrogates"),
        # ONE backslash in the JSON text, so this decodes to a real NUL. Two
        # of them spells the escape instead, which is storable and has its
        # own test below -- the version of this case that carried two was
        # asserting the false positive it was written to catch.
        ('{"a": "x\\u0000y"}', "must not contain NUL"),
        ('{"a\\u0000b": 1}', "must not contain NUL"),
    ],
    ids=["inf", "surrogate", "nul", "nul-in-key"],
)
def test_custom_data_gets_the_same_jsonb_guards_as_hitl_rules(raw, expected):
    """`custom_data` is the sibling field with the identical exposure.

    Same endpoint, same `jsonb` destination, same multipart decode. It also
    has a second reason to want the surrogate check: the value is substituted
    into prompt text, so one would break the request to the model too.
    """
    field = DepthGuardedJSONField()
    field.bind("custom_data", SubmitSerializer())
    source = QueryDict(mutable=True)
    source["custom_data"] = raw
    parsed = field.to_internal_value(field.get_value(source))

    with pytest.raises(serializers.ValidationError) as caught:
        SubmitSerializer().validate_custom_data(parsed)
    assert expected in str(caught.value)


def test_text_that_only_SPELLS_an_escape_is_storable():
    r"""`\u0000` written out is six ordinary characters, and stores fine.

    This is the value the substring check this replaced refused, with a 400
    saying "must not contain NUL" about a string containing no NUL.
    `json.dumps` escapes the backslash, so the encoded text carries the same
    six characters a stored NUL does and cannot tell them apart; the decoded
    value can.

    Through the multipart decode, because that is the only branch exposed --
    and because writing the value as a literal is what made the sibling case
    wrong.
    """
    field = DepthGuardedJSONField()
    field.bind("custom_data", SubmitSerializer())
    source = QueryDict(mutable=True)
    source["custom_data"] = '{"note": "x\\\\u0000y"}'
    parsed = field.to_internal_value(field.get_value(source))
    assert parsed == {"note": "x\\u0000y"}
    assert "\x00" not in parsed["note"]

    assert SubmitSerializer().validate_custom_data(parsed) == parsed


@pytest.mark.parametrize("name", ["hitl_rules", "custom_data"])
def test_the_DECLARED_json_fields_are_depth_guarded(name):
    """Taken off the serializer, not constructed here.

    A test that builds its own `DepthGuardedJSONField` proves the class
    works and says nothing about which fields use it -- reverting either
    declaration to a bare `serializers.JSONField` survived exactly that
    test. This drives the field the serializer actually declares, so the
    declaration is what is pinned.

    It also covers the message naming the field it fired on rather than a
    hardcoded one.
    """
    depth = 9998
    field = SubmitSerializer().fields[name]
    source = QueryDict(mutable=True)
    source[name] = "[" * depth + "]" * depth

    with pytest.raises(serializers.ValidationError) as caught:
        field.to_internal_value(field.get_value(source))
    assert f"{name} is nested too deeply" in str(caught.value)


# hitl_packet_id
# ---------------------------------------------------------------------------
# Ported from `api_v2.serializers.validate_hitl_packet_id`. The message there
# says "maximum 100 characters" while enforcing 16, so a caller shortening a
# 20-character id to 100 gets the same refusal twice; these pin the corrected
# version.


def _packet_data(**over):
    over.setdefault("hitl_queue_name", "invoices")
    return _kv_data(**over)


def test_a_packet_id_is_accepted(settings):
    settings.AGENT_KV_HITL_ENABLED = True
    settings.AGENT_KV_KV_EXTRACTOR_ENABLED = True
    s = SubmitSerializer(data=_packet_data(hitl_packet_id="pkt_4f2a-9"))
    assert s.is_valid(), _errs(s)
    assert s.validated_data["hitl_packet_id"] == "pkt_4f2a-9"


def test_a_packet_id_needs_no_queue_name(settings):
    # A packet is a destination in its own right.
    settings.AGENT_KV_HITL_ENABLED = True
    settings.AGENT_KV_KV_EXTRACTOR_ENABLED = True
    s = SubmitSerializer(data=_kv_data(hitl_packet_id="pkt_4f2a"))
    assert s.is_valid(), _errs(s)


def test_no_packet_id_defaults_to_empty_rather_than_absent(settings):
    # The view reads it unconditionally and the column is NOT NULL.
    settings.AGENT_KV_HITL_ENABLED = True
    settings.AGENT_KV_KV_EXTRACTOR_ENABLED = True
    s = SubmitSerializer(data=_kv_data())
    assert s.is_valid(), _errs(s)
    assert s.validated_data["hitl_packet_id"] == ""


@pytest.mark.parametrize("bad", ["pkt 4f2a", "pkt/4f2a", "pkt.4f2a", "pkt:4f2a", "pkt+a"])
def test_a_packet_id_with_anything_but_word_characters_is_refused(settings, bad):
    settings.AGENT_KV_HITL_ENABLED = True
    settings.AGENT_KV_KV_EXTRACTOR_ENABLED = True
    s = SubmitSerializer(data=_packet_data(hitl_packet_id=bad))
    assert not s.is_valid()
    assert "hitl_packet_id" in s.errors


def test_a_packet_id_over_the_cap_is_refused_and_the_cap_is_stated_honestly(settings):
    settings.AGENT_KV_HITL_ENABLED = True
    settings.AGENT_KV_KV_EXTRACTOR_ENABLED = True
    s = SubmitSerializer(data=_packet_data(hitl_packet_id="p" * 17))
    assert not s.is_valid()
    message = str(s.errors["hitl_packet_id"])
    # The defect being fixed: a message naming a limit the code does not
    # enforce sends the caller round the loop a second time.
    assert "100" not in message
    assert "16" in message


@pytest.mark.parametrize("blank", ["", "   "])
@pytest.mark.parametrize("field", ["hitl_packet_id", "hitl_queue_name"])
def test_a_blank_review_destination_reads_as_naming_none(settings, blank, field):
    """Deliberately inverted from "a blank is refused".

    Both fields declare `default=""`, and that default is published in the
    OpenAPI schema. A generated client that materialises a declared default
    sends the empty string, so refusing it 400'd every submit that named no
    queue and no packet -- the common case -- with "This field may not be
    blank" against a field the caller never set. `webhook_url` beside them
    always allowed it.

    Blank therefore means "named none", exactly as omitting the field does;
    `CharField` trims first, so an all-whitespace value arrives as `""`. The
    validators already opened with `if not value: return value`, so nothing
    downstream changes.
    """
    settings.AGENT_KV_HITL_ENABLED = True
    settings.AGENT_KV_KV_EXTRACTOR_ENABLED = True

    s = SubmitSerializer(data=_kv_data(**{field: blank}))

    assert s.is_valid(), s.errors
    assert s.validated_data[field] == ""


def test_a_blank_destination_is_indistinguishable_from_omitting_it(settings):
    """The point of the above: the client's "I set nothing" and "I sent the
    published default" must reach the view as the same request.
    """
    settings.AGENT_KV_HITL_ENABLED = True
    settings.AGENT_KV_KV_EXTRACTOR_ENABLED = True

    # `_kv_data`, not `_packet_data`: the latter defaults a queue name in, so
    # the "omitted" side would not actually omit it.
    omitted = SubmitSerializer(data=_kv_data())
    blanked = SubmitSerializer(data=_kv_data(hitl_packet_id="", hitl_queue_name=""))

    assert omitted.is_valid(), omitted.errors
    assert blanked.is_valid(), blanked.errors
    for f in ("hitl_packet_id", "hitl_queue_name"):
        assert omitted.validated_data[f] == blanked.validated_data[f] == ""


def test_a_packet_id_is_refused_when_review_is_off(settings):
    # Accepted-and-ignored is the failure mode this API already decided
    # against, and it is what `custom_data` itself shipped with.
    settings.AGENT_KV_HITL_ENABLED = False
    settings.AGENT_KV_KV_EXTRACTOR_ENABLED = True
    s = SubmitSerializer(data=_kv_data(hitl_packet_id="pkt_4f2a"))
    assert not s.is_valid()
    assert "not available on this deployment" in str(s.errors["hitl_packet_id"])


def test_rules_and_a_packet_in_one_request_are_refused(settings):
    # A packet push is unconditional, so rules sent WITH one would be accepted
    # and never consulted. The caller's own contradiction earns its 400; the
    # same collision reached through standing configuration is resolved
    # silently in `hitl_config.resolve`.
    settings.AGENT_KV_HITL_ENABLED = True
    settings.AGENT_KV_KV_EXTRACTOR_ENABLED = True
    s = SubmitSerializer(
        data=_packet_data(hitl_packet_id="pkt_4f2a", hitl_rules=_RULES)
    )
    assert not s.is_valid()
    assert "hitl_packet_id" in str(s.errors["hitl_rules"])


class TestCorrectFromCustomDataThroughTheSerializer:
    @override_settings(AGENT_KV_KV_EXTRACTOR_ENABLED=True)
    def _submit(self, leaf, custom_data):
        entry = {"name": "kv", "keys": {"a": leaf}, "adapters": TABLE_ADAPTERS}
        s = SubmitSerializer(
            data=_data(extractors=json.dumps([entry]), custom_data=custom_data)
        )
        s.is_valid()
        return s

    def test_a_path_with_no_value_is_refused(self):
        leaf = {"description": "d", "correct_from_custom_data": "batch_id"}

        assert self._submit(leaf, {"batch_id": "B1"}).errors == {}
        assert "batch_id" in _errs(self._submit(leaf, {"other": "B1"}))

    def test_substituted_text_may_exceed_the_description_cap(self):
        """The cap binds the text as sent; only its size is capped after."""
        leaf = {"description": "One of: {{custom_data.codes}}"}

        assert self._submit(leaf, {"codes": "x" * 600}).errors == {}


#: Spliced out of the encoded payload and replaced by the raw leaf text under
#: test. A sentinel rather than string formatting, because the payload is
#: mostly braces and escaping them all hides what is being sent.
_LEAF = "__leaf__"


@pytest.mark.parametrize(
    "leaf,expected",
    [
        ('{"description": "x\\u0000y"}', "must not contain NUL"),
        ('{"description": "d", "aliases": [1e400]}', "Infinity or NaN"),
        ('{"description": "x\\ud800y"}', "unpaired surrogates"),
    ],
    ids=["nul-in-a-description", "inf-in-an-alias", "surrogate-in-a-description"],
)
@override_settings(AGENT_KV_KV_EXTRACTOR_ENABLED=True)
def test_an_extractor_schema_postgres_cannot_store_is_a_400_not_a_500(leaf, expected):
    """`keys` reaches the `jsonb` `dispatch_payload` of a QUEUED job unwalked.

    The compiler is no defence against any of these: it accepts a NUL in a
    description, and it *drops* a non-string alias while `queueing.payload_for`
    stores the raw spec the caller sent. So the value reaches the column and
    `job.save()` raises -- which makes this a 500 for the submit that happens
    to be queued and a 202 for the one that got a slot, from one request.

    Written as raw JSON because that is the only form these values have: each
    is produced by `json.loads` of text a caller can send, and none can be
    written as a Python literal that survives the trip.
    """
    entry = {"name": "kv", "keys": {"keys": {"a": _LEAF}}, "adapters": TABLE_ADAPTERS}
    raw = json.dumps([entry]).replace(f'"{_LEAF}"', leaf)
    s = SubmitSerializer(data=_data(extractors=raw))
    assert not s.is_valid()
    assert expected in _errs(s)


def test_a_document_too_deep_to_re_encode_is_a_400_not_a_500():
    """`RecursionError` is a `RuntimeError`, so neither clause of the guard
    catches it by type and an escape is a 500 on input the caller controls --
    the hazard `validate_extractors` already handles on the parse side.

    Driven by making the encoder raise, because on CPython 3.12 it cannot: the
    encoder and the decoder share one recursion budget and both stop at depth
    9997, so any document that parsed can be re-encoded. A test asserting a
    boundary depth would be asserting a fixture that does not exist.
    """
    with mock.patch.object(json, "dumps", side_effect=RecursionError):
        with pytest.raises(serializers.ValidationError) as caught:
            reject_unstorable_json({"a": 1}, "extractors")

    assert "nested too deeply" in str(caught.value)


# ---------------------------------------------------------------------------
# Platform models off: a kv submit keeps today's exact refusals
# ---------------------------------------------------------------------------
def _kv_submit(adapters):
    entry = {"name": "kv", "keys": {"total": {"description": "Grand total"}}}
    if adapters is not None:
        entry["adapters"] = adapters
    return SubmitSerializer(data=_data(extractors=json.dumps([entry])))


@override_settings(AGENT_KV_KV_EXTRACTOR_ENABLED=True)
def test_a_kv_submit_missing_lite_llm_gets_the_per_field_required_body():
    adapters = {k: v for k, v in TABLE_ADAPTERS.items() if k != "lite_llm"}
    s = _kv_submit(adapters)
    assert not s.is_valid()
    assert json.loads(json.dumps(s.errors)) == {
        "extractors": {
            "extractors[0]": {"lite_llm": ["This field is required."]},
        }
    }


@override_settings(AGENT_KV_KV_EXTRACTOR_ENABLED=True)
def test_a_kv_submit_missing_every_role_gets_the_per_field_required_body():
    s = _kv_submit(None)
    assert not s.is_valid()
    required = ["This field is required."]
    assert json.loads(json.dumps(s.errors)) == {
        "extractors": {
            "extractors[0]": {
                "llm": required,
                "lite_llm": required,
                "x2text": required,
            },
        }
    }


# ---------------------------------------------------------------------------
# Platform models on: a kv submit may name fewer roles
# ---------------------------------------------------------------------------
_OWN_LLM = "11111111-1111-1111-1111-111111111111"


@pytest.mark.parametrize("adapters", [None, {}])
@override_settings(
    AGENT_KV_KV_EXTRACTOR_ENABLED=True, AGENT_KV_PLATFORM_MODELS_ENABLED=True
)
def test_no_adapters_is_valid_when_platform_models_are_on(adapters):
    s = _kv_submit(adapters)
    assert s.is_valid(), _errs(s)
    assert s.validated_data["extractors"][0]["adapters"] == {}


@override_settings(
    AGENT_KV_KV_EXTRACTOR_ENABLED=True, AGENT_KV_PLATFORM_MODELS_ENABLED=True
)
def test_a_single_role_is_valid_when_platform_models_are_on():
    s = _kv_submit({"llm": _OWN_LLM})
    assert s.is_valid(), _errs(s)
    assert s.validated_data["extractors"][0]["adapters"] == {"llm": _OWN_LLM}


@override_settings(
    AGENT_KV_KV_EXTRACTOR_ENABLED=True, AGENT_KV_PLATFORM_MODELS_ENABLED=True
)
def test_lite_llm_without_llm_is_refused():
    s = _kv_submit({"lite_llm": TABLE_ADAPTERS["lite_llm"]})
    assert not s.is_valid()
    assert "lite_llm needs llm" in _errs(s)


@override_settings(
    AGENT_KV_KV_EXTRACTOR_ENABLED=True,
    AGENT_KV_PLATFORM_MODELS_ENABLED=True,
    AGENT_KV_CALLER_OCR_ALLOWED=False,
)
def test_submit_refuses_caller_ocr():
    s = _kv_submit({"llm": _OWN_LLM, "x2text": TABLE_ADAPTERS["x2text"]})
    assert not s.is_valid()
    assert "x2text: OCR is provided by this service" in _errs(s)


@pytest.mark.parametrize("platform_enabled", [False, True])
@override_settings(AGENT_KV_KV_EXTRACTOR_ENABLED=True)
def test_a_caller_cannot_name_a_platform_id(platform_enabled):
    with override_settings(AGENT_KV_PLATFORM_MODELS_ENABLED=platform_enabled):
        s = _kv_submit({"llm": "platform:llm"})
        assert not s.is_valid()
        assert "llm" in _errs(s)


@pytest.mark.parametrize("platform_enabled", [False, True])
@override_settings(AGENT_KV_KV_EXTRACTOR_ENABLED=True)
def test_a_caller_cannot_send_ink_llm(platform_enabled):
    with override_settings(AGENT_KV_PLATFORM_MODELS_ENABLED=platform_enabled):
        s = _kv_submit({**TABLE_ADAPTERS, "ink_llm": _OWN_LLM})
        assert not s.is_valid()
        assert "unknown adapters for extractor 'kv'" in _errs(s)
        assert "ink_llm" in _errs(s)


@override_settings(
    AGENT_KV_KV_EXTRACTOR_ENABLED=True, AGENT_KV_PLATFORM_MODELS_ENABLED=True
)
def test_table_still_requires_its_three_adapters_when_platform_models_are_on():
    s = SubmitSerializer(
        data=_data(
            extractors=json.dumps(
                [{"name": "table", "keys": TABLE_KEYS, "adapters": {"llm": _OWN_LLM}}]
            )
        )
    )
    assert not s.is_valid()
    assert "lite_llm" in _errs(s) and "x2text" in _errs(s)
    assert "This field is required." in _errs(s)
