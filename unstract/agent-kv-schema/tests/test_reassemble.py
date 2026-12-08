"""reassemble / nest_dotted: grouped columns in list rows come out nested only on request."""

import pytest

from unstract.agent_kv_schema import ArraySpec, KeySpec
from unstract.agent_kv_schema.kv_schema import nest_dotted, reassemble


def _arr(path: str, cols: list[str]) -> ArraySpec:
    return ArraySpec(
        path=path,
        item_specs=[KeySpec(path=c, effective_description=c) for c in cols],
    )


def test_nest_dotted_groups_dotted_keys():
    assert nest_dotted({"sku": "A", "va.sole": 1, "va.none": 0}) == {
        "sku": "A",
        "va": {"sole": 1, "none": 0},
    }


def test_nest_dotted_keeps_first_seen_order():
    out = nest_dotted({"va.sole": 1, "sku": "A", "va.none": 0})
    assert list(out) == ["va", "sku"] and list(out["va"]) == ["sole", "none"]


def test_nest_dotted_partial_group():
    assert nest_dotted({"va.sole": 1}) == {"va": {"sole": 1}}


def test_nest_dotted_refuses_a_value_that_is_also_a_group():
    with pytest.raises(ValueError):
        nest_dotted({"a": 1, "a.b": 2})
    with pytest.raises(ValueError):
        nest_dotted({"a.b": 2, "a": 1})


@pytest.mark.parametrize("empty", [None, "", 0, {}])
def test_nest_dotted_refuses_a_group_under_an_empty_value(empty):
    with pytest.raises(ValueError):
        nest_dotted({"a": empty, "a.b": 2})


def test_nest_dotted_keeps_dict_values_as_values():
    cell = {"value": "5", "kind": "scalar"}
    assert nest_dotted({"va.sole": cell}) == {"va": {"sole": cell}}


def test_reassemble_default_keeps_rows_flat():
    # Production behaviour, pinned: the default does not nest row columns.
    out = reassemble({}, [], [_arr("h", ["va.sole"])], {"h": [{"va.sole": 1}]})
    assert out == {"h": [{"va.sole": 1}]}


def test_nest_rows_nests_group_columns():
    out = reassemble(
        {}, [], [_arr("h", ["va.sole"])], {"h": [{"va.sole": 1}]}, nest_rows=True
    )
    assert out == {"h": [{"va": {"sole": 1}}]}


def test_nest_rows_leaves_flat_rows_unchanged():
    rows = [{"sku": "A", "qty": "3"}]
    out = reassemble({}, [], [_arr("h", ["sku", "qty"])], {"h": rows}, nest_rows=True)
    assert out == {"h": rows}
