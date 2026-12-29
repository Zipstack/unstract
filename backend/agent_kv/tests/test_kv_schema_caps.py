"""The caps the API compiles a `kv` keys schema with: the engine's, not the defaults.

The engine compiles `kv` schemas with nested rows on and no 200-field / 20-list
ceiling, so a submit that the API refused with the compiler's defaults would be
a schema the engine could have run. `KV_SCHEMA_CAPS` is the one definition; the
submit validation, the `correct_from_custom_data` pass and the validate endpoint
all take it.
"""

import json
import os
from unittest import mock

import django
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

import pytest  # noqa: E402
from django.test import override_settings  # noqa: E402
from rest_framework.test import APIRequestFactory  # noqa: E402

from agent_kv import execution_views as ev  # noqa: E402
from agent_kv.constants import KV_SCHEMA_CAPS  # noqa: E402
from agent_kv.execution_serializers import SubmitSerializer  # noqa: E402
from agent_kv.models import AgentKVKey  # noqa: E402
from agent_kv.tests._factories import kv_key  # noqa: E402
from agent_kv.tests.test_submit_serializer import (  # noqa: E402
    TABLE_ADAPTERS,
    _data,
    _errs,
)


def _scalars(n):
    return {f"k{i}": {"description": "d"} for i in range(n)}


def _lists(n):
    return {f"l{i}": {"_array": {"c": {"description": "d"}}} for i in range(n)}


NESTED = {
    "checks": {
        "_array": {
            "check_number": {"description": "n"},
            "line_items": {"_array": {"account": {"description": "a"}}},
        }
    }
}

CASES = {
    "1500-leaves": (_scalars(1500), None),
    "1501-leaves": (_scalars(1501), "max_leaves=1500"),
    "40-lists": (_lists(40), None),
    "41-lists": (_lists(41), "max_arrays=40"),
    "list-in-a-row": (NESTED, None),
}


def _submit(keys, custom_data=None):
    entry = {"name": "kv", "keys": keys, "adapters": TABLE_ADAPTERS}
    extra = {"custom_data": custom_data} if custom_data is not None else {}
    s = SubmitSerializer(data=_data(extractors=json.dumps([entry]), **extra))
    s.is_valid()
    return s


def test_the_caps_are_the_engines():
    assert KV_SCHEMA_CAPS.nested_rows is True
    assert KV_SCHEMA_CAPS.max_leaves == 1500
    assert KV_SCHEMA_CAPS.max_arrays == 40


@pytest.mark.parametrize("case", list(CASES))
@override_settings(AGENT_KV_KV_EXTRACTOR_ENABLED=True)
def test_submit_applies_the_engines_caps(case):
    keys, refusal = CASES[case]
    s = _submit(keys)
    if refusal is None:
        assert s.errors == {}
    else:
        assert refusal in _errs(s)


@pytest.mark.parametrize("case", list(CASES))
@mock.patch.object(ev, "check_key_rate", return_value=True)
@mock.patch.object(AgentKVKey, "objects")
def test_the_validate_endpoint_gives_the_same_verdict_as_submit(m_keys, m_rate, case):
    keys, refusal = CASES[case]
    m_keys.get.return_value = kv_key()
    req = APIRequestFactory().post(
        "/api/v1/agentic-extract/validate",
        json.dumps({"keys": keys}),
        content_type="application/json",
    )
    req.META["HTTP_AUTHORIZATION"] = "Bearer 123e4567-e89b-12d3-a456-426614174001"

    resp = ev.ValidateView.as_view()(req)

    assert resp.status_code == 200
    if refusal is None:
        assert resp.data["valid"] is True
    else:
        assert resp.data["valid"] is False
        assert refusal in resp.data["error"]


@override_settings(AGENT_KV_KV_EXTRACTOR_ENABLED=True)
def test_correct_from_custom_data_compiles_with_the_same_caps_as_validation():
    """A schema validation accepted must not raise `SchemaError` (a 500) in the
    correction pass: it is over the compiler's default caps (list in a row, 250
    fields) and carries a correction on a top-level field.
    """
    keys = {**_scalars(250), **NESTED}
    keys["k0"] = {"description": "d", "correct_from_custom_data": "batch_id"}

    ok = _submit(keys, {"batch_id": "B1"})
    missing = _submit(keys, {"other": "B1"})

    assert ok.errors == {}
    assert "batch_id" in _errs(missing)
