"""Lists of records inside list rows: compiled into `ArraySpec.nested_arrays` with nested_rows on."""

import copy

import pytest
from unstract.agent_kv_schema.compile import SchemaCaps, SchemaError, compile_schema
from unstract.agent_kv_schema.kv_schema import compile_all, compile_arrays, reassemble

CHECKS = {
    "checks": {
        "_array": {
            "check_number": {"description": "n"},
            "line_items": {
                "_array": {
                    "account": {"description": "a"},
                    "amount": {"description": "amt", "format": "number"},
                }
            },
        }
    }
}


def test_a_list_of_records_in_a_row_compiles_into_its_parent():
    (arr,) = compile_arrays(CHECKS, nested_rows=True)
    assert [c.path for c in arr.item_specs] == ["check_number"]
    (inner,) = arr.nested_arrays
    assert inner.path == "line_items"
    assert [c.path for c in inner.item_specs] == ["account", "amount"]
    assert inner.item_specs[1].effective_description.startswith("line_items > amount")


def test_top_level_list_columns_keep_todays_breadcrumb():
    (arr,) = compile_arrays(CHECKS, nested_rows=True)
    assert arr.item_specs[0].effective_description == "check_number: n"


def test_a_list_of_records_under_a_group_has_a_dotted_row_local_path():
    spec = {
        "shipments": {
            "_array": {
                "carrier": {
                    "name": {"description": "n"},
                    "legs": {"_array": {"origin": {"description": "o"}}},
                }
            }
        }
    }
    (arr,) = compile_arrays(spec, nested_rows=True)
    assert [c.path for c in arr.item_specs] == ["carrier.name"]
    assert arr.nested_arrays[0].path == "carrier.legs"
    assert (
        arr.nested_arrays[0]
        .item_specs[0]
        .effective_description.startswith("carrier > legs > origin")
    )


def test_value_lists_and_groups_work_inside_nested_rows():
    spec = {
        "tables": {
            "_array": {
                "rows": {
                    "_array": {
                        "label": {"description": "l"},
                        "values": {"description": "v", "multivalued": "list"},
                        "src": {"page": {"description": "p"}},
                    }
                }
            }
        }
    }
    inner = compile_arrays(spec, nested_rows=True)[0].nested_arrays[0]
    assert [(c.path, c.value_list) for c in inner.item_specs] == [
        ("label", False),
        ("values", True),
        ("src.page", False),
    ]


def test_three_list_levels_compile_and_a_fourth_is_refused():
    three = {
        "a": {"_array": {"b": {"_array": {"c": {"_array": {"x": {"description": "x"}}}}}}}
    }
    assert (
        compile_arrays(three, nested_rows=True)[0].nested_arrays[0].nested_arrays[0].path
        == "c"
    )
    four = {
        "a": {
            "_array": {
                "b": {
                    "_array": {
                        "c": {"_array": {"d": {"_array": {"x": {"description": "x"}}}}}
                    }
                }
            }
        }
    }
    with pytest.raises(ValueError, match="max_depth"):
        compile_arrays(four, nested_rows=True)


@pytest.mark.parametrize("attr", ["_key", "_dedup"])
def test_key_and_dedup_are_refused_on_a_nested_list(attr):
    spec = copy.deepcopy(CHECKS)
    spec["checks"]["_array"]["line_items"][attr] = "account" if attr == "_key" else False
    with pytest.raises(ValueError, match=attr):
        compile_arrays(spec, nested_rows=True)


def test_without_the_opt_in_a_nested_list_is_refused_as_today():
    with pytest.raises(ValueError, match="Nested array at checks.line_items"):
        compile_arrays(CHECKS)


def test_caps_count_the_whole_row_tree():
    caps = SchemaCaps(nested_rows=True, max_columns_per_array=2)
    with pytest.raises(SchemaError, match="max_columns_per_array"):
        compile_schema(CHECKS, caps)  # 3 leaves in the row tree


def test_max_arrays_counts_top_level_lists_only():
    compiled = compile_schema(CHECKS, SchemaCaps(nested_rows=True, max_arrays=1))
    assert len(compiled.array_specs) == 1


def test_nested_columns_pass_through_the_regex_guard():  # Review Focus 3
    spec = copy.deepcopy(CHECKS)
    spec["checks"]["_array"]["line_items"]["_array"]["account"]["format"] = "regex:(a+)+$"
    with pytest.raises(SchemaError, match="regex"):
        compile_schema(spec, SchemaCaps(nested_rows=True))


def test_nested_columns_pass_through_the_description_cap():  # Review Focus 3
    spec = copy.deepcopy(CHECKS)
    spec["checks"]["_array"]["line_items"]["_array"]["account"]["description"] = "x" * 600
    with pytest.raises(SchemaError, match="description"):
        compile_schema(spec, SchemaCaps(nested_rows=True))


@pytest.mark.parametrize(
    "expr", ["count('checks.line_items')", "sum('checks.line_items.amount')"]
)
def test_an_aggregate_over_a_nested_list_is_refused(expr):  # Review Focus 4
    spec = copy.deepcopy(CHECKS)
    spec["_constraints"] = [expr + " >= 0"]
    with pytest.raises(SchemaError, match="nested"):
        compile_schema(spec, SchemaCaps(nested_rows=True))


def test_an_aggregate_over_a_top_level_column_still_compiles():
    spec = copy.deepcopy(CHECKS)
    spec["_constraints"] = ["count('checks') >= 1"]
    compiled = compile_schema(spec, SchemaCaps(nested_rows=True))
    assert compiled.constraints == ["count('checks') >= 1"]


def test_reassemble_nests_sub_rows_with_their_groups():
    spec = copy.deepcopy(CHECKS)
    spec["checks"]["_array"]["line_items"]["_array"]["src"] = {
        "page": {"description": "p"}
    }
    arrays = compile_arrays(spec, nested_rows=True)
    rows = [{"check_number": "1", "line_items": [{"account": "A", "src.page": "2"}]}]
    out = reassemble({}, [], arrays, {"checks": rows}, nest_rows=True)
    assert out["checks"][0]["line_items"][0] == {"account": "A", "src": {"page": "2"}}


def test_reassemble_without_nest_rows_leaves_rows_as_today():
    arrays = compile_arrays(CHECKS, nested_rows=True)
    rows = [{"check_number": "1", "line_items": [{"account": "A", "src.page": "2"}]}]
    out = reassemble({}, [], arrays, {"checks": copy.deepcopy(rows)})
    assert out["checks"] == rows


def test_compile_all_nested_rows_true_direct():
    """`compile_all` (not just `compile_arrays`) keeps a list inside a row."""
    keys, arrays = compile_all(CHECKS, nested_rows=True)
    assert keys == []
    (arr,) = arrays
    assert [c.path for c in arr.item_specs] == ["check_number"]
    assert [a.path for a in arr.nested_arrays] == ["line_items"]


def test_correct_from_custom_data_refuses_a_nested_column():
    spec = copy.deepcopy(CHECKS)
    spec["checks"]["_array"]["line_items"]["_array"]["account"][
        "correct_from_custom_data"
    ] = "batch_id"
    with pytest.raises(ValueError, match="correct_from_custom_data"):
        compile_arrays(spec, nested_rows=True)


def test_alias_caps_apply_to_nested_columns():
    caps = SchemaCaps(nested_rows=True)
    spec = copy.deepcopy(CHECKS)
    spec["checks"]["_array"]["line_items"]["_array"]["account"]["aliases"] = [
        f"Label {n}" for n in range(caps.max_aliases + 1)
    ]
    with pytest.raises(SchemaError, match=f"max_aliases={caps.max_aliases}"):
        compile_schema(spec, caps)
