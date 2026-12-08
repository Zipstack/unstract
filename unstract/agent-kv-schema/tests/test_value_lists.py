"""Value lists in list rows: `multivalued: "list"` is a JSON list only with nested_rows on."""

import pytest

from unstract.agent_kv_schema import kv_schema
from unstract.agent_kv_schema.compile import SchemaCaps, SchemaError, compile_schema

ROW = {
    "items": {
        "_array": {
            "sku": {"description": "s"},
            "marks": {"description": "m", "multivalued": "list"},
        }
    }
}


def test_a_list_in_a_row_is_a_value_list_with_nested_rows():
    marks = kv_schema.compile_arrays(ROW, nested_rows=True)[0].item_specs[1]
    assert marks.value_list is True and marks.multivalued is False


def test_a_list_in_a_row_keeps_the_comma_meaning_by_default():
    marks = kv_schema.compile_arrays(ROW)[0].item_specs[1]
    assert marks.value_list is False and marks.multivalued is True


def test_multivalued_true_stays_comma_joined_with_nested_rows():
    s = {"items": {"_array": {"m": {"description": "m", "multivalued": True}}}}
    m = kv_schema.compile_arrays(s, nested_rows=True)[0].item_specs[0]
    assert m.multivalued and not m.value_list


def test_a_value_list_on_a_top_level_key_is_refused_with_nested_rows():
    with pytest.raises(
        ValueError, match="value lists outside a list row are not supported yet"
    ):
        kv_schema.compile(
            {"tags": {"description": "t", "multivalued": "list"}}, nested_rows=True
        )


def test_a_top_level_list_keeps_the_comma_meaning_by_default():
    (k,) = kv_schema.compile({"tags": {"description": "t", "multivalued": "list"}})
    assert k.multivalued and not k.value_list


def test_a_value_list_under_a_group_in_a_row():
    s = {"items": {"_array": {"g": {"marks": {"description": "m", "multivalued": "list"}}}}}
    (c,) = kv_schema.compile_arrays(s, nested_rows=True)[0].item_specs
    assert c.path == "g.marks" and c.value_list


def test_compile_schema_opts_in_through_caps():
    opted = compile_schema(ROW, SchemaCaps(nested_rows=True))
    assert opted.array_specs[0].item_specs[1].value_list
    assert not compile_schema(ROW).array_specs[0].item_specs[1].value_list


def test_an_aggregate_over_a_value_list_is_refused():
    spec = {**ROW, "_constraints": ["count('items.marks') > 0"]}
    with pytest.raises(SchemaError, match="value list"):
        compile_schema(spec, SchemaCaps(nested_rows=True))
    compile_schema(spec)  # default: a comma column, allowed as today
