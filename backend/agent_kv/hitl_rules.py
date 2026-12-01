"""The `hitl_rules` submit parameter: its vocabulary, and its validation.

Rules decide WHETHER a completed extraction is pushed to the review queue.
Without them `hitl_queue_name` pushes every completed job, which is what
shipped first and stays the behaviour when no rules are given.

**Why a small object rather than an expression string.** The review app's rule
engine evaluates a query-builder JSON tree, and its `rule_string` is only a
human-readable rendering that nothing executes -- so an expression syntax here
would mean writing and securing a parser, and owning a second grammar that can
drift from what the rules screen can express. This object translates into that
same tree (see the review app's `agentic_extract_rules`), so the semantics are
the engine's, not ours. `rule_json` passes a raw tree through untouched, for
anything the simple form cannot express.

**Validated at submit, not at finalize.** An unrecognised metric or operator is
a 400 on the request that contained it, the same rule the per-extractor
`options` already follow. The alternative is a rule that silently never matches,
discovered only when a reviewer notices an empty queue days later.

`confidence` is compared on a 0-100 scale, which is the rule engine's own
convention; a value the OCR reported as 0-1 is scaled up before comparison.
See the review app's `agentic_extract_rules` for where that happens.
"""

from __future__ import annotations

#: What a condition can address. `*` means "any key in the result", which the
#: review app's engine cannot express -- its confidence conditions name one
#: field -- and which is the common case here ("any key with low confidence").
WILDCARD_KEY = "*"

#: A key path's ceiling. Generous for a real extraction schema and far below
#: the rules document's own byte cap, which on its own would admit a single
#: ~19 KB key name.
_KEY_MAX = 256

#: Named because two checks below single it out: it is the only numeric
#: metric, and the only one whose value a bool must not satisfy.
CONFIDENCE_METRIC = "confidence"

#: Numeric comparisons, for `confidence`.
_NUMERIC_OPS = frozenset({"lt", "lte", "gt", "gte", "eq", "ne"})
#: Equality only, for the discrete metrics.
_DISCRETE_OPS = frozenset({"eq", "ne"})

#: The closed vocabulary both status metrics take. Checking the TYPE alone let
#: `"fail"` through -- a legal string, and a rule that can never match, which
#: is the exact outcome submit-time validation exists to prevent. The docs
#: have carried `"pass"`/`"fail"` in an earlier revision, so this is the typo
#: that actually happens.
_STATUSES = frozenset({"unchecked", "passed", "failed"})


def _in_statuses(value) -> bool:
    return value in _STATUSES


def _is_percent(value) -> bool:
    return 0 <= value <= 100


#: metric -> (allowed operators, value type, domain check, legal-value wording)
#:
#: The domain check is the half the type check cannot do. Every metric with a
#: domain carries one, so a metric added later inherits the question rather
#: than the gap.
METRICS: dict[str, tuple[frozenset[str], object, object, str]] = {
    CONFIDENCE_METRIC: (
        _NUMERIC_OPS,
        (int, float),
        _is_percent,
        "a number between 0 and 100",
    ),
    "qa_status": (_DISCRETE_OPS, str, _in_statuses, f"one of {sorted(_STATUSES)}"),
    "challenge_status": (
        _DISCRETE_OPS,
        str,
        _in_statuses,
        f"one of {sorted(_STATUSES)}",
    ),
    "found": (_DISCRETE_OPS, bool, lambda _v: True, "true or false"),
    # Whether the entry carries a confidence AT ALL, which no numeric
    # comparison can ask. A key the OCR scored nothing for is skipped by every
    # `confidence` comparison -- `lt 100` included -- so the one key most
    # worth a human look was the one rule authors could not route. Reported
    # from integration: `vendor` and `batchId` came back with no confidence,
    # `dateOfManufacture` with 1.0, and `confidence lt 100` declined the job.
    #
    # Separate metric rather than letting a missing score satisfy `lt`:
    # silently treating absent as low would change what every existing
    # `confidence` rule means. Pair it with `found` under `match: "all"` to
    # ask only about keys that were actually extracted.
    "has_confidence": (_DISCRETE_OPS, bool, lambda _v: True, "true or false"),
}

MATCH_MODES = frozenset({"any", "all"})


class RuleError(ValueError):
    """A rule the caller must fix. Carries a message meant for them."""


def validate_rules(value):
    """Check a `hitl_rules` object, returning it unchanged.

    Raises `RuleError` with a message naming the offending part. Pure, so the
    serializer stays thin and these rules are testable without DRF.
    """
    if value is None:
        return value
    if not isinstance(value, dict):
        raise RuleError("hitl_rules must be an object")

    allowed = {"match", "conditions", "percentage", "rule_json"}
    unknown = set(value) - allowed
    if unknown:
        raise RuleError(f"unknown hitl_rules fields: {sorted(unknown)}")

    match = value.get("match", "any")
    # `isinstance` BEFORE the membership test, here and for `metric` and `op`
    # below. `x not in <set-or-dict>` hashes `x`, so a list or an object from
    # the caller's JSON raises `TypeError: unhashable type` -- and the
    # serializer catches only `RuleError`, so that was a 500 rather than a
    # 400 naming the field.
    if not isinstance(match, str) or match not in MATCH_MODES:
        raise RuleError(f"hitl_rules.match must be one of {sorted(MATCH_MODES)}")

    percentage = value.get("percentage")
    if percentage is not None:
        # `bool` is an `int` in Python, and `True` would otherwise read as 1%.
        if isinstance(percentage, bool) or not isinstance(percentage, int):
            raise RuleError("hitl_rules.percentage must be a whole number")
        if not 0 <= percentage <= 100:
            raise RuleError("hitl_rules.percentage must be between 0 and 100")

    conditions = value.get("conditions")
    if conditions is not None:
        if not isinstance(conditions, list):
            raise RuleError("hitl_rules.conditions must be a list")
        for index, condition in enumerate(conditions):
            _validate_condition(condition, index)

    # Passed straight to the review app's own evaluator, so its shape is that
    # engine's to define, not this one's. Checked only for being an object --
    # validating the tree here would mean duplicating a grammar we do not own
    # and would reject anything the rules screen learns to emit next.
    rule_json = value.get("rule_json")
    if rule_json is not None and not isinstance(rule_json, dict):
        raise RuleError("hitl_rules.rule_json must be an object")

    # A rule object that says nothing is refused rather than guessed at: it
    # could equally mean "review everything" or "review nothing", and the
    # caller gets to say which by omitting the field or naming a condition.
    if not conditions and percentage is None and not rule_json:
        raise RuleError(
            "hitl_rules must carry a non-empty conditions, percentage or "
            "rule_json; "
            "omit hitl_rules entirely to push every completed job"
        )
    return value


def _validate_condition(condition, index: int) -> None:
    where = f"hitl_rules.conditions[{index}]"
    if not isinstance(condition, dict):
        raise RuleError(f"{where} must be an object")

    allowed = {"key", "metric", "op", "value"}
    unknown = set(condition) - allowed
    if unknown:
        raise RuleError(f"{where} has unknown fields: {sorted(unknown)}")

    missing = [f for f in ("metric", "op", "value") if f not in condition]
    if missing:
        raise RuleError(f"{where} is missing {missing}")

    metric = condition["metric"]
    if not isinstance(metric, str) or metric not in METRICS:
        raise RuleError(f"{where}.metric {metric!r} is not one of {sorted(METRICS)}")
    operators, value_types, in_domain, value_description = METRICS[metric]

    op = condition["op"]
    if not isinstance(op, str) or op not in operators:
        raise RuleError(
            f"{where}.op {op!r} is not valid for metric {metric!r}; "
            f"use one of {sorted(operators)}"
        )

    value = condition["value"]
    # `found` takes a bool, and bool is a subclass of int -- so the numeric
    # metrics have to refuse it explicitly or `found: true` would pass as a
    # confidence of 1.
    if metric == CONFIDENCE_METRIC and isinstance(value, bool):
        raise RuleError(f"{where}.value must be {value_description}")
    if not isinstance(value, value_types):
        raise RuleError(f"{where}.value must be {value_description}")
    # The type was right and the value still need not be. A rule outside the
    # metric's domain is accepted by every type check and matches nothing.
    if not in_domain(value):
        raise RuleError(f"{where}.value must be {value_description}")

    key = condition.get("key", WILDCARD_KEY)
    if not isinstance(key, str) or not key:
        raise RuleError(f"{where}.key must be a non-empty string, or {WILDCARD_KEY!r}")
    # Bounded for the same reason `hitl_queue_name` is: this is the one piece
    # of caller free text that reaches the stored decision and the log line
    # built from it, and an unbounded one carries newlines into both.
    # Every control character, not just the three whitespace ones: NUL is the
    # one that matters, because the column this is stored in cannot represent
    # it, and the rest have no business in a schema key name either.
    if len(key) > _KEY_MAX or any(c < " " for c in key):
        raise RuleError(
            f"{where}.key must be at most {_KEY_MAX} characters and carry no "
            f"control characters"
        )
