"""What the worker's usage batch accepts (no database)."""

import pytest

from usage_v2.serializers import UsageBatchCreateSerializer


def _record(**overrides) -> dict:
    return {
        "adapter_instance_id": "adapter",
        "model_name": "gpt-4o-mini",
        "usage_type": "llm",
        **overrides,
    }


def _validated(record: dict) -> dict:
    serializer = UsageBatchCreateSerializer(data={"records": [record]})
    assert serializer.is_valid(), serializer.errors
    return serializer.validated_data["records"][0]


@pytest.mark.parametrize("field", ["workflow_id", "execution_id"])
def test_a_run_outside_any_workflow_is_accepted(field):
    """Null, blank and missing all store the same blank id."""
    assert _validated(_record(**{field: None}))[field] == ""
    assert _validated(_record(**{field: ""}))[field] == ""
    assert _validated(_record())[field] == ""


@pytest.mark.parametrize("field", ["workflow_id", "execution_id"])
def test_an_id_is_kept(field):
    assert _validated(_record(**{field: "wf-1"}))[field] == "wf-1"


@pytest.mark.parametrize("field", ["adapter_instance_id", "model_name", "usage_type"])
def test_billing_fields_are_still_required(field):
    serializer = UsageBatchCreateSerializer(data={"records": [_record(**{field: None})]})
    assert not serializer.is_valid()
