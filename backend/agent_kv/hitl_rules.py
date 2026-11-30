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

**`confidence` is gated separately** -- see `allow_confidence` below. It is the
one metric whose SCALE is unsettled between the two sides, and a scale mismatch
inverts a rule rather than breaking it.
"""

from __future__ import annotations

#: What a condition can address. `*` means "any key in the result", which the
#: review app's engine cannot express -- its confidence conditions name one
#: field -- and which is the common case here ("any key with low confidence").
WILDCARD_KEY = "*"

#: The one metric that is gated on its own flag, because the review engine
#: compares confidence on 0-100 while the extractor documents 0-1 and nothing
#: normalises between them. A mismatch inverts a rule instead of failing it.
CONFIDENCE_METRIC = "confidence"

#: Numeric comparisons, for `confidence`.
_NUMERIC_OPS = frozenset({"lt", "lte", "gt", "gte", "eq", "ne"})
#: Equality only, for the discrete metrics.
_DISCRETE_OPS = frozenset({"eq", "ne"})

#: metric -> (allowed operators, value check, description of a legal value)
METRICS: dict[str, tuple[frozenset[str], object, str]] = {
    CONFIDENCE_METRIC: (_NUMERIC_OPS, (int, float), "a number"),
    "qa_status": (_DISCRETE_OPS, str, "a string"),
    "challenge_status": (_DISCRETE_OPS, str, "a string"),
    "found": (_DISCRETE_OPS, bool, "true or false"),
}

MATCH_MODES = frozenset({"any", "all"})


class RuleError(ValueError):
    """A rule the caller must fix. Carries a message meant for them."""


def validate_rules(value, *, allow_confidence: bool):
    """Check a `hitl_rules` object, returning it unchanged.

    Raises `RuleError` with a message naming the offending part. Pure, so the
    serializer stays thin and these rules are testable without DRF.

    `allow_confidence` is **keyword-only and has no default**, deliberately. It
    carries the deployment's answer to "has the confidence scale been measured
    yet?", and a default would let a call site answer that question by
    forgetting to -- in whichever direction the default happened to pick.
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
    if match not in MATCH_MODES:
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
            _validate_condition(condition, index, allow_confidence=allow_confidence)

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
    if not conditions and percentage is None and rule_json is None:
        raise RuleError(
            "hitl_rules must carry at least one of conditions, percentage "
            "or rule_json; "
            "omit hitl_rules entirely to push every completed job"
        )
    return value


def _validate_condition(condition, index: int, *, allow_confidence: bool) -> None:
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
    if metric not in METRICS:
        raise RuleError(f"{where}.metric {metric!r} is not one of {sorted(METRICS)}")
    # Refused rather than accepted-and-never-matched, the same choice this
    # module makes for an unknown metric. The deployment reason is not the
    # caller's to fix, so the message points at what they CAN use instead.
    if metric == CONFIDENCE_METRIC and not allow_confidence:
        raise RuleError(
            f"{where}.metric {CONFIDENCE_METRIC!r} is not available on this "
            f"deployment; the discrete metrics are "
            f"{sorted(set(METRICS) - {CONFIDENCE_METRIC})}"
        )
    operators, value_types, value_description = METRICS[metric]

    if condition["op"] not in operators:
        raise RuleError(
            f"{where}.op {condition['op']!r} is not valid for metric {metric!r}; "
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

    key = condition.get("key", WILDCARD_KEY)
    if not isinstance(key, str) or not key:
        raise RuleError(f"{where}.key must be a non-empty string, or {WILDCARD_KEY!r}")
