"""`hitl_rules` validation: what a caller may say, and what they are told.

Pure-function tests, no Django: the validator is deliberately free of DRF so
the vocabulary can be checked without a request. The serializer's job is to
turn `RuleError` into a 400, which is covered in the submit tests.
"""

import pytest

from agent_kv.hitl_rules import METRICS, RuleError, validate_rules


def _conds(**over):
    base = {"key": "*", "metric": "confidence", "op": "lt", "value": 80}
    base.update(over)
    return {"conditions": [base]}


class TestWhatIsAccepted:
    def test_a_condition_on_any_key(self):
        rules = _conds()
        assert validate_rules(rules) is rules

    def test_a_condition_on_one_named_key(self):
        assert validate_rules(_conds(key="invoice_total"))

    def test_percentage_alone(self):
        assert validate_rules({"percentage": 10})

    def test_the_boundaries_of_percentage(self):
        assert validate_rules({"percentage": 0})
        assert validate_rules({"percentage": 100})

    def test_a_raw_query_builder_tree(self):
        """The escape hatch: shape only, because the tree is the engine's."""
        assert validate_rules({"rule_json": {"properties": {}, "children1": []}})

    def test_none_is_left_alone(self):
        assert validate_rules(None) is None

    @pytest.mark.parametrize("metric", sorted(METRICS))
    def test_every_documented_metric_is_usable(self, metric):
        """If a metric is in the table, a caller can write a rule with it.

        Guards the table and the checks drifting apart -- adding a metric
        without an operator set would otherwise pass review and fail at submit.
        """
        operators, _types, _desc = METRICS[metric]
        value = {"confidence": 1, "found": True}.get(metric, "passed")
        for op in operators:
            assert validate_rules(_conds(metric=metric, op=op, value=value))


class TestWhatIsRefused:
    def test_a_rules_object_that_says_nothing(self):
        """Neither "review everything" nor "review nothing" is a safe guess."""
        with pytest.raises(RuleError, match="at least one of"):
            validate_rules({"match": "any"})

    def test_an_unknown_metric_names_itself(self):
        with pytest.raises(RuleError, match="snr"):
            validate_rules(_conds(metric="snr"))

    def test_an_operator_the_metric_does_not_take(self):
        with pytest.raises(RuleError, match="not valid for metric"):
            validate_rules(_conds(metric="qa_status", op="lt", value="passed"))

    def test_an_unknown_top_level_field(self):
        with pytest.raises(RuleError, match="unknown hitl_rules fields"):
            validate_rules({"percentage": 5, "mode": "fast"})

    def test_an_unknown_condition_field(self):
        with pytest.raises(RuleError, match="unknown fields"):
            validate_rules(_conds(**{"threshold": 1}))

    @pytest.mark.parametrize("bad", [101, -1])
    def test_percentage_outside_the_range(self, bad):
        with pytest.raises(RuleError, match="between 0 and 100"):
            validate_rules({"percentage": bad})

    def test_a_boolean_percentage(self):
        """`bool` is an `int` in Python, so `True` would read as 1%."""
        with pytest.raises(RuleError, match="whole number"):
            validate_rules({"percentage": True})

    def test_a_boolean_confidence(self):
        """Same trap one level down: `found: true` must not pass as 1."""
        with pytest.raises(RuleError, match="must be a number"):
            validate_rules(_conds(metric="confidence", op="lt", value=True))

    def test_a_string_confidence(self):
        with pytest.raises(RuleError, match="must be a number"):
            validate_rules(_conds(value="80"))

    def test_an_empty_key(self):
        with pytest.raises(RuleError, match="non-empty string"):
            validate_rules(_conds(key=""))

    def test_a_bad_match_mode(self):
        with pytest.raises(RuleError, match="match must be"):
            validate_rules({"match": "some", "percentage": 5})

    def test_conditions_that_are_not_a_list(self):
        with pytest.raises(RuleError, match="must be a list"):
            validate_rules({"conditions": {"metric": "found"}})

    def test_a_rules_value_that_is_not_an_object(self):
        with pytest.raises(RuleError, match="must be an object"):
            validate_rules([{"metric": "found"}])

    def test_a_condition_missing_its_parts(self):
        with pytest.raises(RuleError, match="is missing"):
            validate_rules({"conditions": [{"key": "*"}]})
