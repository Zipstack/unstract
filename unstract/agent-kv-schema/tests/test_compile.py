"""compile_schema: structural validation + caps on top of the ported compiler."""

from dataclasses import FrozenInstanceError

import logging

import pytest

from unstract.agent_kv_schema import (
    CompiledSchema,
    SchemaCaps,
    SchemaError,
    compile_schema,
)
from unstract.agent_kv_schema import kv_schema
from unstract.agent_kv_schema.kv_schema import compile_all
from unstract.agent_kv_schema.kv_schema import MAX_ALIAS_LEN

VALID = {
    "quotation_number": {"description": "The quote number", "required": True},
    "customer": {"name": {"description": "Bill-to name"}},
    "line_items": {
        "description": "One row per line",
        "_key": "sku",
        "_array": {
            "sku": {"description": "SKU"},
            "total": {"description": "Line total", "format": "currency"},
        },
    },
    "_constraints": ["count('line_items') >= 1"],
}


def test_valid_schema_compiles():
    out = compile_schema(VALID)
    assert isinstance(out, CompiledSchema)
    assert [s.path for s in out.key_specs] == ["quotation_number", "customer.name"]
    assert out.array_specs[0].path == "line_items"
    assert out.constraints == ["count('line_items') >= 1"]


def test_missing_description_is_schema_error():
    with pytest.raises(SchemaError, match="missing a 'description'"):
        compile_schema({"a": {"format": "string"}})


def test_mixed_node_is_schema_error():
    with pytest.raises(SchemaError, match="mixes object children"):
        compile_schema({"a": {"description": "x", "b": {"description": "y"}}})


def test_leaf_cap_enforced():
    spec = {f"k{i}": {"description": "d"} for i in range(5)}
    caps = SchemaCaps(max_leaves=4)
    with pytest.raises(SchemaError, match="max_leaves"):
        compile_schema(spec, caps=caps)


def test_depth_cap_enforced():
    spec = {"a": {"b": {"c": {"d": {"description": "deep"}}}}}
    caps = SchemaCaps(max_depth=3)
    with pytest.raises(SchemaError, match="max_depth"):
        compile_schema(spec, caps=caps)


def test_regex_length_cap():
    spec = {"a": {"description": "d", "format": "regex:" + "x" * 300}}
    with pytest.raises(SchemaError, match="max_regex_len"):
        compile_schema(spec)


def test_bad_constraint_syntax_rejected():
    spec = {
        "a": {"description": "d"},
        "_constraints": ["__import__('os').system('true')"],
    }
    with pytest.raises(SchemaError, match="constraint"):
        compile_schema(spec)


def test_constraint_call_allowlist():
    spec = {"a": {"description": "d"}, "_constraints": ["foo('a.b') > 1"]}
    with pytest.raises(SchemaError, match="constraint"):
        compile_schema(spec)


def test_constraints_cap():
    spec = {"a": {"description": "d"}, "_constraints": ["a > 0"] * 31}
    with pytest.raises(SchemaError, match="max_constraints"):
        compile_schema(spec)


def test_non_dict_top_level_rejected():
    with pytest.raises(SchemaError):
        compile_schema(["not", "a", "dict"])


# ---------------------------------------------------------------------------
# Depth-cap bypass + unbounded-recursion DoS (pre-Greptile critical #2).
# ---------------------------------------------------------------------------


def _nest(levels: int) -> dict:
    """Build a plain interior schema `levels` deep ending in a leaf."""
    node = {"description": "deep"}
    for i in range(levels):
        node = {f"l{i}": node}
    return node


def test_deeply_nested_raises_schema_error_not_recursion_error():
    # Well past max_depth but nowhere near Python's recursion limit: must be a
    # clean SchemaError (400), never accepted.
    deep, caps = _nest(30), SchemaCaps(max_depth=6)
    with pytest.raises(SchemaError, match="max_depth"):
        compile_schema(deep, caps=caps)


def test_decoy_array_key_cannot_bypass_depth_cap():
    # A top-level field literally named "_array" short-circuited the old
    # depth walk (`if "_array" in node: return depth + 1`), so its real
    # nesting was never counted. The compiler treats "_array" as a plain
    # field name here (an array NODE is one CONTAINING an `_array` key), so
    # the nesting under it is real -- and must still be capped.
    decoy = {"_array": _nest(30)}
    caps = SchemaCaps(max_depth=6)
    with pytest.raises(SchemaError, match="max_depth"):
        compile_schema(decoy, caps=caps)


def test_valid_array_within_limits_still_compiles():
    # Genuine array-column spec (node CONTAINING `_array`) with shallow
    # columns must still compile -- the ceiling bounds total structural
    # depth, it does not break real arrays.
    spec = {
        "rows": {
            "description": "line items",
            "_array": {
                "sku": {"description": "SKU"},
                "qty": {"description": "Quantity", "format": "number"},
            },
        }
    }
    out = compile_schema(spec, caps=SchemaCaps(max_depth=6))
    assert isinstance(out, CompiledSchema)
    assert out.array_specs[0].path == "rows"
    assert [s.path for s in out.array_specs[0].item_specs] == ["sku", "qty"]


def test_pathologically_deep_raises_fast_no_recursion_error():
    # ~5000 levels: 256 KiB of JSON nests far past Python's ~1000 recursion
    # limit, so the OLD code raised an uncaught RecursionError (500). Must be
    # a clean, fast SchemaError instead.
    deep, caps = _nest(5000), SchemaCaps(max_depth=6)
    with pytest.raises(SchemaError, match="max_depth"):
        compile_schema(deep, caps=caps)


def test_pathologically_deep_under_decoy_array_raises_fast():
    # Same DoS but hidden under a decoy `_array` key so the compile.py depth
    # pre-check short-circuits -- the guard inside the real recursive walk
    # (`kv_schema._walk`) must still catch it as SchemaError, not
    # RecursionError.
    decoy, caps = {"_array": _nest(5000)}, SchemaCaps(max_depth=6)
    with pytest.raises(SchemaError, match="max_depth"):
        compile_schema(decoy, caps=caps)


# ---------------------------------------------------------------------------
# Author-supplied regex is refused at SUBMIT, not discovered at match time.
#
# Two defects, both found in review:
#  1. The pattern was never compiled here, so an invalid one was accepted and
#     only hit per-value in the engine's QA pass -- where `_check_one` swallows
#     `re.error` and returns True, silently passing validation the author
#     thought they had configured.
#  2. `validate_format` runs the pattern with no time budget, so catastrophic
#     backtracking is a DoS. The length cap is NOT a mitigation: `^(a+)+$` is 7
#     characters and takes ~1.9s against 26 `a`s, ~4x per character added
#     (measured on this code), so a 40-char value runs for hours -- and
#     AGENT_KV_CONCURRENT_LIMIT=5 lets one org pin five shared worker slots
#     from a single submit.
#
# The detector is a conservative heuristic, not a proof: it rejects the shape
# behind the realistic cases (a quantifier inside a quantified group). The
# complete fix is a linear-time engine (RE2), which cannot live here because
# this package deliberately has zero dependencies -- UN-4225.
# ---------------------------------------------------------------------------


def _schema(pattern: str) -> dict:
    return {"amount": {"description": "x", "format": f"regex:{pattern}"}}


@pytest.mark.parametrize(
    "pattern",
    [
        "^(a+)+$",  # the classic
        "^(a*)*$",
        "(?:x+)+",  # non-capturing group is not an escape hatch
        "^(a+){2,}$",  # counted repetition of a quantified group
    ],
)
def test_nested_quantifier_is_refused_at_compile(pattern):
    spec = _schema(pattern)
    with pytest.raises(SchemaError, match="nested quantifier"):
        compile_schema(spec)


def test_invalid_regex_is_refused_at_compile_not_swallowed_at_match_time():
    spec = _schema("[")
    with pytest.raises(SchemaError, match="invalid regex"):
        compile_schema(spec)


@pytest.mark.parametrize(
    "pattern",
    [
        r"^\d{3}-\d{4}$",
        r"^[A-Z]{2}\d+$",
        r"^INV-\d+$",
        r"^\$?[\d,]+\.\d{2}$",
    ],
)
def test_ordinary_patterns_still_compile(pattern):
    """The other half of the heuristic's contract. A detector that rejected
    real-world patterns would just push authors off the regex format entirely.
    """
    compiled = compile_schema(_schema(pattern))
    assert compiled.key_specs[0].regex_pattern == pattern


# The overlapping-alternation family, found in review AFTER the
# nested-quantifier check shipped: `^(a|aa)+$` passes that check and still
# backtracks catastrophically, because at each position the engine can consume
# one `a` or two and must try both on failure.
@pytest.mark.parametrize("pattern", ["^(a|aa)+$", "^(a|ab)+$", "(?:x|xx)+"])
def test_overlapping_alternation_is_refused(pattern):
    spec = _schema(pattern)
    with pytest.raises(SchemaError, match="alternatives overlap"):
        compile_schema(spec)


@pytest.mark.parametrize(
    "pattern",
    [
        "^(foo|bar)+$",  # distinct first chars -> no position admits two parses
        r"^(\d|[A-Z])+$",  # metacharacter branches are not analysed
        "^INV-(A|B)+$",
    ],
)
def test_non_overlapping_alternation_still_compiles(pattern):
    """The detector compares only LITERAL branches, by the prefix relation.
    Refusing every quantified alternation would reject a lot of safe, ordinary
    patterns -- `(?:a|b)+` is linear.
    """
    compile_schema(_schema(pattern))


# --------------------------------------------------------------------------
# 2.18: formats that can never validate anything, or always fail.
#
# Free-text `format` stays an LLM hint -- that is deliberate, see the `format`
# comment on KeySpec. The three shapes below are not hints, they are mistakes
# with no observable symptom, all three verified by execution before the fix.
# --------------------------------------------------------------------------


def _one_key(fmt: str) -> dict:
    return {"amount": {"description": "An amount", "format": fmt}}


@pytest.mark.parametrize(
    ("fmt", "intended"),
    [
        ("Number", "number"),
        ("NUMBER", "number"),
        ("Date", "date"),
        ("Currency", "currency"),
        ("String", "string"),
        ("Enum", "enum"),
        ("Regex", "regex"),
    ],
)
def test_a_case_variant_of_a_known_format_is_refused(fmt, intended):
    """`format: "Number"` silently became a free-text hint.

    `validate_format("not a number at all", spec)` then returned True for
    every value for the life of the job, and `/validate` reported
    `{"valid": true}` -- the author configured validation and got none.
    """
    spec = _one_key(fmt)
    with pytest.raises(SchemaError, match=f"Did you mean '{intended}'"):
        compile_schema(spec)


@pytest.mark.parametrize(
    ("fmt", "intended"),
    [
        ("Enum:paid,unpaid", "enum:paid,unpaid"),
        ("ENUM:paid,unpaid", "enum:paid,unpaid"),
        ("Regex:^[0-9]+$", "regex:^[0-9]+$"),
        ("REGEX:^[0-9]+$", "regex:^[0-9]+$"),
    ],
)
def test_a_case_variant_of_an_ARGUMENT_taking_format_is_refused(fmt, intended):
    """The residual the first round's fix left behind.

    `test_a_case_variant_of_a_known_format_is_refused` above covers the BARE
    names, including bare `"Enum"` and `"Regex"` -- but not the forms that
    actually carry an argument, which is how anyone real writes them.
    `_parse_format` matches the `enum:` / `regex:` prefix case-sensitively, so
    `"Enum:paid,unpaid"` never becomes kind `"enum"`; it reached the typo guard
    as the whole raw string, and `"enum:paid,unpaid"` is not a member of
    `_KNOWN_FORMATS` (which holds the bare `"enum"`).

    Net effect before this: the key compiled as a free-text hint, `/validate`
    reported `{"valid": true}`, and the enum was never enforced -- identical to
    the `"Number"` failure, through the one gap the fix for it did not close.
    """
    schema = _one_key(fmt)

    with pytest.raises(SchemaError, match="Did you mean") as caught:
        compile_schema(schema)

    # And the suggestion has to be the usable spelling, argument included --
    # `"enum"` alone would be rejected by the no-values check one line later,
    # sending the author in a circle.
    assert intended in str(caught.value)


@pytest.mark.parametrize(
    "fmt",
    ["enum:paid,unpaid", "regex:^[0-9]+$", "enum:a,b,c"],
)
def test_correctly_cased_argument_formats_still_compile(fmt):
    """The other half: the fix must not reject the valid spellings.

    These reach the guard with kind already resolved to `"enum"`/`"regex"` by
    `_parse_format`, so the colon-splitting branch must not fire on them.
    """
    compile_schema(_one_key(fmt))


@pytest.mark.parametrize(
    "fmt",
    [
        "customer:id",  # a colon in genuine free text
        "total:in USD",
        "ref:12345",
    ],
)
def test_free_text_containing_a_colon_is_not_mistaken_for_a_format(fmt):
    """Splitting on `:` must not capture unrelated hints.

    The prefix before the colon is not a known format in any of these, so they
    stay free text -- which is what a schema author writing a descriptive hint
    expects.
    """
    compile_schema(_one_key(fmt))


@pytest.mark.parametrize(
    "fmt",
    [
        "number: of items",
        "date: of issue",
        "currency: USD",
        "string: free text",
        "Number: of items",
    ],
)
def test_a_known_NAME_before_a_colon_is_still_free_text_when_it_takes_no_argument(
    fmt,
):
    """The over-rejection the first cut of the `Enum:` fix introduced.

    Comparing the pre-colon segment against every name in `_KNOWN_FORMATS`
    rejected all of these -- ordinary prose a schema author is entitled to
    write, since free text IS a supported way to describe a key. That is a
    worse failure than the one being fixed: the `Enum:` bug silently disabled
    validation for one key, this refused to compile the schema at all and made
    authors reword valid hints.

    Only `enum` and `regex` take an argument (`_ARGUMENT_FORMATS`), so only
    those can legitimately appear as `name:arg`. There is no such thing as
    `number:`, which is exactly why these must stay free text.
    """
    compile_schema(_one_key(fmt))


@pytest.mark.parametrize("fmt", ["number", "date", "currency", "string"])
def test_the_known_formats_still_compile(fmt):
    compile_schema(_one_key(fmt))


@pytest.mark.parametrize(
    "fmt",
    [
        "the invoice total in USD",  # a real hint, which is the point of free text
        "amount",
        "numeric-ish",  # near a known format but not a case variant of one
        "dates",
    ],
)
def test_free_text_format_is_still_accepted_as_an_llm_hint(fmt):
    compile_schema(_one_key(fmt))


@pytest.mark.parametrize("fmt", ["enum:", "enum", "enum: , ,"])
def test_an_enum_with_no_values_is_refused(fmt):
    """`enum_values=[]` means `_check_one` tests membership of the empty set,
    so every non-empty value fails QA forever. This does not disable
    validation, it inverts it.
    """
    spec = _one_key(fmt)
    with pytest.raises(SchemaError, match="enum with no values"):
        compile_schema(spec)


def test_an_enum_with_values_still_compiles():
    compiled = compile_schema(_one_key("enum:paid,unpaid"))
    assert compiled.key_specs[0].enum_values == ["paid", "unpaid"]


@pytest.mark.parametrize("fmt", ["regex:", "regex"])
def test_an_empty_regex_is_refused(fmt):
    spec = _one_key(fmt)
    with pytest.raises(SchemaError, match="empty regex"):
        compile_schema(spec)


def test_the_same_rules_apply_to_array_columns():
    """Array columns are leaves too, and were checked by nothing."""
    spec = {
        "lines": {
            "description": "One row per line",
            "_array": {"total": {"description": "Line total", "format": "Currency"}},
        }
    }
    with pytest.raises(SchemaError, match="Did you mean 'currency'"):
        compile_schema(spec)


# --------------------------------------------------------------------------
# 2.18 (second half): `_key` naming a column that does not exist.
# --------------------------------------------------------------------------


def test_a_key_column_that_does_not_exist_is_refused():
    """A `_key` typo is not an error anywhere downstream.

    Every row misses, the array silently falls back to positional identity,
    and the cost is accuracy on exactly the arrays the author cared enough
    about to key. Nothing is reported.
    """
    spec = {
        "lines": {
            "description": "One row per line",
            "_key": "skew",  # the column is 'sku'
            "_array": {
                "sku": {"description": "SKU"},
                "total": {"description": "Line total"},
            },
        }
    }
    with pytest.raises(SchemaError, match="_key 'skew'"):
        compile_schema(spec)


def test_a_key_column_that_exists_still_compiles():
    compiled = compile_schema(VALID)
    assert [a.key_column for a in compiled.array_specs] == ["sku"]


def test_an_array_with_no_key_column_is_positional_and_accepted():
    spec = {
        "lines": {
            "description": "One row per line",
            "_array": {"sku": {"description": "SKU"}},
        }
    }
    compiled = compile_schema(spec)
    assert compiled.array_specs[0].key_column == ""


# --------------------------------------------------------------------------
# 2.18 (third): the specs are compile OUTPUT and must not be mutable.
# --------------------------------------------------------------------------


def test_compiled_specs_are_frozen():
    compiled = compile_schema(VALID)
    with pytest.raises(FrozenInstanceError):
        compiled.key_specs[0].format = "number"
    with pytest.raises(FrozenInstanceError):
        compiled.array_specs[0].key_column = "total"


class TestASchemaMustNameSomething:
    """A schema with nothing in it must not compile.

    It used to, and both callers believed it -- the validate endpoint called it
    valid and submit accepted it -- so the job was billed before failing. The
    boundary cases are what counts as "nothing": `_constraints` alone is empty,
    one array alone is not.
    """

    def test_an_empty_schema_is_refused(self):
        with pytest.raises(SchemaError, match="no keys to extract"):
            compile_schema({})

    def test_a_schema_of_only_constraints_is_refused(self):
        """`_constraints` is stripped before the walk, so this is also empty --
        and it names nothing to constrain.
        """
        with pytest.raises(SchemaError, match="no keys to extract"):
            compile_schema({"_constraints": []})

    def test_one_key_is_enough(self):
        assert len(compile_schema({"a": {"description": "x"}}).key_specs) == 1

    def test_an_array_alone_is_enough(self):
        """A table-only schema declares no scalar leaf and is still a schema."""
        compiled = compile_schema({"rows": {"_array": {"sku": {"description": "s"}}}})
        assert not compiled.key_specs and len(compiled.array_specs) == 1


# ---------------------------------------------------------------------------
# `aliases` and `_key`: the two attributes this compiler has always accepted
# and validated while nothing downstream read either. The cloud engine's
# prompt generator and its row dedup now do, so the shape of what reaches them
# is part of the contract. Neither had a single test before.
# ---------------------------------------------------------------------------
def _leaf_with(**attrs) -> dict:
    return {"vendor_name": {"description": "Who issued it", **attrs}}


def test_aliases_reach_the_compiled_leaf():
    out = compile_schema(_leaf_with(aliases=["Supplier", "Issued by"]))

    assert out.key_specs[0].aliases == ["Supplier", "Issued by"]


def test_a_leaf_with_no_aliases_compiles_to_an_empty_list():
    # The default has to stay a list, NOT None: the prompt generator iterates
    # it. The old name said `none`, which is the one thing it must not be.
    assert compile_schema(_leaf_with()).key_specs[0].aliases == []


def test_aliases_as_a_bare_string_is_refused_rather_than_split_into_letters():
    # The single most likely author mistake. `list("Supplier")` is eight
    # one-character aliases, under the ten-alias cap, so it used to compile --
    # and every one of those letters reached the prompt.
    with pytest.raises(SchemaError, match="must be a list of strings"):
        compile_schema(_leaf_with(aliases="Supplier"))


def test_aliases_as_a_mapping_is_refused_rather_than_read_for_its_keys():
    """Refused EARLIER, by the leaf/interior rule, and that is worth pinning.

    `list({"Supplier": 1})` is `["Supplier"]` -- a mapping read for its keys,
    which is the other half of the bare-string mistake -- but it never reaches
    the alias check: a node whose `aliases` value is an object mixes object
    children with scalar attributes, so the walk rejects the node itself.

    So the guard in `_parse_aliases` is genuinely unreachable for this one
    shape. Asserted here rather than left implied, because the obvious reading
    of that guard is that it is what refuses this, and a later change to the
    leaf/interior rule is what would make it true.
    """
    with pytest.raises(SchemaError, match="mixes object children"):
        compile_schema(_leaf_with(aliases={"Supplier": 1}))


def test_a_non_iterable_aliases_is_a_schema_error_not_a_crash():
    # `list(5)` raises TypeError, which `compile_schema` does not catch -- so
    # this was a 500 on the submit endpoint rather than a 400.
    with pytest.raises(SchemaError, match="must be a list of strings"):
        compile_schema(_leaf_with(aliases=5))


@pytest.mark.parametrize("entry", [1, None, True, ["Supplier"], {"a": 1}])
def test_a_non_string_alias_entry_is_dropped(entry, caplog):
    """Inverted deliberately: this used to assert a 400.

    `list(node.get("aliases", []))` on the merge base kept a non-string entry
    as-is, so `["Supplier", 1234]` compiled and submitted clean -- it is the
    compatibility case, not one of the already-broken shapes. The whole-value
    type checks above stay strict, because those really did produce garbage
    aliases or a 500.
    """
    with caplog.at_level(logging.WARNING):
        out = compile_schema(_leaf_with(aliases=["Supplier", entry]))

    assert out.key_specs[0].aliases == ["Supplier"]
    assert "non-string alias" in caplog.text


@pytest.mark.parametrize("blank", ["", "   ", "\t\n"])
def test_a_blank_alias_is_dropped_rather_than_refused(blank, caplog):
    """Inverted deliberately: this used to assert a 400.

    `aliases` was read by NOTHING before this release, so `["   "]` compiled
    and extracted fine on the merge base -- a customer's stored schema. The
    field's type and length were never published, so there was nothing to have
    complied with, and refusing it here turns a working pipeline into a hard
    failure on upgrade. Nothing on a page is labelled with whitespace, so
    dropping it loses the author nothing; the warning is how they find out.

    The shape that IS refused is the whole-value type: a bare string or a
    mapping produced garbage aliases and `5` produced a 500, so those were
    already broken and the author has to see it. A non-string ENTRY is not in
    that set -- it submitted clean on the merge base -- so it is dropped with a
    warning like a blank, which `test_a_non_string_alias_entry_is_dropped`
    pins.
    """
    with caplog.at_level(logging.WARNING):
        out = compile_schema(_leaf_with(aliases=["Supplier", blank]))

    assert out.key_specs[0].aliases == ["Supplier"]
    assert "blank alias" in caplog.text


def test_an_over_long_alias_is_truncated_rather_than_refused(caplog):
    """`MAX_ALIAS_LEN` is net-new in this release, so it must not reject a
    schema that compiled without it. Truncated at the cap, because the cap
    exists to bound a prompt insertion and truncation does bound it.
    """
    long_alias = "X" * 150

    with caplog.at_level(logging.WARNING):
        out = compile_schema(_leaf_with(aliases=[long_alias]))

    assert out.key_specs[0].aliases == ["X" * MAX_ALIAS_LEN]
    assert "truncated 1 alias" in caplog.text


def test_alias_warnings_are_one_per_leaf_not_one_per_entry(caplog):
    """The warning count must not track the number of offending ENTRIES.

    `max_aliases` is applied to the SURVIVORS, so dropped blanks are bounded by
    nothing except AGENT_KV_MAX_SCHEMA_BYTES -- tens of thousands of them fit
    inside it on a submit that is then accepted. One line per entry made an
    accepted request an unbounded log write, so the counts are tallied and
    reported once per leaf.
    """
    many = 500

    with caplog.at_level(logging.WARNING):
        out = compile_schema(
            _leaf_with(aliases=["Supplier"] + [""] * many + ["Y" * 150] * many)
        )

    assert out.key_specs[0].aliases == ["Supplier", "Y" * MAX_ALIAS_LEN]
    lines = [r for r in caplog.records if "alias" in r.getMessage()]
    # Two kinds of problem on one leaf, so two lines -- not 1000.
    assert len(lines) == 2, [r.getMessage() for r in lines]
    assert f"dropped {many} blank" in caplog.text
    assert f"truncated {many} alias" in caplog.text


def test_an_alias_at_the_cap_is_untouched():
    """The boundary: the cap is inclusive, so exactly MAX_ALIAS_LEN is fine
    and nothing is logged about it.
    """
    exact = "Y" * MAX_ALIAS_LEN

    out = compile_schema(_leaf_with(aliases=[exact]))

    assert out.key_specs[0].aliases == [exact]


def test_aliases_are_stripped_and_exactly_deduplicated():
    out = compile_schema(
        _leaf_with(aliases=["  Supplier  ", "Supplier", "Issued by", "Supplier"])
    )

    # Order is the author's, first occurrence wins.
    assert out.key_specs[0].aliases == ["Supplier", "Issued by"]


def test_the_alias_cap_counts_distinct_aliases_not_repeats():
    # Eleven entries, one distinct label: under the cap, because the cap bounds
    # what reaches the prompt.
    out = compile_schema(_leaf_with(aliases=["Supplier"] * 11))

    assert out.key_specs[0].aliases == ["Supplier"]


def test_too_many_distinct_aliases_is_refused():
    caps = SchemaCaps()
    too_many = [f"Label {n}" for n in range(caps.max_aliases + 1)]

    with pytest.raises(SchemaError, match=f"max_aliases={caps.max_aliases}"):
        compile_schema(_leaf_with(aliases=too_many))




def test_aliases_on_an_array_column_are_compiled_too():
    # Array columns walk through the same leaf compiler, and the dedup and
    # prompt paths both read the column specs -- so a column alias has to
    # arrive the same way a scalar's does.
    out = compile_schema(
        {
            "line_items": {
                "description": "One row per line",
                "_array": {"sku": {"description": "SKU", "aliases": ["Item code"]}},
            }
        }
    )

    assert out.array_specs[0].item_specs[0].aliases == ["Item code"]


def test_the_key_column_reaches_the_compiled_array():
    assert compile_schema(VALID).array_specs[0].key_column == "sku"


def test_an_array_with_no_key_column_compiles_to_positional():
    out = compile_schema(
        {"rows": {"description": "r", "_array": {"a": {"description": "A"}}}}
    )

    assert out.array_specs[0].key_column == ""


def test_the_key_column_is_stripped():
    out = compile_schema(
        {
            "rows": {
                "description": "r",
                "_key": "  sku  ",
                "_array": {"sku": {"description": "SKU"}},
            }
        }
    )

    assert out.array_specs[0].key_column == "sku"


@pytest.mark.parametrize("bad", [5, ["sku"], {"sku": 1}, None, True])
def test_a_non_string_key_column_is_refused_by_name(bad):
    """Not left to the unknown-column check.

    `str(raw)` accepted anything, and the name it produced -- `"5"`,
    `"{'sku': 1}"` -- was then rejected with a message quoting that rendering
    back at the author instead of naming the real problem.
    """
    with pytest.raises(SchemaError, match="_key must be a column name"):
        compile_schema(
            {
                "rows": {
                    "description": "r",
                    "_key": bad,
                    "_array": {"sku": {"description": "SKU"}},
                }
            }
        )


def test_declaring_a_key_without_dedup_says_what_it_turned_on(caplog):
    """`_key` silently widens what `_dedup` collapses, so it says so.

    Without a key, two rows merge only when every column matches. With one,
    they merge when the key alone matches -- so an author who declared `_key`
    purely to name row identity starts losing rows that differ elsewhere, and
    the evidence is rows that are absent rather than rows that are wrong.
    `_dedup` defaults to true, so nothing in the schema records that choice.
    """
    spec = {
        "invoices": {
            "description": "One row per invoice",
            "_key": "invoice_no",
            "_array": {
                "invoice_no": {"description": "Invoice number"},
                "amount": {"description": "Total", "format": "currency"},
            },
        }
    }
    with caplog.at_level(logging.INFO):
        compile_all(spec)

    said = [r.getMessage() for r in caplog.records if "_dedup" in r.getMessage()]
    assert len(said) == 1
    assert "invoices" in said[0]
    assert "invoice_no" in said[0]


def test_declaring_both_is_silent_because_the_author_chose(caplog):
    """An explicit `_dedup` is a decision, so there is nothing to warn about --
    either value. A warning on the explicit case would train authors to ignore
    it, which is how the implicit case stops being noticed.
    """
    for dedup in (True, False):
        caplog.clear()
        spec = {
            "invoices": {
                "description": "One row per invoice",
                "_key": "invoice_no",
                "_dedup": dedup,
                "_array": {
                    "invoice_no": {"description": "Invoice number"},
                    "amount": {"description": "Total", "format": "currency"},
                },
            }
        }
        with caplog.at_level(logging.INFO):
            compile_all(spec)
        assert not [r for r in caplog.records if "_dedup" in r.getMessage()]


def test_alias_warnings_are_bounded_per_compile(caplog):
    """The per-leaf tally bounds lines per leaf; nothing bounded the leaves.

    `_enforce_shape_caps` is what limits leaf count and it runs AFTER the walk,
    by necessity -- the walk is what produces the specs it counts. So the only
    bound in force during the walk is `AGENT_KV_MAX_SCHEMA_BYTES`, and a
    256 KiB payload of ~1,300 offending leaves emitted ~2,600 WARNING records
    (~100 KB of message text) before being refused for `max_leaves=200`. At 60
    submits/min from one key inside its own quota that is ~156,000 warning
    lines a minute.

    Asserted as an upper bound derived from the budget, not as a magic number.
    """
    keys = {
        f"k{i}": {"description": "d", "aliases": ["", "Y" * 150]}
        for i in range(600)
    }
    with caplog.at_level(logging.WARNING):
        with pytest.raises(SchemaError):
            compile_schema({"keys": keys})

    records = [r for r in caplog.records if r.levelno >= logging.WARNING]
    # Two lines per narrating leaf (blanks + truncated), plus one summary.
    assert len(records) <= kv_schema._NARRATION_BUDGET * 2 + 1, (
        f"{len(records)} warning records for one refused request"
    )
    # The suppressed ones are still accounted for, so the bound does not hide
    # the scale of the problem from whoever reads the log.
    assert any("further node" in r.getMessage() for r in records)
    assert any("600" in r.getMessage() or "57" in r.getMessage() for r in records) or any(
        "suppressed" in r.getMessage() for r in records
    )


def test_correct_from_custom_data_reaches_the_key_spec():
    spec = {"a": {"description": "d", "correct_from_custom_data": " x.batch "}}

    assert compile_schema(spec).key_specs[0].correct_from_custom_data == "x.batch"
    assert (
        compile_schema({"a": {"description": "d"}}).key_specs[0].correct_from_custom_data
        == ""
    )


@pytest.mark.parametrize("path", ["", "a..b", ".a", 5, True, ["a"]])
def test_correct_from_custom_data_must_be_a_path(path):
    with pytest.raises(SchemaError, match="correct_from_custom_data"):
        compile_schema({"a": {"description": "d", "correct_from_custom_data": path}})


def test_correct_from_custom_data_is_refused_where_one_value_cannot_apply():
    leaf = {"description": "d", "correct_from_custom_data": "x"}

    with pytest.raises(SchemaError, match="multivalued"):
        compile_schema({"a": {**leaf, "multivalued": True}})
    with pytest.raises(SchemaError, match="array column"):
        compile_schema({"rows": {"_array": {"a": leaf}}})


# --- A list inside a list row, even under a group, is refused, never dropped ---


def test_list_under_a_group_in_a_row_is_refused():
    spec = {
        "items": {
            "_array": {
                "sku": {"description": "s"},
                "tax": {"lines": {"_array": {"rate": {"description": "r"}}}},
            }
        }
    }
    with pytest.raises(SchemaError, match=r"Nested array at items\.tax\.lines"):
        compile_schema(spec)


def test_list_deep_under_a_group_in_a_row_is_refused():
    from unstract.agent_kv_schema import kv_schema

    spec = {
        "items": {
            "_array": {"a": {"b": {"lines": {"_array": {"x": {"description": "x"}}}}}}
        }
    }
    # The engine's uncapped entry point refuses too.
    with pytest.raises(ValueError, match=r"Nested array at items\.a\.b\.lines"):
        kv_schema.compile_arrays(spec)


def test_a_group_in_a_row_still_compiles_to_dotted_columns():
    spec = {
        "items": {
            "_array": {
                "sku": {"description": "s"},
                "tax": {"rate": {"description": "r"}, "amt": {"description": "a"}},
            }
        }
    }
    (arr,) = compile_schema(spec).array_specs
    assert [c.path for c in arr.item_specs] == ["sku", "tax.rate", "tax.amt"]
