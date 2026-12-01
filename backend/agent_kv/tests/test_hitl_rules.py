"""`hitl_rules` validation: what a caller may say, and what they are told.

Pure-function tests, no Django: the validator is deliberately free of DRF so
the vocabulary can be checked without a request. The serializer's job is to
turn `RuleError` into a 400, which is covered in the submit tests.
"""

import pytest

from agent_kv.hitl_rules import _KEY_MAX, METRICS, RuleError, validate_rules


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
        operators, _types, _domain, _desc = METRICS[metric]
        # Keyed by metric because the domains differ: a status takes a string,
        # `confidence` a number, and the boolean metrics a bool. A metric added
        # to the table without a value here falls through to `"passed"` and
        # this test reports the metric as unusable -- which is the drift it is
        # for, so the mapping is extended rather than the default loosened.
        value = {"confidence": 50, "found": True, "has_confidence": False}.get(
            metric, "passed"
        )
        for op in operators:
            assert validate_rules(_conds(metric=metric, op=op, value=value))


class TestWhatIsRefused:
    def test_a_rules_object_that_says_nothing(self):
        """Neither "review everything" nor "review nothing" is a safe guess."""
        with pytest.raises(RuleError, match="must carry a non-empty"):
            validate_rules({"match": "any"})

    @pytest.mark.parametrize("empty", [{"rule_json": {}}, {"conditions": []}])
    def test_a_rules_object_whose_only_field_is_EMPTY_says_nothing_either(self, empty):
        """`{}` is not `None`, so an identity test let `rule_json: {}` through.

        The three branches have to agree on falsiness, except `percentage`,
        where `0` is documented as exact and must stay an identity test.
        """
        with pytest.raises(RuleError, match="must carry a non-empty"):
            validate_rules(empty)

    @pytest.mark.parametrize(
        "doc",
        [
            {"match": ["any"], "percentage": 10},
            {"match": {"mode": "any"}, "percentage": 10},
            {"conditions": [{"metric": ["confidence"], "op": "lt", "value": 80}]},
            {"conditions": [{"metric": "confidence", "op": ["lt"], "value": 80}]},
            {"conditions": [{"metric": {}, "op": "lt", "value": 80}]},
        ],
        ids=["match-list", "match-dict", "metric-list", "op-list", "metric-dict"],
    )
    def test_an_UNHASHABLE_vocabulary_value_is_a_RuleError_not_a_TypeError(self, doc):
        """`x not in <set>` hashes `x`, and the caller chooses `x`'s type.

        A list or object where a vocabulary string belongs raised
        `TypeError: unhashable type`, which the serializer does not catch --
        so it was a 500 instead of a 400 naming the field.
        """
        with pytest.raises(RuleError):
            validate_rules(doc)

    @pytest.mark.parametrize(
        "bad", [[], "tree", 3, True], ids=["list", "str", "int", "bool"]
    )
    def test_a_rule_json_that_is_not_an_object_is_refused(self, bad):
        """The one shape check on the passed-through field had no negative case.

        Deleting the refusal entirely survived the whole suite: every test
        sent `rule_json` as a dict, so nothing exercised the branch.
        """
        with pytest.raises(RuleError, match="rule_json must be an object"):
            validate_rules({"rule_json": bad})

    def test_percentage_zero_is_still_a_complete_rule_set(self):
        """The one branch that must NOT test falsiness."""
        assert validate_rules({"percentage": 0})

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


class TestValueDomains:
    """A legal TYPE is not a legal value, and the gap is a rule that never fires.

    This module refuses an unknown metric or operator precisely so a typo is a
    400 rather than an empty queue days later. The value is the third thing a
    caller can get wrong, and checking only `isinstance` left it open.
    """

    @pytest.mark.parametrize("metric", ["qa_status", "challenge_status"])
    @pytest.mark.parametrize("bad", ["fail", "pass", "PASSED", ""])
    def test_a_status_outside_the_vocabulary_is_refused(self, metric, bad):
        """`"fail"` is the typo that actually happens -- the docs once said it."""
        with pytest.raises(RuleError, match="must be one of"):
            validate_rules(_conds(metric=metric, op="eq", value=bad))

    @pytest.mark.parametrize("good", ["unchecked", "passed", "failed"])
    def test_every_documented_status_is_accepted(self, good):
        assert validate_rules(_conds(metric="qa_status", op="eq", value=good))

    @pytest.mark.parametrize("bad", [-1, 101, 150, 1000])
    def test_a_confidence_outside_0_to_100_is_refused(self, bad):
        with pytest.raises(RuleError, match="between 0 and 100"):
            validate_rules(_conds(metric="confidence", op="lt", value=bad))

    @pytest.mark.parametrize("good", [0, 0.5, 80, 100])
    def test_the_boundaries_of_confidence_are_accepted(self, good):
        """0.5 is legal: it is ambiguous between the scales, not out of range."""
        assert validate_rules(_conds(metric="confidence", op="lt", value=good))

    def test_found_takes_either_boolean(self):
        for value in (True, False):
            assert validate_rules(_conds(metric="found", op="eq", value=value))

    def test_every_metric_in_the_table_carries_a_domain_check(self):
        """So a metric added later inherits the question rather than the gap."""
        for metric, (_ops, _types, domain, _desc) in METRICS.items():
            assert callable(domain), metric


class TestTheAcceptedVocabularyIsPinnedToLITERALS:
    """`test_every_documented_metric_is_usable` reads `METRICS` and loops it.

    That asserts a property of whatever the table happens to say, not of what
    the docs promise -- the same self-referential shape as asserting
    `len(x) == _DECISION_MAX`. Narrowing `_NUMERIC_OPS`, `_DISCRETE_OPS` or
    `MATCH_MODES` left the suite green. These pin literals instead.
    """

    @pytest.mark.parametrize(
        "metric,op",
        [
            ("confidence", "lt"),
            ("confidence", "lte"),
            ("confidence", "gt"),
            ("confidence", "gte"),
            ("confidence", "eq"),
            ("confidence", "ne"),
            ("qa_status", "eq"),
            ("qa_status", "ne"),
            ("challenge_status", "eq"),
            ("challenge_status", "ne"),
            ("found", "eq"),
            ("found", "ne"),
            ("has_confidence", "eq"),
            ("has_confidence", "ne"),
        ],
    )
    def test_every_operator_the_docs_list_is_accepted(self, metric, op):
        value = {"confidence": 50, "found": True, "has_confidence": True}.get(
            metric, "passed"
        )
        assert validate_rules(_conds(metric=metric, op=op, value=value))

    @pytest.mark.parametrize("mode", ["any", "all"])
    def test_both_documented_match_modes_are_accepted(self, mode):
        assert validate_rules({"match": mode, "percentage": 10})

    def test_a_condition_with_no_key_defaults_to_the_wildcard(self):
        """`docs` calls the keyless form the common case, and two fixtures use it."""
        assert validate_rules(
            {"conditions": [{"metric": "found", "op": "eq", "value": False}]}
        )


class TestTheConditionKeyIsBounded:
    """The one piece of caller free text that reaches a stored, echoed field.

    Everything else in a condition is closed: the metric and operator against
    sets, the value against its metric's domain. `hitl_queue_name` beside it
    is regex-bounded for the same reason.
    """

    @pytest.mark.parametrize(
        "bad",
        ["invoice\ntotal", "invoice\rtotal", "invoice\ttotal", "invoice\u0000total"],
        ids=["newline", "carriage-return", "tab", "nul"],
    )
    def test_a_key_with_a_control_character_is_refused(self, bad):
        """Each character named separately.

        Narrowing the check to `\\n` alone survived the whole suite, because
        only that one was exercised -- and `\\r` is the one that forges a log
        line, while NUL cannot be stored in the column at all.
        """
        with pytest.raises(RuleError, match="no control characters"):
            validate_rules(_conds(key=bad))

    def test_an_over_long_key_is_refused(self):
        with pytest.raises(RuleError, match="at most"):
            validate_rules(_conds(key="k" * 300))

    def test_a_key_of_exactly_the_maximum_is_fine(self):
        """The boundary itself: `>` loosened to `>=` survived without this."""
        assert validate_rules(_conds(key="k" * _KEY_MAX))

    def test_an_ordinary_key_path_is_fine(self):
        assert validate_rules(_conds(key="customer.address.city"))


class TestAskingWhetherAConfidenceIsThereAtAll:
    """No numeric comparison can ask it, so none of them could route it.

    Every `confidence` comparison skips an entry carrying no score, `lt 100`
    included -- so an unscored key, the one most worth a human look, was the
    one a rule could not select. Reported from integration: `vendor` and
    `batchId` came back unscored, `dateOfManufacture` with 1.0, and
    `confidence lt 100` declined the job.
    """

    @pytest.mark.parametrize("value", [True, False])
    def test_either_boolean_is_accepted(self, value):
        assert validate_rules(_conds(metric="has_confidence", op="eq", value=value))

    @pytest.mark.parametrize("op", ["lt", "lte", "gt", "gte"])
    def test_a_numeric_operator_is_refused(self, op):
        """It is a yes/no, so ordering it means nothing."""
        with pytest.raises(RuleError, match="is not valid for metric"):
            validate_rules(_conds(metric="has_confidence", op=op, value=True))

    @pytest.mark.parametrize("value", ["false", "true", 0, 1, None])
    def test_a_non_boolean_value_is_refused(self, value):
        """`"false"` is the typo that actually happens, and it is truthy."""
        with pytest.raises(RuleError, match="true or false"):
            validate_rules(_conds(metric="has_confidence", op="eq", value=value))

    def test_it_is_in_the_metric_table_under_exactly_this_name(self):
        """The cloud evaluator DERIVES this name; a rename on one side alone
        is a 202 and a rule that never matches.
        """
        assert "has_confidence" in METRICS
