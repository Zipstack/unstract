"""A blank Vertex AI key is refused on save (UN-4757), whatever the
destination guard's mode.

The check itself is tested in sdk1; these tests pin that the save path calls
it and maps a refusal to a 400 on the metadata field.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from rest_framework.serializers import ValidationError
from utils.exceptions import InvalidEncryptionKey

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


def _internal_value(data: dict, instance: object | None = None) -> dict:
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
        return AdapterInstanceSerializer(instance=instance).to_internal_value(dict(data))


@pytest.mark.parametrize("guard_mode", [None, "report"])
@pytest.mark.parametrize("blank", ["", "  "])
def test_a_blank_key_is_refused(monkeypatch, guard_mode, blank):
    if guard_mode is None:
        monkeypatch.delenv(MODE_ENV, raising=False)
    else:
        monkeypatch.setenv(MODE_ENV, guard_mode)
    data = _vertex(blank)
    with pytest.raises(ValidationError) as exc:
        _internal_value(data)
    assert "Vertex AI credentials are required" in str(
        exc.value.detail[AdapterKeys.ADAPTER_METADATA]
    )


def test_a_service_account_key_is_stored(monkeypatch):
    monkeypatch.delenv(MODE_ENV, raising=False)
    assert AdapterKeys.ADAPTER_METADATA_B in _internal_value(_vertex(SA_KEY))


def test_an_edit_that_omits_the_adapter_id_is_checked_as_the_stored_adapter(
    monkeypatch,
):
    # A PATCH that blanks the key of an existing Vertex adapter without
    # resubmitting adapter_id is checked against the stored adapter's class.
    monkeypatch.delenv(MODE_ENV, raising=False)
    stored = SimpleNamespace(adapter_id=VERTEX_LLM)
    data = {AdapterKeys.ADAPTER_METADATA: _vertex("")[AdapterKeys.ADAPTER_METADATA]}
    with pytest.raises(ValidationError) as exc:
        _internal_value(data, instance=stored)
    assert "Vertex AI credentials are required" in str(
        exc.value.detail[AdapterKeys.ADAPTER_METADATA]
    )


def test_the_check_maps_settings_that_are_not_an_object_to_a_field_error(
    monkeypatch,
):
    # Only the blank-key step: image-output gating is patched out, and it (and
    # the create view) still read a non-object before this check on OSS.
    monkeypatch.delenv(MODE_ENV, raising=False)
    with pytest.raises(ValidationError) as exc:
        _internal_value(
            {AdapterKeys.ADAPTER_ID: VERTEX_LLM, AdapterKeys.ADAPTER_METADATA: 5}
        )
    assert "must be a JSON object" in str(exc.value.detail[AdapterKeys.ADAPTER_METADATA])


OPENAI_LLM = next(
    i
    for i in Adapterkit().adapters
    if i.startswith("openai|")
    and Adapterkit().get_adapter_class_by_adapter_id(i).get_adapter_type().name == "LLM"
)


def _validate(instance, attrs: dict) -> dict:
    serializer = AdapterInstanceSerializer(instance=instance)
    with patch.object(AdapterInstanceSerializer, "_reject_type_mismatch"):
        return serializer.validate(dict(attrs))


@pytest.mark.parametrize("guard_mode", [None, "report"])
def test_a_type_change_to_vertex_without_settings_is_checked(monkeypatch, guard_mode):
    # The stored OpenAI settings carry no Vertex key; changing the adapter to
    # Vertex without sending settings must not store a keyless Vertex adapter.
    if guard_mode is None:
        monkeypatch.delenv(MODE_ENV, raising=False)
    else:
        monkeypatch.setenv(MODE_ENV, guard_mode)
    stored = SimpleNamespace(
        adapter_id=OPENAI_LLM, metadata={"model": "gpt-4o", "api_key": "k"}
    )
    with (
        patch(
            "utils.user_context.UserContext.get_organization_identifier",
            return_value="org-1",
        ),
        pytest.raises(ValidationError) as exc,
    ):
        _validate(stored, {AdapterKeys.ADAPTER_ID: VERTEX_LLM})
    assert "Vertex AI credentials are required" in str(
        exc.value.detail[AdapterKeys.ADAPTER_METADATA]
    )


def test_a_type_change_to_vertex_with_a_stored_key_is_allowed(monkeypatch):
    monkeypatch.delenv(MODE_ENV, raising=False)
    stored = SimpleNamespace(adapter_id=OPENAI_LLM, metadata={"json_credentials": SA_KEY})
    attrs = {AdapterKeys.ADAPTER_ID: VERTEX_LLM}
    assert _validate(stored, attrs) == attrs


class _Unreadable(SimpleNamespace):
    @property
    def metadata(self):
        raise InvalidEncryptionKey()


def test_a_type_change_with_unreadable_stored_settings_is_not_blocked(monkeypatch):
    # Settings encrypted under an older key fail when used, so they cannot
    # make a keyless call; the type change is not refused for them.
    monkeypatch.delenv(MODE_ENV, raising=False)
    attrs = {AdapterKeys.ADAPTER_ID: VERTEX_LLM}
    assert _validate(_Unreadable(adapter_id=OPENAI_LLM), attrs) == attrs


OPENAI_EMBEDDING = next(
    i
    for i in Adapterkit().adapters
    if i.startswith("openai|")
    and Adapterkit().get_adapter_class_by_adapter_id(i).get_adapter_type().name
    == "EMBEDDING"
)


@pytest.mark.parametrize("guard_mode", [None, "report"])
def test_another_adapter_routed_to_vertex_without_a_key_is_refused(
    monkeypatch, guard_mode
):
    if guard_mode is None:
        monkeypatch.delenv(MODE_ENV, raising=False)
    else:
        monkeypatch.setenv(MODE_ENV, guard_mode)
    data = {
        AdapterKeys.ADAPTER_ID: OPENAI_EMBEDDING,
        AdapterKeys.ADAPTER_METADATA: {
            "model": "vertex_ai/text-embedding-005",
            "api_key": "k",
        },
    }
    with pytest.raises(ValidationError) as exc:
        _internal_value(data)
    assert "served by Vertex AI" in str(exc.value.detail[AdapterKeys.ADAPTER_METADATA])


GEMINI_EMBEDDING = next(
    i
    for i in Adapterkit().adapters
    if i.startswith("gemini|")
    and Adapterkit().get_adapter_class_by_adapter_id(i).get_adapter_type().name
    == "EMBEDDING"
)


@pytest.mark.parametrize("guard_mode", [None, "report"])
def test_a_type_change_to_another_adapter_routed_to_vertex_is_refused(
    monkeypatch, guard_mode
):
    # A Gemini embedding adapter (API key plus a Google model name) changed to
    # OpenAI embedding without new settings: OpenAI's validate() keeps the
    # model unprefixed outside enforce, so LiteLLM would send the call to
    # Vertex AI with no key.
    if guard_mode is None:
        monkeypatch.delenv(MODE_ENV, raising=False)
    else:
        monkeypatch.setenv(MODE_ENV, guard_mode)
    stored = SimpleNamespace(
        adapter_id=GEMINI_EMBEDDING,
        metadata={"model": "gemini-embedding-001", "api_key": "k"},
    )
    with (
        patch(
            "utils.user_context.UserContext.get_organization_identifier",
            return_value="org-1",
        ),
        pytest.raises(ValidationError) as exc,
    ):
        _validate(stored, {AdapterKeys.ADAPTER_ID: OPENAI_EMBEDDING})
    assert "served by Vertex AI" in str(exc.value.detail[AdapterKeys.ADAPTER_METADATA])
