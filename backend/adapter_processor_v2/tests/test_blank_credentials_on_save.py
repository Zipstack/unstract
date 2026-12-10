"""A blank Vertex AI key is refused on save (UN-4757), whatever the
destination guard's mode.

The check itself is tested in sdk1; these tests pin that the save path calls
it and maps a refusal to a 400 on the metadata field.
"""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest
from rest_framework.serializers import ValidationError

from adapter_processor_v2.constants import AdapterKeys
from adapter_processor_v2.serializers import AdapterInstanceSerializer
from unstract.core.network.destination import MODE_ENV
from unstract.sdk1.adapters.adapterkit import Adapterkit

VERTEX_LLM = next(
    i
    for i in Adapterkit().adapters
    if i.startswith("vertexai|")
    and Adapterkit().get_adapter_class_by_adapter_id(i).get_adapter_type().name == "LLM"
)
SA_KEY = json.dumps({"type": "service_account", "project_id": "p"})


def _vertex(credentials: str) -> dict:
    return {
        AdapterKeys.ADAPTER_ID: VERTEX_LLM,
        AdapterKeys.ADAPTER_METADATA: {
            "model": "gemini-2.5-flash",
            "project": "p",
            "location": "us-central1",
            "json_credentials": credentials,
        },
    }


def _internal_value(data: dict) -> dict:
    with (
        patch(
            "adapter_processor_v2.serializers.validate_image_output_allowed",
            return_value=None,
        ),
        patch(
            "utils.user_context.UserContext.get_organization_identifier",
            return_value="org-1",
        ),
    ):
        return AdapterInstanceSerializer().to_internal_value(dict(data))


@pytest.mark.parametrize("guard_mode", [None, "report"])
@pytest.mark.parametrize("blank", ["", "  "])
def test_a_blank_key_is_refused(monkeypatch, guard_mode, blank):
    if guard_mode is None:
        monkeypatch.delenv(MODE_ENV, raising=False)
    else:
        monkeypatch.setenv(MODE_ENV, guard_mode)
    with pytest.raises(ValidationError) as exc:
        _internal_value(_vertex(blank))
    assert "Vertex AI credentials are required" in str(
        exc.value.detail[AdapterKeys.ADAPTER_METADATA]
    )


def test_a_service_account_key_is_stored(monkeypatch):
    monkeypatch.delenv(MODE_ENV, raising=False)
    assert AdapterKeys.ADAPTER_METADATA_B in _internal_value(_vertex(SA_KEY))
