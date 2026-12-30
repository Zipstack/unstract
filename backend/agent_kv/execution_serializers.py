"""Submit-time validation: every §6.1 cap lives here, before any paid work."""

import json
import logging
import re
import tempfile

import magic
import pdfplumber
from django.conf import settings
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from agent_kv import custom_data, presigned
from agent_kv.constants import (
    EXTRACTOR_ROUTES,
    HITL_QUEUE_NAME_RE,
    KV_SCHEMA_CAPS,
    TABLE_EXTRACTOR_NAME,
    V1_EXTRACTOR_NAME,
)
from agent_kv.hitl_rules import RuleError
from agent_kv.hitl_rules import validate_rules as validate_hitl_rules
from agent_kv.platform_models import resolve_kv_adapters
from unstract.agent_kv_schema import SchemaError, compile_schema
from unstract.core.mime_gate import (
    INCONCLUSIVE_MIME_TYPES,
    ZIP_CANDIDATE_MIME_TYPES,
    identify_zip_container,
    resolve_inconclusive_mime_type,
)
from unstract.core.network.ssrf import webhook_url_refusal
from unstract.sdk1.constants import AdapterTypes

logger = logging.getLogger(__name__)

# Images are deliberately ABSENT, and that is a cross-repo contract, not an
# oversight. The cloud engine's `_build_agent_graph` (agentic_kv
# kv_extractor.py) treats only `.pdf/.xlsx/.xls` as a document; anything else
# takes a branch that skips `document_processor` entirely, and
# `ImageLoader.load_pages` -- the only thing that would populate pages for an
# image -- has no call site anywhere in the plugin (the engine's own comment
# there says images are "out of P2 scope").
#
# Accepting them here anyway failed OPEN: an image dispatched normally with
# `pages_total=1`, every key came back not-found, and the job returned
# `success: true` with a page billed. Refusing at submit is the honest
# behaviour until the engine side is wired; re-add them in the same change that
# gives `load_pages` a call site, not before.
#
# Each extension maps to the content types its bytes may be identified as. The
# extension alone is the caller's claim: a ZIP or an executable renamed `.pdf`
# passed when only the name was checked (CASA 5.2.1).
CONTENT_TYPES_BY_EXTENSION = {
    ".pdf": frozenset({"application/pdf"}),
    ".xlsx": frozenset(
        {"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
    ),
    ".xls": frozenset({"application/vnd.ms-excel"}),
}
ALLOWED_EXTENSIONS = set(CONTENT_TYPES_BY_EXTENSION)
PDF_LIKE = {".pdf"}

# Enough for libmagic to name a PDF or an OOXML package that leads with its
# content-types member.
MIME_SAMPLE_BYTES = 8192

# What libmagic answers from a sample when it recognises only the wrapper.
# A real `.xls` reads as `application/CDFV2` from its first 8 KiB and as
# `application/vnd.ms-excel` from the whole file, and an `.xlsx` whose
# content-types member is not first reads as `application/zip`. These are
# classified again from a path, where libmagic sees the whole container.
WRAPPER_MIME_TYPES = INCONCLUSIVE_MIME_TYPES | {"application/CDFV2"}
EXTRACTION_MODES = ("whole-doc", "per-page")
#: Which source is authoritative for values, for the whole job: the OCR text
#: ("text", the default) or the page image ("image"). The names are the ones
#: the table engine and Prompt Studio already use for the same choice.
EXTRACTION_PRIORITIES = ("text", "image")


def _refuse_job_level_option(unknown: set) -> None:
    """A clear error for a job-wide field sent inside one extractor's options."""
    if "extraction_priority" in unknown:
        raise serializers.ValidationError(
            {
                "extraction_priority": (
                    "is job-wide: send it as a top-level submit field, not "
                    "inside an extractor's options"
                )
            }
        )


# Derived, not repeated: the result and status documents key their payloads by
# these names, so a literal here that no route/stage list knows about would let
# the serializer accept a name the responses file under something else.
SUPPORTED_EXTRACTORS = tuple(EXTRACTOR_ROUTES)


#: "Nobody decided", which refuses. A sentinel rather than `None`/absence so a
#: forgotten entry is a distinct, loggable state and not a quiet default.
_NO_DECISION = object()

#: Which setting, if any, gates each ROUTED extractor's acceptance at submit.
#:
#: A TABLE rather than an `if`, for one reason: `constants.py`'s
#: add-an-extractor checklist names "its entry in the acceptance gate" as a
#: step, and an `if` on one hard-coded name gives that step nowhere to go. An
#: earlier revision was exactly that `if`, subtracting `V1_EXTRACTOR_NAME` --
#: so a third extractor was accepted by DEFAULT the moment it was routed,
#: which is verbatim the 202-into-an-undrained-queue shape
#: `settings/base.py` calls the worst available.
#:
#: Every routed extractor names its setting: `kv` and `table` each have their
#: own flag, and `table`'s defaults to true so OSS and on-prem accept it as
#: before. `test_every_routed_extractor_has_a_gate_entry` derives the
#: requirement from `EXTRACTOR_ROUTES`, the way the queue wiring and the
#: billing backstop already do, so adding a route without deciding its gate
#: fails a test rather than silently defaulting to open.
_EXTRACTOR_ENABLE_FLAGS: dict[str, str] = {
    V1_EXTRACTOR_NAME: "AGENT_KV_KV_EXTRACTOR_ENABLED",
    TABLE_EXTRACTOR_NAME: "AGENT_KV_TABLE_EXTRACTOR_ENABLED",
}


#: Wiring faults below are static properties of `_EXTRACTOR_ENABLE_FLAGS`, not
#: of a request, but `enabled_extractors()` is called per submit -- so logging
#: them unguarded emitted one ERROR per request, unbounded, straight into
#: Sentry at request rate. Keyed by (extractor, kind) so a second, different
#: fault is still reported. Same reasoning as `tasks._CAPS_LOGGED`, which this
#: PR added for an equivalent operator message.
_WIRING_FAULTS_LOGGED: set[tuple[str, str]] = set()


def _log_wiring_fault_once(kind: str, name: str, *args) -> None:
    key = (name, kind)
    if key in _WIRING_FAULTS_LOGGED:
        return
    _WIRING_FAULTS_LOGGED.add(key)
    logger.error(*args)


def enabled_extractors() -> tuple[str, ...]:
    """The routed extractors this deployment will ACCEPT at submit.

    `SUPPORTED_EXTRACTORS` is what is ROUTED -- it says where an extractor's
    work would be dispatched. That is not the same question as whether anything
    DRAINS the queue it names, and the backend cannot see the worker fleet's
    subscription list: `SubmitView`'s `get_plugin("agent_kv")` probe is
    per-deployment, so it is already truthy wherever `table` shipped and tells
    us nothing about `kv`.

    Read per call rather than at import, so a deployment's setting -- and a
    test's `override_settings` -- is the thing that decides, not the order the
    module happened to be imported in.
    """
    # The master stop, checked BEFORE the per-extractor table: it stops every
    # extractor whatever its own flag says, including a flag a later extractor
    # adds. `settings/base.py`'s clamp warning names this setting as the way to
    # stop agentic extraction, and that promise is only true if it is honoured
    # here, ahead of the per-extractor flags.
    if not settings.AGENT_KV_EXTRACTION_ENABLED:
        return ()
    enabled = []
    for name in SUPPORTED_EXTRACTORS:
        # One lookup, and a MISSING entry refuses. An earlier version used
        # a default of "accept", which made the no-decision case accept
        # everywhere -- and because `or` short-circuits, the `[name]` lookup
        # that would have raised was unreachable. That is the
        # 202-into-an-undrained-queue shape this table exists to prevent, so
        # the structure has to carry it rather than the derived test alone.
        gate = _EXTRACTOR_ENABLE_FLAGS.get(name, _NO_DECISION)
        if gate is _NO_DECISION:
            _log_wiring_fault_once(
                "no-decision",
                name,
                "agent_kv: extractor %r is routed but has no entry in "
                "_EXTRACTOR_ENABLE_FLAGS; refusing it at submit. Add a setting "
                "name to gate it.",
                name,
            )
            continue
        # `getattr(settings, gate, False)` conflated two different things, one
        # level below the conflation `_NO_DECISION` was introduced to end: a
        # setting this deployment does not define read exactly like a flag
        # deliberately set false. The operator then sets the variable, nothing
        # changes, and the refusal message tells them the extractor "is not
        # enabled" -- which is the opposite of the truth, because they did
        # enable it.
        #
        # A derived test cannot close this: `override_settings` FABRICATES the
        # attribute on the settings object whether or not the settings module
        # defines it, so every `@override_settings(AGENT_KV_..._ENABLED=...)`
        # case here passes against a settings module that never declares the
        # name. Verified by probe. So the check has to be at runtime.
        if not hasattr(settings, gate):
            _log_wiring_fault_once(
                "undefined-setting",
                name,
                "agent_kv: extractor %r is gated on setting %r, which this "
                "deployment's settings do not define; refusing it at submit. "
                "This is a wiring bug, NOT the operator's flag being off -- "
                "setting %s in the environment will not change it.",
                name,
                gate,
                gate,
            )
            continue
        if getattr(settings, gate):
            enabled.append(name)
    return tuple(enabled)


def _classify_path(path: str) -> str:
    """Classify a staged file, looking inside a zip when that is all we get."""
    mime_type = magic.from_file(path, mime=True)
    if mime_type in ZIP_CANDIDATE_MIME_TYPES:
        try:
            return identify_zip_container(path) or mime_type
        except Exception:
            # The archive is untrusted, and reading one raises more than any
            # list keeps up with: RuntimeError for an encrypted member,
            # NotImplementedError for an unknown compression method,
            # `zlib.error` for corrupt data, EOFError for a truncated stream.
            # Whatever it raises, it is a zip we cannot see into, not a 500.
            return mime_type
    return mime_type


def _content_mime_type(f) -> str:
    """The upload's type, read from its bytes rather than its name or header.

    A wrapper-only answer is classified again from a path: the temp file Django
    already spilled a large upload to, or a spill of a small in-memory one.
    Leaves the stream at the start for the readers after this.
    """
    sample = f.read(MIME_SAMPLE_BYTES)
    f.seek(0)
    mime_type = magic.from_buffer(sample, mime=True)
    if mime_type in WRAPPER_MIME_TYPES:
        temporary_file_path = getattr(f, "temporary_file_path", None)
        if temporary_file_path is not None:
            mime_type = _classify_path(temporary_file_path())
        else:
            with tempfile.NamedTemporaryFile(suffix=".upload") as spill:
                for chunk in f.chunks():
                    spill.write(chunk)
                spill.flush()
                f.seek(0)
                mime_type = _classify_path(spill.name)
    return resolve_inconclusive_mime_type(mime_type, sample)


def named_by_content(f):
    """Give a fetched document the extension its bytes call for, if it has none.

    An object key need not end in a file extension. The type comes from the
    bytes, so this accepts nothing ``validated_upload`` would refuse, and a
    supported extension that contradicts the content is left to be refused.
    """
    if _extension(f) in ALLOWED_EXTENSIONS:
        return f
    mime_type = _content_mime_type(f)
    for ext, mime_types in CONTENT_TYPES_BY_EXTENSION.items():
        if mime_type in mime_types:
            f.name = f"{f.name or 'document'}{ext}"
            break
    return f


class UploadRefused(Exception):
    """One document failed a §6.1 gate, carrying the caller-facing message.

    Not a ``serializers.ValidationError``, because the SAME gates now run in
    two places that owe the caller different things. A `file` upload is
    present at validation time, so its refusal is a 400; one of several
    `files` is that file's `error` in the 202 body. So is that of a document
    fetched from a presigned URL, which does not exist until the view has taken
    a concurrency slot and downloaded it.

    Each side translates; neither owns a second copy of the rules.

    ``field`` names the REQUEST field at fault when it is not the document:
    "page_start 9 is past the end of a 2-page document" is a complaint about
    the range, not about the file, and keying it under the upload would send
    the caller looking at the wrong thing.
    """

    def __init__(self, message: str, *, field: str | None = None):
        super().__init__(message)
        self.message = message
        self.field = field


def _extension(f) -> str:
    name = (f.name or "").lower()
    return "." + name.rsplit(".", 1)[-1] if "." in name else ""


def validated_upload(f):
    """Extension, size and content-type gate for one document (spec §6.1).

    Lifted out of ``SubmitSerializer.validate_file`` so every path that can
    produce a document -- the single `file` field, each element of `files`, and
    each file fetched from `presigned_urls` -- runs the identical gate. Keeping
    copies would have let them drift, and the drift would be invisible: a
    15-file batch whose third file is a renamed `.exe` would reach staging.

    The content type is read from the BYTES, never from the name or from a
    server's `Content-Type` header, which is what makes this safe to run on a
    file fetched from a URL.

    Raises:
        UploadRefused: the document fails one of the three gates.
    """
    ext = _extension(f)
    if ext not in ALLOWED_EXTENSIONS:
        raise UploadRefused(
            f"Unsupported file type '{ext}'; allowed: {sorted(ALLOWED_EXTENSIONS)}"
        )
    max_bytes = settings.AGENT_KV_MAX_FILE_SIZE_MB * 1024 * 1024
    if f.size > max_bytes:
        raise UploadRefused(f"File exceeds {settings.AGENT_KV_MAX_FILE_SIZE_MB}MB limit")
    mime_type = _content_mime_type(f)
    if mime_type not in CONTENT_TYPES_BY_EXTENSION[ext]:
        raise UploadRefused(
            f"File content ({mime_type}) does not match its '{ext}' extension"
        )
    return f


def page_counts(f, start: int, end: int | None) -> tuple[int | None, int | None]:
    """``(pages_total, pages_selected)`` for one document, with §6.1 applied.

    Per document, not per request: the page range is job-level but the counts
    are not, so a batch pairing a 3-page PDF with a 300-page one must refuse
    the second on its own count.

    Both are None for Excel, which has no page concept pre-OCR (spec §6.1):
    the size cap is already enforced and the engine enforces the post-OCR cap.

    Raises:
        UploadRefused: the document is over the page cap, unreadable, or the
            requested range starts past its end.
    """
    ext = "." + (f.name or "").lower().rsplit(".", 1)[-1]
    if ext not in PDF_LIKE:
        return None, None
    try:
        with pdfplumber.open(f) as pdf:
            pages_total = len(pdf.pages)
    except Exception:
        raise UploadRefused("Unreadable PDF") from None
    finally:
        f.seek(0)
    if start > pages_total:
        raise UploadRefused(
            f"page_start {start} is past the end of a {pages_total}-page document",
            field="page_start",
        )
    # The cap is on the DOCUMENT, not on the selected range, and the reason is
    # billing rather than tidiness.
    #
    # This briefly compared `pages_selected` instead, on the premise that
    # "pages 1-5 of a 400-page PDF is five pages of OCR". That premise is
    # false. The engine renders EVERY page (`convert_pdf_to_images(
    # file_content, dir)`) and OCRs the whole file -- `X2Text.process` takes
    # `input_file_path` and no range at all -- and `load_pages(starting_page=,
    # ending_page=)` filters afterwards, choosing only which rendered pages
    # the agents look at. So pages 1-5 of a 400-page document costs 400 pages
    # of OCR and is billed for 400.
    #
    # The worker refuses on `pages_total` too (cloud `api_binding.py`), so
    # accepting here only moves the refusal past the 202, the concurrency slot
    # and the staged upload.
    if pages_total > settings.AGENT_KV_MAX_PAGES:
        raise UploadRefused(
            f"Document has {pages_total} pages; max is "
            f"{settings.AGENT_KV_MAX_PAGES} (§6.1). A page range does not "
            "reduce this: the whole document is OCR'd and billed regardless "
            "of page_start/page_end"
        )
    # `pages_selected` is the honest count of what will be EXTRACTED, which is
    # what the status document reports.
    last_page = pages_total if end is None else min(end, pages_total)
    return pages_total, last_page - start + 1


# Without this the field renders as `format: uri` -- right for a response,
# wrong for a multipart request body, and the generated clients then emit
# `str` for it. The direction-aware rule in drf-spectacular only emits
# `binary` under `COMPONENT_SPLIT_REQUEST`, which this project does not set,
# so the annotation is the only thing that produces it. `api_v2.serializers`
# carries the same decorator on its own `UploadField`, for the same reason;
# this class's docstring claimed the fix for years while the decorator was
# missing, which nothing caught until these views reached the published spec.
@extend_schema_field(OpenApiTypes.BINARY)
class UploadField(serializers.FileField):
    """A multipart upload, gated by ``validated_upload`` as it is read in.

    Named for the same reason ``api_v2.serializers.UploadField`` is: a bare
    ``FileField`` renders as ``format: uri`` in the OpenAPI schema, which is
    right for a response and wrong for a multipart request body, and the
    generated clients then emit ``str`` for it.
    """

    def to_internal_value(self, data):
        try:
            return validated_upload(super().to_internal_value(data))
        except UploadRefused as refusal:
            raise serializers.ValidationError(refusal.message) from None


@extend_schema_field(OpenApiTypes.BINARY)
class BatchUploadField(serializers.FileField):
    """One of several `files`, gated later by ``SubmitSerializer._file_spec``.

    Not here, because one bad document must not refuse the others.
    """

    def __init__(self, **kwargs):
        super().__init__(allow_empty_file=True, **kwargs)


def _never_selects_on_table(rules: dict) -> bool:
    """Whether `rules` can never select a job whose only extractor is `table`.

    `conditions` address the per-key audit entries, which only `kv` returns,
    so on a `table` job every condition finds nothing. Under `match: "all"`
    that sinks the whole document. Under the default `match: "any"` a
    `rule_json` tree can still carry it, and then the request works exactly as
    written, so it is not refused.
    """
    if not rules.get("conditions"):
        return False
    if rules.get("match") == "all":
        return True
    return not rules.get("rule_json")


class DepthGuardedJSONField(serializers.JSONField):
    """A `JSONField` whose too-deep input is a 400 rather than a 500.

    DRF decodes the value itself, so a `validate_<field>` method cannot guard
    it: on a multipart request -- the only shape that carries a file, so the
    live one here -- `get_value` tags the part as a JSON string and
    `to_internal_value` runs `json.loads` on it, catching only
    `(TypeError, ValueError)`. `RecursionError` is a `RuntimeError` subclass,
    so it escapes.

    That puts it ahead of every check the field's validator performs,
    including the feature flag and the byte cap: measured on the pinned
    3.12, `[` x 9998 raises at 19,996 bytes, under the 20,000-byte cap.
    `validate_extractors` guards the same hazard, but it decodes its own
    payload and can do it inline; a field DRF decodes has to be guarded here.
    """

    def to_internal_value(self, data):
        try:
            return super().to_internal_value(data)
        except RecursionError:
            # Depth is not named as a number: the limit is the interpreter's,
            # not ours. Same wording as `validate_extractors` for the same
            # reason -- the payload is malformed for this endpoint and the
            # caller can act on the message.
            raise serializers.ValidationError(
                f"{self.field_name} is nested too deeply to parse"
            ) from None


def _contains_nul(value) -> bool:
    """Whether any string in `value` -- key or scalar -- holds a real NUL.

    Iterative because the depth is the caller's: the value is bounded only by
    what `json.loads` accepted, which is deeper than a Python recursion over
    it could follow.
    """
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            if "\x00" in item:
                return True
        elif isinstance(item, dict):
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return False


def reject_unstorable_json(value, field_name: str) -> str:
    """Refuse what `json.loads` accepts and the `jsonb` column cannot store.

    Returns the encoded form, so a caller can take its byte length without
    encoding twice.

    All three would otherwise reach `job.save()` and fail there -- a 500,
    after the request has taken a concurrency slot and staged its input.

    Infinity and the surrogates are checked on the ENCODED form: both are
    properties of encoding the document as a whole, and the documents this
    guards are passed through unwalked, so no per-key check can see inside
    them. NUL is checked on the DECODED value instead -- `json.dumps` escapes
    a real NUL and a literal backslash alike, so the encoded text cannot tell
    a stored NUL from the six characters a caller wrote, and the substring
    check this replaced refused a string carrying no NUL at all.

    Only the multipart path is exposed, which is what makes this a real
    hazard rather than a theoretical one: DRF's own `json` wrapper sets
    `parse_constant` to refuse the `Infinity`/`NaN` *literals* and disallows
    them on the way out, so the plain-dict branch (`json.dumps`) already
    refuses them. `1e400` is not a literal, though -- it is a number token
    that overflows to `inf` inside `json.loads`, so it slips through on the
    `is_json_string` branch, which is the branch a file upload takes.
    """
    try:
        # `allow_nan=False` rejects Infinity and NaN. JSON has no literal for
        # either, but `json.loads` produces them from overflow, and the
        # default `allow_nan` would then re-emit the non-standard `Infinity`.
        encoded = json.dumps(value, allow_nan=False)
        # A lone surrogate survives `json.loads`, and the default
        # `ensure_ascii` re-escapes it, so it survives the dump above too --
        # it fails only when the value itself is encoded on the way to the
        # column. Re-dumping without the escaping is what surfaces it.
        json.dumps(value, ensure_ascii=False).encode("utf-8")
    # BEFORE the `ValueError` clause: it is a subclass of one.
    except UnicodeEncodeError as e:
        raise serializers.ValidationError(
            f"{field_name} must not contain unpaired surrogates"
        ) from e
    except ValueError as e:
        raise serializers.ValidationError(
            f"{field_name} must not contain Infinity or NaN"
        ) from e
    except RecursionError as e:
        # A `RuntimeError`, so neither clause above catches it, and an escape
        # here is a 500 on a document the caller controls. Insurance rather
        # than a live bug -- on CPython 3.12 anything that parsed can be
        # re-encoded; `test_a_document_too_deep_to_re_encode_is_a_400_not_a_500`
        # carries the measurement and why it is not asserted as a depth.
        raise serializers.ValidationError(
            f"{field_name} is nested too deeply to validate"
        ) from e
    if _contains_nul(value):
        raise serializers.ValidationError(f"{field_name} must not contain NUL")
    return encoded


class KVOptionsSerializer(serializers.Serializer):
    """The `kv` extractor's own knobs (spec §7.1).

    These used to be top-level submit fields. They are extractor-scoped now
    because they are meaningless to any other extractor -- `qa` and `challenge`
    describe the KV agent pipeline, not "the request".
    """

    qa = serializers.BooleanField(required=False, default=True)
    challenge = serializers.BooleanField(required=False, default=True)
    extraction_mode = serializers.ChoiceField(
        required=False, choices=EXTRACTION_MODES, default="whole-doc"
    )
    structured_output = serializers.BooleanField(required=False, default=False)
    calculations = serializers.CharField(required=False, allow_blank=True, default="")
    document_class = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=256
    )
    # 200k characters: schemas whose field instructions run to ~160k characters (a form
    # that spells out each of its own copies of a field) were refused at 50k; the engine
    # and storage take the text as-is, and every extraction pass carries it, so its cost
    # scales with length.
    key_notes = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=200_000
    )
    enable_highlight = serializers.BooleanField(required=False, default=False)
    enable_word_confidence = serializers.BooleanField(required=False, default=False)

    def validate_enable_highlight(self, v):
        if v and not settings.AGENT_KV_HIGHLIGHT_ENABLED:
            raise serializers.ValidationError(
                "highlight data is not available on this deployment yet"
            )
        return v

    def validate_calculations(self, v):
        if v and not settings.AGENT_KV_CALCULATIONS_ENABLED:
            raise serializers.ValidationError(
                "calculations is not available on this deployment yet"
            )
        if len(v.encode("utf-8")) > settings.AGENT_KV_MAX_CALCULATIONS_BYTES:
            raise serializers.ValidationError(
                f"calculations exceeds {settings.AGENT_KV_MAX_CALCULATIONS_BYTES} bytes"
            )
        return v

    def validate_structured_output(self, v):
        if v and not settings.AGENT_KV_STRUCTURED_OUTPUT_ENABLED:
            raise serializers.ValidationError(
                "structured_output is not available on this deployment yet"
            )
        return v

    def validate(self, data):
        # DRF silently DROPS unknown fields. For per-extractor options that is
        # the wrong default: an option aimed at the wrong extractor (or a typo)
        # would be discarded and the job would run with a silently different
        # configuration than the caller asked for. Reject instead.
        unknown = set(self.initial_data) - set(self.fields)
        _refuse_job_level_option(unknown)
        if unknown:
            raise serializers.ValidationError(
                f"unknown options for extractor 'kv': {sorted(unknown)}"
            )
        # Word confidence is meaningless without the line metadata highlight
        # fetches, and Prompt Studio forces it off for the same reason rather
        # than erroring (`answer_prompt.py`). Here it is a 400: that path is a
        # UI toggle a user can see, this is an API field a caller set on
        # purpose, and silently ignoring it would return a result missing data
        # they asked for with nothing saying why.
        if data.get("enable_word_confidence") and not data.get("enable_highlight"):
            raise serializers.ValidationError(
                {
                    "enable_word_confidence": (
                        "requires enable_highlight: word confidence is derived "
                        "from the highlight line metadata"
                    )
                }
            )
        return data


class TableOptionsSerializer(serializers.Serializer):
    """The `table` extractor's own knobs (spec §7.1).

    Deliberately a subset of what the IDE path accepts: `output_path` and the
    IDE callback hints (`prompt_key`, `doc_name`) are meaningless on the blind
    API.

    **`enable_highlight` is free on this extractor too**, which an earlier
    version of this docstring got wrong. It claimed the engine's
    `HighlightValidator` ("Agent 3.5", LLM-based row-to-line matching) made
    the option cost a per-page LLM call. Agent 3.5 is real and is one
    LLM call per page, but it runs only when `RunnerConfig.highlight_validator`
    is set, and the blind API's binding never constructs one -- it is an IDE
    stage. The OCR fetch is unconditional on both extractors. So what the flag
    turns on is the deterministic row-to-line mapping the engine was already
    computing and discarding.

    These flags stay per-extractor anyway, because what they RETURN differs:
    `kv` attaches a box and a confidence to each key, `table` returns one
    mapping for the whole table.

    **`enable_word_confidence` is not offered here**, unlike on `kv`. Per-word
    confidence arrives from the OCR as one list per line of the extracted
    text, so attaching it to a value needs that value's line numbers -- which
    `kv` has on `KeyResult.line_start`/`line_end` and the table result does
    not: `table` emits coordinates only.
    Refused rather than accepted-and-ignored: a caller who set it would
    otherwise get a result with no confidence in it and nothing saying why.

    **`enable_header_mapping` changes the result shape.** With it off, the
    engine returns `output.tables` as a flat list of row dicts. With it on, the
    engine wraps them as `{"header_mapping": ..., "rows": [...]}`
    (`runner.py:1712`; the executor's own enrichment path unwraps the same
    shape at `executor.py:577`). The API returns whichever the caller asked
    for, unchanged -- so a client that sets this flag must read `.rows`.
    """

    instructions = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=10_000
    )
    json_structure = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=100_000
    )
    enable_header_mapping = serializers.BooleanField(required=False, default=False)
    correct_number_separators = serializers.BooleanField(required=False, default=False)
    number_format = serializers.ChoiceField(
        required=False, choices=("US", "EU"), default="US"
    )
    enable_highlight = serializers.BooleanField(required=False, default=False)

    def validate_enable_highlight(self, v):
        if v and not settings.AGENT_KV_HIGHLIGHT_ENABLED:
            raise serializers.ValidationError(
                "highlight data is not available on this deployment yet"
            )
        return v

    def validate(self, data):
        # Same reason KVOptionsSerializer rejects unknowns: DRF drops them
        # silently, so an option aimed at the wrong extractor would be
        # discarded and the job would run with a configuration the caller
        # never asked for.
        unknown = set(self.initial_data) - set(self.fields)
        # `enable_word_confidence` IS a real option -- on `kv`. Named
        # explicitly so a caller who sent it to the wrong extractor is told
        # that, rather than reading "unknown option" for a field they can see
        # documented. See the class docstring for why `table` cannot serve it.
        _refuse_job_level_option(unknown)
        if "enable_word_confidence" in unknown:
            raise serializers.ValidationError(
                {
                    "enable_word_confidence": (
                        "not supported by the 'table' extractor: per-word "
                        "confidence is attached using a value's line numbers, "
                        "which table rows do not carry. Available on 'kv'."
                    )
                }
            )
        if unknown:
            raise serializers.ValidationError(
                f"unknown options for extractor '{TABLE_EXTRACTOR_NAME}': "
                f"{sorted(unknown)}"
            )
        return data


class TableKeysSerializer(serializers.Serializer):
    """The `table` extractor's `keys`.

    The wire format gives every extractor a `keys` member; for the table
    extractor the thing being asked for is a table, named by `target_table`
    (the engine's one required extraction parameter).
    """

    target_table = serializers.CharField(max_length=256)

    def validate(self, data):
        unknown = set(self.initial_data) - set(self.fields)
        if unknown:
            raise serializers.ValidationError(
                f"unknown keys for extractor '{TABLE_EXTRACTOR_NAME}': {sorted(unknown)}"
            )
        return data


# Each extractor's own validators. Keyed by the same names as EXTRACTOR_ROUTES;
# `test_every_supported_extractor_has_a_route_stage_list_and_options_serializer`
# keeps the three tables in step.
_OPTIONS_SERIALIZERS = {
    V1_EXTRACTOR_NAME: KVOptionsSerializer,
    TABLE_EXTRACTOR_NAME: TableOptionsSerializer,
}


class _ThreeRoleAdaptersSerializer(serializers.Serializer):
    """Shared base: the three adapter roles a caller names for an extractor.

    `extractor_name` is only used to name the extractor in the unknown-field
    error, so a knob aimed at the wrong extractor says which one it was aimed
    at. Subclasses set it; the field set and the validate() below are
    identical, because the two engines need the same three roles for the same
    reasons (see `TableAdaptersSerializer` for those reasons in full).
    """

    extractor_name = ""

    llm = serializers.UUIDField()
    lite_llm = serializers.UUIDField()
    x2text = serializers.UUIDField()

    def validate(self, data):
        unknown = set(self.initial_data) - set(self.fields)
        if unknown:
            raise serializers.ValidationError(
                f"unknown adapters for extractor '{self.extractor_name}': "
                f"{sorted(unknown)}"
            )
        return data


class TableAdaptersSerializer(_ThreeRoleAdaptersSerializer):
    """The platform adapters the `table` extractor runs on.

    **Why the caller names adapters rather than the operator configuring env
    vars.** The engine needs two LLMs and an OCR source. The IDE table path
    resolves all three from platform adapter instances the user configured
    (`agentic_table/executor.py` -> `LLM(adapter_instance_id=...)`,
    `X2Text(adapter_instance_id=...)`), and this API now does the same. That
    reverses spec D6, which specified system-level env configuration and "no
    end-user model control" -- a deliberate reversal, recorded here and in
    `docs/agent-kv-api.md`: the consumers are existing customers with
    accounts, so they already own adapters, and letting them choose puts model
    selection and LLM spend on the account that benefits from it.

    Field names follow the platform convention for naming adapters by ROLE,
    not by id: `prompt_profile_manager_v2.ProfileManager` declares `llm`,
    `x2text`, `embedding_model`, `vector_store`. Hence `llm` / `lite_llm` /
    `x2text` rather than `llm_adapter_id` and friends.

    `lite_llm` is separate because the engine uses a cheaper model for
    per-page presence detection and the advanced one for structure and
    extraction; collapsing them would silently multiply the cost of the
    highest-volume stage.
    """

    extractor_name = TABLE_EXTRACTOR_NAME


class KVAdaptersSerializer(_ThreeRoleAdaptersSerializer):
    """The adapters a caller may name for the `kv` extractor.

    The same three roles as the table extractor, for the same reason: the KV
    engine needs an advanced LLM, a cheaper one for per-page work, and an OCR
    source. The rationale in `TableAdaptersSerializer` applies verbatim.

    **Required or optional depends on the deployment.** Where platform models
    are off (`AGENT_KV_PLATFORM_MODELS_ENABLED` false: on-prem, regions
    without them) all three are required and a missing one is refused here, so
    the 400 comes before a concurrency slot is taken and before staging is
    billed. Where they are on, every role is optional: whatever the caller does
    not name runs on Unstract's models (`platform_models.resolve_kv_adapters`
    works out which). Either way a role the caller does not own, or one this
    serializer does not know (`ink_llm` is internal), is refused.
    """

    extractor_name = V1_EXTRACTOR_NAME

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if settings.AGENT_KV_PLATFORM_MODELS_ENABLED:
            for field in self.fields.values():
                field.required = False


#: Each extractor's own `adapters` validator, and which `AdapterTypes` each
#: role must be. An extractor absent from this table takes no adapters at all
#: and a supplied `adapters` block is a 400 (`_validated_adapter_shape`).
#:
#: Both shipped extractors are present, which is the point: there is no longer
#: one env-credentialed extractor and one adapter-credentialed one. `kv` joined
#: this table with the adapter migration. Note what the refusal actually was
#: while it was absent: NOT "takes no adapters" -- `kv` was not in
#: `EXTRACTOR_ROUTES` either, so `SUPPORTED_EXTRACTORS` was `('table',)` and
#: `validate_name` rejected the entry as an unknown extractor before
#: `_validated_adapter_shape` ever ran. The engine ran on operator credentials
#: for callers who had it enabled by other means.
#:
#: The roles here are the ones a CALLER may name. They must cover what each
#: executor requires of a caller, or a submit passes and the job fails mid-run:
#: `agentic_table` enforces its `API_REQUIRED_ADAPTERS`; `kv` additionally gets
#: its internal `ink_llm` role from `platform_models.resolve_kv_adapters`.
_ADAPTERS_SERIALIZERS = {
    V1_EXTRACTOR_NAME: (
        KVAdaptersSerializer,
        {
            "llm": AdapterTypes.LLM,
            "lite_llm": AdapterTypes.LLM,
            "x2text": AdapterTypes.X2TEXT,
        },
    ),
    TABLE_EXTRACTOR_NAME: (
        TableAdaptersSerializer,
        {
            "llm": AdapterTypes.LLM,
            "lite_llm": AdapterTypes.LLM,
            "x2text": AdapterTypes.X2TEXT,
        },
    ),
}


#: Each extractor's own `keys` validator. An extractor absent from this table
#: falls through to the schema compiler, which is `kv`'s contract: its `keys` IS
#: a compiled schema rather than a fixed set of fields.
_KEYS_SERIALIZERS = {
    TABLE_EXTRACTOR_NAME: TableKeysSerializer,
}


def _validated_adapter_shape(name: str, supplied) -> dict:
    """Validate an extractor's `adapters` block SHAPE only. No database.

    Returns `{role: "<uuid>"}` -- only the roles the caller named -- or `{}` for
    an extractor that takes none. For `kv` the full role map (the caller's own
    ids plus platform models for the rest) is worked out in the view, after the
    ownership check; this only refuses what no deployment setting could fix.

    Deliberately split from the tenancy check. This runs in the serializer, so
    it must stay free of the ORM -- `test_submit_serializer.py` is a unit suite
    with no database, and an adapter lookup here would make every submit test
    require one. What it does check is everything that needs no database:
    presence, that each id parses as a UUID, and that no unknown role was sent.

    **Ownership and type are checked in the VIEW**
    (`execution_views._resolved_adapters`), because they need the Bearer key's
    organization -- the same reason `_subscription_denial` lives there. Both
    still run before anything is staged or billed.
    """
    entry = _ADAPTERS_SERIALIZERS.get(name)
    if entry is None:
        if supplied:
            raise serializers.ValidationError(
                {"adapters": f"extractor '{name}' takes no adapters"}
            )
        return {}

    adapters_cls, _expected_types = entry
    ser = adapters_cls(data=supplied if isinstance(supplied, dict) else {})
    ser.is_valid(raise_exception=True)
    shape = {role: str(value) for role, value in ser.validated_data.items()}
    if name == V1_EXTRACTOR_NAME:
        resolve_kv_adapters(
            shape,
            platform_enabled=settings.AGENT_KV_PLATFORM_MODELS_ENABLED,
            caller_ocr_allowed=settings.AGENT_KV_CALLER_OCR_ALLOWED,
        )
    return shape


class ExtractorSerializer(serializers.Serializer):
    """One entry of the submit's `extractors` array (spec §7.0/§7.1)."""

    name = serializers.CharField()
    keys = serializers.JSONField()
    #: Sibling of `keys`/`options`, not nested inside them. These are the
    #: RESOURCES the extractor runs on, which `ProfileManager` likewise holds
    #: as fields on the owning object rather than inside a knobs blob -- and
    #: keeping them out of `options` leaves that member optional.
    adapters = serializers.DictField(required=False, default=dict)
    options = serializers.DictField(required=False, default=dict)

    def validate_name(self, v):
        enabled = enabled_extractors()
        if v in enabled:
            return v
        # Routed but not enabled here. Say so rather than reporting it as
        # unknown: "unknown" sends an integrator looking for a typo, and the
        # deployment -- not the request -- is what has to change.
        if v in SUPPORTED_EXTRACTORS:
            raise serializers.ValidationError(
                f"extractor '{v}' is not enabled on this deployment"
            )
        raise serializers.ValidationError(
            f"unknown extractor '{v}'; supported: {list(enabled)}"
        )

    def _validated_keys(self, name: str, spec):
        """Validate `keys` for the extractor named by the VALIDATED `name`.

        Not a `validate_keys` field validator, deliberately. That ran before
        object-level validation and branched on raw ``self.initial_data["name"]``
        -- while ``validate_name`` saw the value DRF had already trimmed
        (``CharField.trim_whitespace`` defaults True). So the extractor's
        identity was decided twice, under two different values:
        ``{"name": " table ", ...}`` passed the name check as ``table`` and then
        took the **kv** branch here, never running ``TableKeysSerializer``. A
        kv-shaped payload like ``{"target_table": {"description": "x"}}``
        compiles cleanly as a KV schema, so the submit returned **202** and
        dispatched to ``agentic_table`` with a `target_table` that is a dict
        rather than the string the binding requires -- the job staged, billed
        and then failed at the executor.

        Branching on `data["name"]` in ``validate()`` means the name is trimmed
        and already checked against ``enabled_extractors()`` exactly once.
        """
        keys_cls = _KEYS_SERIALIZERS.get(name)
        if keys_cls is not None:
            keys = keys_cls(data=spec if isinstance(spec, dict) else {})
            keys.is_valid(raise_exception=True)
            return keys.validated_data

        # kv (and any future extractor with no dedicated keys serializer): size
        # is capped on the SERIALIZED form -- the cap exists to bound parse and
        # compile cost, and `keys` arrives here already parsed out of the
        # `extractors` JSON. ensure_ascii=False so this measures the SAME bytes
        # the outer `extractors` cap measured.
        serialized = json.dumps(spec, ensure_ascii=False).encode("utf-8")
        if len(serialized) > settings.AGENT_KV_MAX_SCHEMA_BYTES:
            raise serializers.ValidationError({"keys": "keys schema too large"})
        # Called for what it REFUSES, not for what it returns. The
        # `CompiledSchema` used to be stashed on the serializer and collected
        # into a `{name: compiled}` dict by `SubmitSerializer`, which no
        # non-test code ever read: `dispatch_job` sends `schema=entry["keys"]`,
        # the raw dict, and the engine re-compiles it on its own (see the
        # docstring on `compile.py` -- the caps are a submit-time gate, not an
        # invariant the engine re-checks). Plumbing the compiled form through
        # instead is not an option the queue allows: it would have to survive
        # JSON round-tripping to the executor, which is exactly why the engine
        # recompiles. So the dead attribute is gone rather than left to read as
        # plumbing that exists. What this call is for is the 400 below.
        try:
            compile_schema(spec, KV_SCHEMA_CAPS)
        except SchemaError as e:
            raise serializers.ValidationError({"keys": str(e)})
        return spec

    def validate(self, data):
        # Same reason the options block rejects unknowns, one level up: DRF drops
        # unrecognised keys, so `"option"` or `"Options"` for `"options"` would
        # be discarded whole, `options` would default to {}, and the job would
        # run with qa=True/challenge=True -- roughly double the LLM spend the
        # caller asked for, with a 202 and no indication anything was ignored.
        unknown = set(self.initial_data) - set(self.fields)
        if unknown:
            raise serializers.ValidationError(
                f"unknown keys on extractor entry: {sorted(unknown)}"
            )
        name = data["name"]
        data["keys"] = self._validated_keys(name, data.get("keys"))
        opts_cls = _OPTIONS_SERIALIZERS[name]
        opts = opts_cls(data=data.get("options") or {})
        opts.is_valid(raise_exception=True)
        data["options"] = opts.validated_data
        return data


def check_webhook_url(value: str, name: str = "webhook_url") -> str:
    """Refuse on save or submit a URL that should never be dialled.

    Shared by a request's `webhook_url` and a key's notifications.

    `URLField` alone accepts `http://`, `localhost` and private address
    literals. For a request's `webhook_url`, `send_webhook` is called
    without `allow_http`, so the sink allows https to public hosts only.
    The caller therefore got a 202 and a webhook that never arrived,
    with nothing in the response contradicting the "https-only" promise in
    the docs -- and on the cancel path `agent_kv_cancelled` treats the
    refusal as a delivery failure and burns its whole retry budget on a
    URL that cannot work.

    `resolve=False`, matching `notification_v2.serializers`: DNS has no
    timeout and this runs on the request thread, so a hostname pointing
    inward is accepted here and refused at the sink, which does resolve.
    The syntactic checks -- scheme, credentials in the URL, parser
    disagreement, address literals -- all still run.
    """
    if not value:
        return value
    if settings.AGENT_KV_WEBHOOK_INSECURE_ALLOW_HTTP_PRIVATE:
        # Test/dev only, unset in production. `ide_callback` reads the same
        # waiver when it delivers a request's `webhook_url`. The notification
        # worker, which delivers a key's notifications, does not: it still
        # refuses a private host.
        return value
    reason = webhook_url_refusal(value, allowed_schemes=("https",), resolve=False)
    if reason is not None:
        raise serializers.ValidationError(
            f"{name} must be an https URL on a public host ({reason})"
        )
    return value


class SubmitSerializer(serializers.Serializer):
    """Submit-time validation: every §6.1 cap lives here, before any paid work.

    The wire format is extractor-scoped (§7.0): per-extractor schema and knobs
    live inside `extractors`, and only fields describing the REQUEST stay top
    level. There is deliberately no alias for the old flat shape.
    """

    #: Combined cap on `file`/`files`, matching the API-deployment endpoint's
    #: ``ExecutionRequestSerializer.MAX_FILES_ALLOWED`` so a caller who sized a
    #: batch for one endpoint does not have to resize it for the other.
    MAX_FILES_ALLOWED = 32

    # Two spellings of the same thing, exactly one of which may be used.
    #
    # `file` is the shape this endpoint shipped and documented, so it stays:
    # removing it would 400 every caller written against the published API for
    # a feature they never asked for. `files` is the batch form. Which one the
    # request used also decides the RESPONSE shape (see `SubmitView.post`) --
    # an old caller keeps the flat job body it parses today, and a `files`
    # caller gets the batch body, whether it passed one file or thirty-two.
    file = UploadField(required=False)
    # `max_length` so the generated spec publishes `maxItems`. The prose said
    # "up to 32" and the schema carried no bound at all, so a generated client
    # happily built a 50-file request and learned the cap from a 400. It is an
    # upper bound, not the whole rule -- the real cap is COMBINED with
    # `presigned_urls` below, which no per-field constraint can express, so
    # `validate` still owns that and still produces the message naming both.
    files = serializers.ListField(
        child=BatchUploadField(),
        required=False,
        max_length=MAX_FILES_ALLOWED,
        # The custom message is load-bearing, not cosmetic. A field-level
        # `max_length` is checked BEFORE `validate`, so adding it made a 33-file
        # upload answer DRF's generic "Ensure this field has no more than 32
        # elements" instead of the message that names the combined rule -- the
        # caller then halves `files`, keeps 20 presigned URLs, and is refused
        # again for a reason they were never told. `validate` still owns the
        # genuinely combined case and still reports the real total.
        error_messages={
            "max_length": (
                "the maximum is {max_length} documents per request (uploads "
                "and presigned URLs combined)"
            )
        },
    )
    # Documents the caller already has in their own S3 bucket. Combined with
    # `files` against MAX_FILES_ALLOWED, because what the cap bounds is
    # documents per request, not uploads per request.
    #
    # Only the URL is checked here. The DOCUMENT is checked after the view has
    # taken a concurrency slot and fetched it -- it does not exist before
    # then, and fetching at validation time would mean downloading up to 32
    # documents before this request held any claim on the organisation's
    # capacity. So a bad URL is a 400 and a bad document behind a good URL is
    # that file's `error` in the 202.
    presigned_urls = serializers.ListField(
        child=serializers.CharField(max_length=2048, allow_blank=False),
        required=False,
        # Same upper bound, same caveat and same reason for the message as
        # `files` above: published so a generated client sees one, while
        # `validate` owns the combined rule.
        max_length=MAX_FILES_ALLOWED,
        error_messages={
            "max_length": (
                "the maximum is {max_length} documents per request (uploads "
                "and presigned URLs combined)"
            )
        },
    )
    extractors = serializers.CharField()  # JSON array string, or a file part
    # Job-level: the page range drives the shared OCR pass and the §6.1 page
    # cap, so it cannot differ between extractors reading the same document.
    page_start = serializers.IntegerField(required=False, default=1, min_value=1)
    page_end = serializers.IntegerField(
        required=False, default=None, allow_null=True, min_value=1
    )
    timeout = serializers.IntegerField(required=False, default=0, min_value=0)
    # Job-level for the same reason as the page range: in a job running `kv`
    # and `table` both read one document, and they must agree on whether its
    # OCR text or its page images are the authority for values.
    extraction_priority = serializers.ChoiceField(
        choices=EXTRACTION_PRIORITIES, required=False, default="text"
    )
    tags = serializers.ListField(
        child=serializers.CharField(max_length=64),
        required=False,
        default=list,
        max_length=20,
    )
    custom_data = DepthGuardedJSONField(required=False, default=None, allow_null=True)
    # Mirrors the documented `hitl_queue_name` on API deployments, same name and
    # same type, so a caller who knows that feature knows this one. Naming a
    # queue is the whole opt-in: absent means no review push.
    # `allow_blank=True` because the field declares `default=""`: a generated
    # client that materialises a declared default sends the empty string, and
    # refusing it would 400 every submit that names no queue. `webhook_url`
    # beside this one already does both.
    hitl_queue_name = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=50
    )
    # Decides WHETHER a completed job is pushed. Absent means push every
    # completed job, which is the behaviour `hitl_queue_name` shipped with.
    hitl_rules = DepthGuardedJSONField(required=False, default=None, allow_null=True)
    # Names a review PACKET instead of, or as well as, a queue. A packet push
    # is unconditional -- it beats the queue name and any rules -- which is
    # the precedence the API-deployment endpoint documents and enforces.
    # Blank allowed for the same reason as `hitl_queue_name` above.
    hitl_packet_id = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=16
    )
    webhook_url = serializers.URLField(
        required=False, allow_blank=True, default="", max_length=1024
    )

    def validate_custom_data(self, value):
        """A JSON object, capped.

        `api_v2.serializers.validate_custom_data` checks only that it is a
        dict, which is where the object rule comes from -- but it caps nothing,
        so the cap here is modelled on `calculations` instead. Three reasons it
        needs one: the value is stored on the job row, echoed in every status
        and result response for the life of the job, and substituted into
        prompt text that is then sent to a model and billed by token.

        Arrays and scalars are refused rather than coerced. `{{custom_data.x}}`
        is a dotted-path lookup, so a non-object has no addressable key and
        every placeholder referencing it would fail at submit anyway -- a
        clear 400 on the container beats a confusing one on each key.

        `reject_unstorable_json` covers the three values that reach the
        `jsonb` column and fail there. This field has a second reason to want
        it: the value is substituted into prompt text, so an unpaired
        surrogate would also break the request to the model.
        """
        if value is None:
            return value
        if not isinstance(value, dict):
            raise serializers.ValidationError(
                "custom_data must be a JSON object (not an array or a scalar): "
                "`{{custom_data.<key>}}` addresses it by key"
            )
        size = len(reject_unstorable_json(value, "custom_data").encode("utf-8"))
        if size > settings.AGENT_KV_MAX_CUSTOM_DATA_BYTES:
            raise serializers.ValidationError(
                f"custom_data is {size} bytes, over the "
                f"{settings.AGENT_KV_MAX_CUSTOM_DATA_BYTES}-byte limit"
            )
        return value

    def validate_presigned_urls(self, urls):
        """Scheme, host and egress checks per URL, keyed by index."""
        refusals = {
            i: refusal
            for i, refusal in ((i, presigned.url_refusal(u)) for i, u in enumerate(urls))
            if refusal is not None
        }
        if refusals:
            raise serializers.ValidationError(refusals)
        return urls

    def validate_hitl_queue_name(self, value):
        """Refused when the feature is off, rather than accepted and dropped.

        That is the exact failure `custom_data` itself shipped with: accepted
        by the serializer, stored, and never reaching anything. A caller who
        names a queue on a deployment without HITL would otherwise get a 202
        and no review, with nothing in the response saying so.
        """
        if not value:
            return value
        if not settings.AGENT_KV_HITL_ENABLED:
            raise serializers.ValidationError(
                "human review is not available on this deployment"
            )
        if not re.fullmatch(HITL_QUEUE_NAME_RE, value):
            raise serializers.ValidationError(
                "hitl_queue_name may contain only letters, digits, hyphens and "
                "underscores, and must be 1-50 characters"
            )
        return value

    def validate_hitl_packet_id(self, value):
        """A packet's short id: letters, digits, hyphens and underscores.

        Gated on `AGENT_KV_HITL_ENABLED`, like the two fields above, rather
        than on whether the review app is installed: the flag is this
        endpoint's own switch, and a deployment that has the app but has not
        enabled review would otherwise accept the field and never push it. The
        length in the message is read from the field's own `max_length`, so it
        cannot drift from what is enforced.

        Not validated against the packets that actually exist: that lookup
        belongs to the review app, happens at finalize, and a packet can be
        created or closed between submit and then. A packet id this endpoint
        cannot route to is a failed push recorded on the row, the same as any
        other, rather than a 400 on a request that was well-formed when it
        arrived.
        """
        if not value:
            return value
        if not settings.AGENT_KV_HITL_ENABLED:
            raise serializers.ValidationError(
                "human review is not available on this deployment"
            )
        if not re.fullmatch(r"[A-Za-z0-9_-]+", value):
            raise serializers.ValidationError(
                "hitl_packet_id may contain only letters, digits, hyphens and "
                f"underscores, and must be 1-{self.fields['hitl_packet_id'].max_length}"
                " characters"
            )
        return value

    def validate_hitl_rules(self, value):
        """Shape-check the rules here, so a bad one is a 400 on this request.

        The vocabulary lives in `hitl_rules.py` and is shared with the review
        app's translation, so a metric accepted here is one that side can
        evaluate. Refused when the feature is off, for the same reason
        `hitl_queue_name` is: accepted-and-ignored is the failure mode this
        API already decided against.
        """
        if value is None:
            return value
        if not settings.AGENT_KV_HITL_ENABLED:
            raise serializers.ValidationError(
                "human review is not available on this deployment"
            )
        # The flag says the feature is wanted; it does not say the evaluator
        # is present. Those two halves merge independently, so refuse rather
        # than accept rules this build cannot apply -- the finalize gate
        # fails open, so accepting them would push every job instead.
        # Imported here, like every other reach into the review app.
        from agent_kv.hitl import rules_gate_available

        if not rules_gate_available():
            raise serializers.ValidationError(
                "human review rules are not available on this deployment"
            )
        size = len(reject_unstorable_json(value, "hitl_rules").encode("utf-8"))
        if size > settings.AGENT_KV_MAX_HITL_RULES_BYTES:
            raise serializers.ValidationError(
                f"hitl_rules is {size} bytes, over the "
                f"{settings.AGENT_KV_MAX_HITL_RULES_BYTES}-byte limit"
            )
        try:
            return validate_hitl_rules(value)
        except RuleError as e:
            raise serializers.ValidationError(str(e)) from e

    def validate_webhook_url(self, value):
        return check_webhook_url(value)

    #: One entry per document the request asks for, in request order -- every
    #: upload first, then every presigned URL. Each is a dict of:
    #:
    #: * ``upload`` -- the uploaded file, or None for a presigned URL, whose
    #:   document does not exist until the view fetches it.
    #: * ``url`` -- the presigned URL, or None for an upload.
    #: * ``pages_total`` -- measured page count of the document. None for
    #:   Excel, which has no pre-OCR page concept, and None for a presigned
    #:   URL until the view has fetched and measured it. This is what metering
    #:   and the status document report, and it is what `AGENT_KV_MAX_PAGES` is
    #:   compared against -- the cap is on the DOCUMENT, not on the selected
    #:   range; see `page_counts`.
    #: * ``pages_selected`` -- how many pages the request actually asks to
    #:   process, after `page_start` / `page_end`. None in the same two cases.
    #:
    #: A list rather than two scalars because the page range is job-level but
    #: the counts are per document: files 1 and 2 of a batch can be a 3-page
    #: and a 300-page PDF, and the second must be refused on its own count.
    #: ``SubmitView`` iterates this to build each job row. ``None`` until
    #: ``validate`` has run.
    file_specs: list | None = None
    #: Which document field the request used: "file" for the legacy single
    #: upload, "files" for anything that is a batch (`files`, `presigned_urls`
    #: or both). Decides both the error key for a per-document refusal and the
    #: shape of the 202 body. Read by ``SubmitView``, so it is deliberately
    #: not name-mangled or private.
    uploads_field: str = "files"

    def validate_timeout(self, v):
        if v > settings.AGENT_KV_MAX_TIMEOUT_SECONDS:
            raise serializers.ValidationError(
                f"timeout must be 0..{settings.AGENT_KV_MAX_TIMEOUT_SECONDS}"
            )
        return v

    def validate_extractors(self, raw):
        # §7.1: `extractors` may arrive as an inline JSON string OR a file part;
        # SubmitView reads a file-typed part into a string before constructing
        # the serializer, exactly as it did for the old `keys` field.
        if len(raw.encode("utf-8")) > settings.AGENT_KV_MAX_SCHEMA_BYTES:
            raise serializers.ValidationError("extractors payload too large")
        try:
            entries = json.loads(raw)
        except (ValueError, TypeError) as e:
            raise serializers.ValidationError(f"extractors is not valid JSON: {e}")
        except RecursionError:
            # NOT a ValueError, so the clause above does not catch it: it is a
            # RuntimeError subclass, and an uncaught one here is a 500 on a
            # request the caller controls entirely. `[` repeated a few thousand
            # times exhausts the decoder's recursion limit while occupying a
            # tiny fraction of AGENT_KV_MAX_SCHEMA_BYTES (256 KiB), so the byte
            # cap above is no defence at all -- the cheapest possible input
            # reaches it (Greptile P2).
            #
            # Reported as a validation error rather than re-raised, because it
            # IS one: the payload is malformed for this endpoint's purposes,
            # and the caller can act on the message. Depth is not named as a
            # number because the limit is the interpreter's, not ours.
            raise serializers.ValidationError("extractors is nested too deeply to parse")
        if not isinstance(entries, list) or not entries:
            raise serializers.ValidationError("extractors must be a non-empty JSON array")
        if len(entries) > len(SUPPORTED_EXTRACTORS):
            # Checked before the per-entry validation, so a payload of a
            # thousand entries costs one length check rather than a thousand
            # schema compiles. Duplicates are refused below, after names are
            # trimmed, so this bound is exact: one entry per extractor.
            raise serializers.ValidationError(
                f"at most {len(SUPPORTED_EXTRACTORS)} extractors per job, one of each"
            )
        # Guarded once over the decoded document: `keys` is a `JSONField` and
        # `options` a `DictField`, both stored unwalked in the `jsonb`
        # `dispatch_payload` of a QUEUED job. Ungated, a NUL in a leaf
        # description is a 202 while the organisation has a free slot and a 500
        # once it is at its ceiling -- one request, split by capacity.
        reject_unstorable_json(entries, "extractors")

        validated = []
        for i, entry in enumerate(entries):
            if not isinstance(entry, dict):
                raise serializers.ValidationError(f"extractors[{i}] must be an object")
            ser = ExtractorSerializer(data=entry)
            if not ser.is_valid():
                raise serializers.ValidationError({f"extractors[{i}]": ser.errors})
            data = ser.validated_data
            try:
                data["adapters"] = _validated_adapter_shape(
                    data["name"], data.get("adapters")
                )
            except serializers.ValidationError as e:
                raise serializers.ValidationError(
                    {f"extractors[{i}]": e.detail}
                ) from None
            validated.append(data)

        # One entry per extractor. Results and stages are keyed by extractor
        # name, so a second entry of the same name would have nowhere to go --
        # and running the same engine twice on one document is two requests.
        names = [entry["name"] for entry in validated]
        duplicated = sorted({name for name in names if names.count(name) > 1})
        if duplicated:
            raise serializers.ValidationError(
                f"each extractor may appear once per job; repeated: {duplicated}"
            )
        return validated

    def _normalized_uploads(self, data) -> tuple[list, list]:
        """``(uploads, urls)``, after deciding which document fields were used.

        `file` is the legacy single-document form and combines with nothing:
        `file` plus `files` would make `{"file": a, "files": [a]}` -- the
        obvious shape mid-migration -- submit and bill the same document
        twice, and `file` plus `presigned_urls` would be N+1 documents
        answered with the flat single-job body, which has nowhere to report
        the other N.

        `files` and `presigned_urls` DO combine: they are two ways of handing
        over a document, and the cap bounds documents per request rather than
        uploads per request.
        """
        single = data.pop("file", None)
        listed = data.pop("files", None)
        urls = list(data.get("presigned_urls") or [])
        if single is not None and (listed is not None or urls):
            raise serializers.ValidationError(
                {
                    "file": (
                        "`file` takes one document and combines with nothing: "
                        "use `files` and/or `presigned_urls` for a batch"
                    )
                }
            )
        if single is not None:
            self.uploads_field = "file"
            uploads = [single]
        else:
            self.uploads_field = "files"
            uploads = list(listed or [])
        total = len(uploads) + len(urls)
        if not total:
            # Keyed on `file`, not `files`: `file` is the spelling this
            # endpoint shipped with and the only one a pre-batch caller has
            # ever sent, so reporting their forgotten upload under `files`
            # named a field they do not use. A form-mapping client attaches
            # the message to the input the caller can actually fix.
            raise serializers.ValidationError(
                {
                    "file": (
                        "at least one document is required: pass `file`, "
                        "`files` or `presigned_urls`"
                    )
                }
            )
        if total > self.MAX_FILES_ALLOWED:
            raise serializers.ValidationError(
                {
                    "files": (
                        f"{total} documents were submitted; the maximum is "
                        f"{self.MAX_FILES_ALLOWED} (uploads and presigned URLs "
                        "combined)"
                    )
                }
            )
        if self.uploads_field == "files" and data.get("timeout"):
            # Sync mode holds the request open until the job terminalizes, and
            # with a per-organisation ceiling most of a batch is QUEUED rather
            # than running -- so waiting inline for N documents reliably
            # exceeds both AGENT_KV_MAX_TIMEOUT_SECONDS and whatever the proxy
            # in front of this allows, and the caller is left with a dropped
            # connection and no handle to the jobs that are now running and
            # being billed. Refused at submit, where it costs nothing, rather
            # than accepted and timed out.
            #
            # Keyed on the FIELD, not on `total > 1`. Anything that is not the
            # legacy `file` part answers the BATCH body, and the batch body has
            # no inline result to put a sync answer in -- so with `total == 1`
            # the old condition let `files=@a.pdf timeout=60` validate, and the
            # view then returned an immediate 202 and dropped the wait on the
            # floor. That is the accepted-and-ignored failure this API refuses
            # everywhere else, and the docs and this very message both read as
            # though one document in `files` were supported.
            raise serializers.ValidationError(
                {
                    "timeout": (
                        "sync mode needs the `file` field: send the document as "
                        "`file` with a timeout, or submit `files` with "
                        "timeout=0 and poll the batch"
                    )
                }
            )
        # Normalized back onto `data` under one key, so `validated_data` has a
        # single shape regardless of which spelling arrived.
        # `self.uploads_field` is what remembers the difference.
        data["files"] = uploads
        return uploads, urls

    def _file_spec(self, f, start: int, end: int | None) -> dict:
        """One upload's entry in `file_specs`, with the §6.1 gates applied.

        A refused `file` is a 400. One of several `files` carries the refusal
        as its ``error`` instead, so the others are still accepted.
        """
        spec = {"upload": f, "url": None, "pages_total": None, "pages_selected": None}
        try:
            if self.uploads_field == "files":
                if not f.size:
                    raise UploadRefused("The submitted file is empty.")
                validated_upload(f)
            spec["pages_total"], spec["pages_selected"] = page_counts(f, start, end)
        except UploadRefused as refusal:
            if self.uploads_field == "file":
                raise serializers.ValidationError(
                    {refusal.field or "file": refusal.message}
                ) from None
            spec["error"] = f"{f.name}: {refusal.message}"
        return spec

    def validate(self, data):
        # Both rule checks below stay MERGED into this method rather than
        # being added as a second `validate`: Python keeps only the last
        # definition in a class, so a second one silently replaces the first.
        # `ruff` F811 catches that in either direction and is the guard; a
        # test cannot be, since whichever check loses simply disappears.
        rules = data.get("hitl_rules")
        # "Rules need a queue" is NOT checked here. A queue can now come from
        # the key's review configuration or the organisation default, which
        # this serializer cannot see, so a request carrying rules and no queue
        # name is legitimate. `SubmitView.post` applies the check after
        # `hitl_config.resolve` has reconciled all three sources, which is the
        # only place that knows the answer.
        # A packet push is unconditional, so rules sent WITH one would be
        # accepted and never consulted. Refused, following exactly the split
        # the "rules need a queue" check below already draws: a contradiction
        # the CALLER wrote is their 400, while the same contradiction reached
        # through standing configuration is resolved silently in
        # `hitl_config.resolve` -- an administrator's rules must not start
        # 400ing requests from someone who cannot see them.
        if rules and data.get("hitl_packet_id"):
            raise serializers.ValidationError(
                {
                    "hitl_rules": (
                        "hitl_rules cannot be combined with hitl_packet_id: a "
                        "packet push is unconditional, so the rules would "
                        "never be consulted"
                    )
                }
            )
        # Refused rather than silently ignored, the same answer
        # `enable_word_confidence` already gets for being kv-only.
        if rules and _never_selects_on_table(rules):
            named = {e.get("name") for e in data.get("extractors") or []}
            if TABLE_EXTRACTOR_NAME in named and V1_EXTRACTOR_NAME not in named:
                raise serializers.ValidationError(
                    {
                        "hitl_rules": (
                            f"conditions are not supported on "
                            f"'{TABLE_EXTRACTOR_NAME}': it returns no per-key "
                            f"entries, so every condition would find nothing"
                        )
                    }
                )
        self._check_shared_ocr_adapter(data)
        start, end = data.get("page_start", 1), data.get("page_end")
        if end is not None and end < start:
            raise serializers.ValidationError(
                {"page_end": "page_end must be >= page_start"}
            )
        uploads, urls = self._normalized_uploads(data)
        # Uploads first, then URLs, which is also the order the view accepts
        # them in. The page counts for a URL stay None here: its document does
        # not exist until the view has taken a slot and fetched it.
        upload_specs = [self._file_spec(f, start, end) for f in uploads]
        if not urls and all(spec.get("error") for spec in upload_specs):
            raise serializers.ValidationError(
                {"files": {i: spec["error"] for i, spec in enumerate(upload_specs)}}
            )
        self.file_specs = upload_specs + [
            {"upload": None, "url": u, "pages_total": None, "pages_selected": None}
            for u in urls
        ]
        # Substitute `{{custom_data.*}}` in the instruction text, HERE rather
        # than in the engines. Both halves are in this one request, so a
        # missing key is a 400 before anything is staged, slotted or billed --
        # the workflow executor resolves engine-side and has to, because there
        # the data is on a deployment and the prompt on a tool.
        #
        # Entries are replaced wholesale with their resolved copies, so what
        # reaches `dispatch_job` is final text.
        self._check_corrections(data)
        entries = data.get("extractors") or []
        if any(custom_data.entry_references(e) for e in entries):
            try:
                resolved = [
                    custom_data.resolve_entry(e, data.get("custom_data")) for e in entries
                ]
            except custom_data.MissingCustomDataKey as e:
                # Built from the exception's own fields rather than `str(e)`:
                # the message is ours either way, but passing the exception
                # object into the response body is what CodeQL flags as
                # information exposure, and there is nothing here that needs
                # the object.
                raise serializers.ValidationError(
                    {"custom_data": e.message_for_caller()}
                ) from e

            # **Re-measured AFTER substitution, against the same cap.**
            # `validate_extractors` measures the payload as SENT, which is the
            # template; substitution then expands it by up to the whole
            # `custom_data` allowance PER PLACEHOLDER. A 256 KiB `extractors`
            # holding ~10,000 copies of `{{custom_data.x}}` against a
            # 20,000-byte value resolves to hundreds of megabytes -- all of it
            # held in memory, dispatched, and billed as prompt text, from a
            # request where both halves were individually within their limits.
            #
            # The cap is the one the caller was already told about, so this
            # adds no knob; the message says the size is the resolved one,
            # because a payload that measured 200 KiB being refused for being
            # too large is otherwise baffling.
            size = len(json.dumps(resolved, ensure_ascii=False).encode("utf-8"))
            if size > settings.AGENT_KV_MAX_SCHEMA_BYTES:
                raise serializers.ValidationError(
                    {
                        "extractors": f"extractors resolves to {size} bytes after "
                        f"custom_data substitution; max is "
                        f"{settings.AGENT_KV_MAX_SCHEMA_BYTES}. Shorten the "
                        "substituted values or the number of placeholders"
                    }
                )
            data["extractors"] = resolved

        return data

    @staticmethod
    def _check_shared_ocr_adapter(data) -> None:
        """400 when the extractors of one job name different `x2text` adapters.

        A multi-extractor job OCRs its document once and the other extractors
        read that pass from the document cache (`agent_kv.multi`). The cache is
        keyed on the adapter's settings, so a second adapter would OCR -- and
        bill -- the document a second time whatever the ordering did, which is
        the cost the shared pass exists to remove. Two adapters is also two
        OCR results of one document, and a reviewer comparing the two
        extractors' output would be comparing different text.

        The language models may differ freely: they are per-extractor work.
        """
        entries = data.get("extractors") or []
        if len(entries) < 2:
            return
        x2text = {(e.get("adapters") or {}).get("x2text") for e in entries}
        if len(x2text) > 1:
            raise serializers.ValidationError(
                {
                    "extractors": (
                        "every extractor in one job must name the same x2text "
                        "adapter: the document is OCR'd once and the result is "
                        "shared between them. An extractor that names none runs "
                        "on the platform OCR, so name the same x2text in each "
                        "entry"
                    )
                }
            )

    @staticmethod
    def _check_corrections(data) -> None:
        """400 when a key's `correct_from_custom_data` has no value to use.

        Run before substitution: the schema caps bind the text as sent, and
        compiling the substituted text would breach them.
        """
        for entry in data.get("extractors") or []:
            if entry.get("name") != V1_EXTRACTOR_NAME:
                continue
            for spec in compile_schema(entry["keys"], KV_SCHEMA_CAPS).key_specs:
                if not spec.correct_from_custom_data:
                    continue
                if not custom_data.has_correction_source(
                    spec.correct_from_custom_data, data.get("custom_data")
                ):
                    raise serializers.ValidationError(
                        {
                            "custom_data": f"key '{spec.path}': correct_from_custom_data "
                            f"needs a string, number or null at "
                            f"'{spec.correct_from_custom_data}' in custom_data"
                        }
                    )
