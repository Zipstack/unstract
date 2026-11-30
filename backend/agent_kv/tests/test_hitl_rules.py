"""`hitl_rules` validation: what a caller may say, and what they are told.

Pure-function tests, no Django: the validator is deliberately free of DRF so
the vocabulary can be checked without a request. The serializer's job is to
turn `RuleError` into a 400, which is covered in the submit tests.
"""

import pytest

from agent_kv.hitl_rules import (
    CONFIDENCE_METRIC,
    METRICS,
    RuleError,
    validate_rules,
)


def _validate(value, *, allow_confidence=True):
    """`validate_rules` with the confidence gate OPEN unless a test closes it.

    The real signature takes no default, so no production call site can leave
    the question unanswered. These tests answer it once here, and the gate's
    own behaviour is `TestTheConfidenceGate` below.
    """
    return validate_rules(value, allow_confidence=allow_confidence)


def _conds(**over):
    base = {"key": "*", "metric": "confidence", "op": "lt", "value": 80}
    base.update(over)
    return {"conditions": [base]}


class TestWhatIsAccepted:
    def test_a_condition_on_any_key(self):
        rules = _conds()
        assert _validate(rules) is rules

    def test_a_condition_on_one_named_key(self):
        assert _validate(_conds(key="invoice_total"))

    def test_percentage_alone(self):
        assert _validate({"percentage": 10})

    def test_the_boundaries_of_percentage(self):
        assert _validate({"percentage": 0})
        assert _validate({"percentage": 100})

    def test_a_raw_query_builder_tree(self):
        """The escape hatch: shape only, because the tree is the engine's."""
        assert _validate({"rule_json": {"properties": {}, "children1": []}})

    def test_none_is_left_alone(self):
        assert _validate(None) is None

    @pytest.mark.parametrize("metric", sorted(METRICS))
    def test_every_documented_metric_is_usable(self, metric):
        """If a metric is in the table, a caller can write a rule with it.

        Guards the table and the checks drifting apart -- adding a metric
        without an operator set would otherwise pass review and fail at submit.
        """
        operators, _types, _desc = METRICS[metric]
        value = {"confidence": 1, "found": True}.get(metric, "passed")
        for op in operators:
            assert _validate(_conds(metric=metric, op=op, value=value))


class TestWhatIsRefused:
    def test_a_rules_object_that_says_nothing(self):
        """Neither "review everything" nor "review nothing" is a safe guess."""
        with pytest.raises(RuleError, match="at least one of"):
            _validate({"match": "any"})

    def test_an_unknown_metric_names_itself(self):
        with pytest.raises(RuleError, match="snr"):
            _validate(_conds(metric="snr"))

    def test_an_operator_the_metric_does_not_take(self):
        with pytest.raises(RuleError, match="not valid for metric"):
            _validate(_conds(metric="qa_status", op="lt", value="passed"))

    def test_an_unknown_top_level_field(self):
        with pytest.raises(RuleError, match="unknown hitl_rules fields"):
            _validate({"percentage": 5, "mode": "fast"})

    def test_an_unknown_condition_field(self):
        with pytest.raises(RuleError, match="unknown fields"):
            _validate(_conds(**{"threshold": 1}))

    @pytest.mark.parametrize("bad", [101, -1])
    def test_percentage_outside_the_range(self, bad):
        with pytest.raises(RuleError, match="between 0 and 100"):
            _validate({"percentage": bad})

    def test_a_boolean_percentage(self):
        """`bool` is an `int` in Python, so `True` would read as 1%."""
        with pytest.raises(RuleError, match="whole number"):
            _validate({"percentage": True})

    def test_a_boolean_confidence(self):
        """Same trap one level down: `found: true` must not pass as 1."""
        with pytest.raises(RuleError, match="must be a number"):
            _validate(_conds(metric="confidence", op="lt", value=True))

    def test_a_string_confidence(self):
        with pytest.raises(RuleError, match="must be a number"):
            _validate(_conds(value="80"))

    def test_an_empty_key(self):
        with pytest.raises(RuleError, match="non-empty string"):
            _validate(_conds(key=""))

    def test_a_bad_match_mode(self):
        with pytest.raises(RuleError, match="match must be"):
            _validate({"match": "some", "percentage": 5})

    def test_conditions_that_are_not_a_list(self):
        with pytest.raises(RuleError, match="must be a list"):
            _validate({"conditions": {"metric": "found"}})

    def test_a_rules_value_that_is_not_an_object(self):
        with pytest.raises(RuleError, match="must be an object"):
            _validate([{"metric": "found"}])

    def test_a_condition_missing_its_parts(self):
        with pytest.raises(RuleError, match="is missing"):
            _validate({"conditions": [{"key": "*"}]})


class TestTheConfidenceGate:
    """`confidence` is refused until the deployment says its scale is known.

    The engine compares confidence on 0-100 and the extractor documents 0-1.
    A mismatch does not fail -- it inverts the rule -- so the metric is refused
    rather than evaluated on a guess, which is the same choice this validator
    makes for a metric it has never heard of.
    """

    def test_confidence_is_refused_while_the_gate_is_closed(self):
        with pytest.raises(RuleError, match="not available on this deployment"):
            _validate(_conds(metric=CONFIDENCE_METRIC), allow_confidence=False)

    def test_the_refusal_names_what_can_be_used_instead(self):
        with pytest.raises(RuleError, match="qa_status"):
            _validate(_conds(metric=CONFIDENCE_METRIC), allow_confidence=False)

    def test_confidence_is_accepted_while_the_gate_is_open(self):
        assert _validate(_conds(metric=CONFIDENCE_METRIC), allow_confidence=True)

    @pytest.mark.parametrize("metric", sorted(set(METRICS) - {CONFIDENCE_METRIC}))
    def test_the_gate_closes_on_confidence_alone(self, metric):
        """Shutting the gate must not take the discrete metrics with it.

        They are the ones usable today, so a gate that refused them too would
        leave the feature with nothing to do.
        """
        value = {"found": True}.get(metric, "passed")
        assert _validate(
            _conds(metric=metric, op="eq", value=value), allow_confidence=False
        )

    def test_the_gate_reaches_a_condition_that_is_not_the_first(self):
        """The loop checks every condition, not just the one it starts on."""
        rules = {
            "conditions": [
                {"key": "*", "metric": "found", "op": "eq", "value": False},
                {"key": "*", "metric": CONFIDENCE_METRIC, "op": "lt", "value": 80},
            ]
        }
        with pytest.raises(RuleError, match=r"conditions\[1\]"):
            _validate(rules, allow_confidence=False)

    def test_the_question_cannot_be_left_unanswered(self):
        """No default, in either direction: a call site must say which it means."""
        with pytest.raises(TypeError):
            validate_rules(_conds())
