"""Response-shaping flags for the result payload (§7.3).

The API-deployment endpoint has let a caller shrink its result for as long as
it has shipped: `include_metadata`, `include_metrics` and
`include_extracted_text`. This endpoint had none of them, and the result it
serves is the larger of the two -- a `kv` job on a 200-key schema returns a
per-key audit entry for every key, carrying QA status, attempt counts, failure
reasons, line spans and source pages. A caller who only wants the record was
paying to transfer all of it on every poll.

**Pure dict surgery, no Django model imports.** The flags are a property of
the REPRESENTATION, so they are read per request rather than stored on the
job: a caller can fetch the same result twice at two shapes, and nothing about
the job row changes.

**The defaults are the opposite of `api_v2`'s, and have to be.** All three
default False there, so metadata and metrics are opt-IN. This endpoint already
returns the audit trail and the usage summary to every caller, so opting them
out by default would silently delete fields from every existing integration's
responses. The flags here let a caller shrink a response they already get;
they do not let them ask for something new. Only `include_extracted_text` is
net-new and so defaults False, matching `api_v2`.

What each flag governs, named precisely because "metadata" is not a key in
this endpoint's result shape -- it has no `metadata` dict to strip, unlike
`api_v2`'s file results:

* ``include_metadata`` -> the per-key AUDIT TRAIL, `extractors.<name>.keys`.
  That list is this shape's equivalent of `api_v2`'s inner
  `result["metadata"]`: diagnostics about how the answer was reached, not the
  answer. Dropping it loses no extracted value -- `record` and
  `normalized_record` carry every one of them -- only the QA and challenger
  history. Produced by `kv` alone, so this is a no-op on a `table` job.
* ``include_metrics`` -> `usage_summary`, the token and page figures.
* ``include_extracted_text`` -> `extractors.<name>.extracted_text`, the
  document's full OCR text. STRIPPED unless asked for, because it is the
  single largest field a result can carry and no caller asked for it before
  it existed.

**The engine's own advisory markers are never stripped**, by any flag:
`qa_passed`, `qa_unchecked`, `qa_partial`, `extraction_degraded`,
`extraction_dropped`, `budget_exhausted`, `budget_skipped_stages`,
`challenge_passed`. They are tiny, and they are assertions about whether the
ANSWER is whole -- a caller branching on `extraction_degraded` to decide
whether to trust a record must not lose that by asking for a smaller
response.
"""

from dataclasses import dataclass

from rest_framework import serializers

#: Stripped from each extractor block unless `include_metadata`.
AUDIT_KEY = "keys"
#: Stripped from each extractor block unless `include_extracted_text`.
EXTRACTED_TEXT_KEY = "extracted_text"
#: Stripped from the payload unless `include_metrics`.
METRICS_KEY = "usage_summary"


@dataclass(frozen=True)
class ResultShape:
    """Which optional parts of a result payload the caller wants."""

    include_metadata: bool = True
    include_metrics: bool = True
    include_extracted_text: bool = False


class ResultShapeSerializer(serializers.Serializer):
    """The three flags, as query parameters.

    Query parameters rather than a stored column: a caller may want the audit
    trail once for a job that looks wrong and never again, and re-fetching is
    free. `BooleanField` accepts the forms a query string actually carries
    (`true`/`false`, `1`/`0`, `yes`/`no`), and a value it cannot read is a 400
    rather than a silent `False` -- `?include_metadata=flase` must not quietly
    delete the audit trail.
    """

    include_metadata = serializers.BooleanField(default=True)
    include_metrics = serializers.BooleanField(default=True)
    include_extracted_text = serializers.BooleanField(default=False)


def from_request(request) -> ResultShape:
    """The shape the request asks for, or a 400 naming the bad parameter."""
    serializer = ResultShapeSerializer(data=request.query_params)
    serializer.is_valid(raise_exception=True)
    return ResultShape(**serializer.validated_data)


def apply(payload: dict, shape: ResultShape) -> dict:
    """Strip from ``payload`` whatever ``shape`` did not ask for.

    Mutates and returns the payload it was given. That is safe here and
    nowhere near as sharp as it sounds: `result_payload` builds a fresh dict
    per request, and each extractor block comes from `read_result`, which
    parses the stored JSON anew every call. Nothing cached or shared is being
    edited.

    Total over every terminal shape, including the ones that carry no
    `extractors` at all (an ordinary cancel, an unsalvaged failure), which is
    why every lookup is guarded rather than assumed.
    """
    if not shape.include_metrics:
        payload.pop(METRICS_KEY, None)
    if shape.include_metadata and shape.include_extracted_text:
        return payload
    extractors = payload.get("extractors")
    if not isinstance(extractors, dict):
        return payload
    for block in extractors.values():
        if not isinstance(block, dict):
            continue
        if not shape.include_metadata:
            block.pop(AUDIT_KEY, None)
        if not shape.include_extracted_text:
            block.pop(EXTRACTED_TEXT_KEY, None)
    return payload
