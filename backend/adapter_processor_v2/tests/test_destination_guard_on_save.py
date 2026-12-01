"""Adapters and connectors are checked for internal destinations on save (UN-4686).

The guard itself is tested in unstract-core; these tests pin that the save
paths call it, map a refusal to a 400 on the metadata field, and change
nothing while the guard is off.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from connector_v2.constants import ConnectorInstanceKey as CIKey
from connector_v2.serializers import ConnectorInstanceSerializer
from rest_framework.serializers import ValidationError
from utils.exceptions import DestinationCheckUnavailable

from adapter_processor_v2.constants import AdapterKeys
from adapter_processor_v2.serializers import AdapterInstanceSerializer
from unstract.connectors.connectorkit import Connectorkit
from unstract.connectors.exceptions import DestinationNotAllowedError
from unstract.core.network.destination import MODE_ENV
from unstract.sdk1.adapters.adapterkit import Adapterkit
from unstract.sdk1.exceptions import AdapterDestinationError

OLLAMA_LLM = next(i for i in Adapterkit().adapters if i.startswith("ollama|"))
MYSQL = next(i for i in Connectorkit().connectors if i.startswith("mysql|"))

PRIVATE_ADAPTER = {
    AdapterKeys.ADAPTER_ID: OLLAMA_LLM,
    AdapterKeys.ADAPTER_METADATA: {
        "model": "llama3",
        "base_url": "http://10.0.0.5:11434",
    },
}
PRIVATE_CONNECTOR = {"host": "10.0.0.5", "port": "3306", "user": "u", "password": "p"}


@pytest.fixture
def org():
    with patch(
        "utils.user_context.UserContext.get_organization_identifier",
        return_value="org-1",
    ):
        yield


def _adapter_internal_value(data: dict) -> dict:
    serializer = AdapterInstanceSerializer()
    with patch(
        "adapter_processor_v2.serializers.validate_image_output_allowed",
        return_value=None,
    ):
        return serializer.to_internal_value(dict(data))


def test_adapter_save_refuses_an_internal_destination(monkeypatch, org):
    monkeypatch.setenv(MODE_ENV, "enforce")
    with pytest.raises(ValidationError) as exc:
        _adapter_internal_value(PRIVATE_ADAPTER)
    detail = exc.value.detail[AdapterKeys.ADAPTER_METADATA]
    assert "base_url" in str(detail) and "10.0.0.5" not in str(detail)


def test_adapter_save_is_unchanged_while_the_guard_is_off(monkeypatch, org):
    monkeypatch.delenv(MODE_ENV, raising=False)
    data = _adapter_internal_value(PRIVATE_ADAPTER)
    assert AdapterKeys.ADAPTER_METADATA_B in data


def test_adapter_save_in_report_mode_stores_and_logs(monkeypatch, org, caplog):
    monkeypatch.setenv(MODE_ENV, "report")
    data = _adapter_internal_value(PRIVATE_ADAPTER)
    assert AdapterKeys.ADAPTER_METADATA_B in data
    assert "would refuse" in caplog.text and "tenant=org-1" in caplog.text


def test_connector_save_refuses_an_internal_destination(monkeypatch, org):
    monkeypatch.setenv(MODE_ENV, "enforce")
    with pytest.raises(ValidationError) as exc:
        ConnectorInstanceSerializer._check_destinations(MYSQL, PRIVATE_CONNECTOR)
    assert CIKey.CONNECTOR_METADATA in exc.value.detail


def test_connector_save_is_unchanged_while_the_guard_is_off(monkeypatch, org):
    monkeypatch.delenv(MODE_ENV, raising=False)
    ConnectorInstanceSerializer._check_destinations(MYSQL, PRIVATE_CONNECTOR)


def test_an_unknown_connector_id_is_left_to_the_paths_that_use_it(monkeypatch, org):
    monkeypatch.setenv(MODE_ENV, "enforce")
    ConnectorInstanceSerializer._check_destinations("nope|0", PRIVATE_CONNECTOR)


def _save_connector(instance, metadata):
    """Run ConnectorInstanceSerializer.save without touching the database."""
    serializer = ConnectorInstanceSerializer(
        instance=instance, context={"request": SimpleNamespace(user=None)}
    )
    with patch("rest_framework.serializers.ModelSerializer.save", return_value=instance):
        return serializer.save(
            **{CIKey.CONNECTOR_ID: MYSQL, CIKey.CONNECTOR_METADATA: metadata}
        )


def test_a_rename_does_not_recheck_unchanged_metadata(monkeypatch, org):
    # A connector saved before enforcement can still be renamed or shared;
    # the run-time check applies to it either way.
    monkeypatch.setenv(MODE_ENV, "enforce")
    stored = SimpleNamespace(
        connector_id=MYSQL, connector_metadata=dict(PRIVATE_CONNECTOR)
    )
    _save_connector(stored, dict(PRIVATE_CONNECTOR))


def test_changed_metadata_on_update_is_checked(monkeypatch, org):
    monkeypatch.setenv(MODE_ENV, "enforce")
    stored = SimpleNamespace(
        connector_id=MYSQL, connector_metadata={**PRIVATE_CONNECTOR, "host": "x.io"}
    )
    with pytest.raises(ValidationError):
        _save_connector(stored, dict(PRIVATE_CONNECTOR))


def test_a_new_connector_is_checked(monkeypatch, org):
    monkeypatch.setenv(MODE_ENV, "enforce")
    with pytest.raises(ValidationError):
        _save_connector(None, dict(PRIVATE_CONNECTOR))


def test_a_connector_type_change_rechecks_the_stored_metadata(monkeypatch, org):
    # The metadata is unchanged, but another class now reads it.
    monkeypatch.setenv(MODE_ENV, "enforce")
    stored = SimpleNamespace(
        connector_id="dropbox|x", connector_metadata=dict(PRIVATE_CONNECTOR)
    )
    with pytest.raises(ValidationError):
        _save_connector(stored, dict(PRIVATE_CONNECTOR))


def _stored_adapter(metadata: dict) -> SimpleNamespace:
    return SimpleNamespace(adapter_id=OLLAMA_LLM, metadata=dict(metadata))


def test_an_adapter_rename_does_not_recheck_unchanged_metadata(monkeypatch, org):
    monkeypatch.setenv(MODE_ENV, "enforce")
    serializer = AdapterInstanceSerializer(
        instance=_stored_adapter(PRIVATE_ADAPTER[AdapterKeys.ADAPTER_METADATA])
    )
    with patch(
        "adapter_processor_v2.serializers.validate_image_output_allowed",
        return_value=None,
    ):
        data = serializer.to_internal_value(dict(PRIVATE_ADAPTER))
    assert AdapterKeys.ADAPTER_METADATA_B in data


def test_an_adapter_type_change_rechecks_the_stored_metadata(monkeypatch, org):
    monkeypatch.setenv(MODE_ENV, "enforce")
    serializer = AdapterInstanceSerializer(
        instance=SimpleNamespace(
            adapter_id="openai|x",
            adapter_type="LLM",
            metadata={"base_url": "http://10.0.0.5:11434", "model": "m"},
        )
    )
    with pytest.raises(ValidationError):
        serializer._check_destinations(OLLAMA_LLM, serializer.instance.metadata)
    with (
        patch.object(AdapterInstanceSerializer, "_reject_type_mismatch"),
        pytest.raises(ValidationError),
    ):
        serializer.validate({AdapterKeys.ADAPTER_ID: OLLAMA_LLM})


def test_a_rename_from_the_edit_form_is_not_rechecked(monkeypatch, org):
    # The form resubmits display-only fields; only destinations are compared.
    monkeypatch.setenv(MODE_ENV, "enforce")
    stored = PRIVATE_ADAPTER[AdapterKeys.ADAPTER_METADATA]
    resubmitted = {**stored, "context_window_size": 8192, "unstract_key": ""}
    serializer = AdapterInstanceSerializer(instance=_stored_adapter(stored))
    with patch(
        "adapter_processor_v2.serializers.validate_image_output_allowed",
        return_value=None,
    ):
        data = serializer.to_internal_value(
            {**PRIVATE_ADAPTER, AdapterKeys.ADAPTER_METADATA: resubmitted}
        )
    assert AdapterKeys.ADAPTER_METADATA_B in data


@pytest.mark.parametrize(
    ("raiser", "target"),
    [
        (
            AdapterDestinationError("could not be verified", retryable=True),
            "adapter_processor_v2.serializers.check_adapter_destinations_by_id",
        ),
        (
            DestinationNotAllowedError("could not be verified", retryable=True),
            "connector_v2.serializers.check_connector_destinations",
        ),
    ],
)
def test_a_dns_failure_on_save_is_a_503_not_a_field_error(
    monkeypatch, org, raiser, target
):
    monkeypatch.setenv(MODE_ENV, "enforce")
    with patch(target, side_effect=raiser), pytest.raises(DestinationCheckUnavailable):
        if target.startswith("adapter"):
            AdapterInstanceSerializer._check_destinations(OLLAMA_LLM, {"base_url": "x"})
        else:
            ConnectorInstanceSerializer._check_destinations(MYSQL, PRIVATE_CONNECTOR)
    assert DestinationCheckUnavailable.status_code == 503
