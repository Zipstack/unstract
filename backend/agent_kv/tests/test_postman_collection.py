import json
import os
import uuid
from unittest import mock

import django
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

import pytest  # noqa: E402
from django.conf import settings  # noqa: E402
from django.core.files.uploadedfile import SimpleUploadedFile  # noqa: E402
from django.test import override_settings  # noqa: E402
from django.urls import Resolver404, resolve  # noqa: E402

from agent_kv.constants import EXTRACTOR_ROUTES  # noqa: E402
from agent_kv.exceptions import InactiveKey  # noqa: E402
from agent_kv.execution_serializers import SubmitSerializer  # noqa: E402
from agent_kv.models import AgentKVKey  # noqa: E402
from agent_kv.postman_collection import (  # noqa: E402
    _SAMPLES,
    build_postman_collection,
)
from agent_kv.views import AgentKVKeyViewSet  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def _key(**kwargs):
    kwargs.setdefault("is_active", True)
    return AgentKVKey(id=uuid.uuid4(), name="invoices", key=uuid.uuid4(), **kwargs)


def _submits(collection):
    return [i for i in collection["item"] if i["request"]["body"]]


def _extractors_field(item):
    fields = item["request"]["body"]["formdata"]
    return next(f["value"] for f in fields if f["key"] == "extractors")


@override_settings(AGENT_KV_KV_EXTRACTOR_ENABLED=True)
def test_every_sample_submit_is_accepted_once_its_adapters_are_filled_in():
    """Through the real submit gate, so a sample cannot drift into a 400."""
    collection = build_postman_collection(_key()).to_dict()
    submits = _submits(collection)
    # One per extractor, plus the one running them all in a single job.
    assert len(submits) == len(EXTRACTOR_ROUTES) + 1

    for item in submits:
        # Every text field the form carries, so a sample value of any of them
        # that the serializer would refuse fails here.
        data = {
            f["key"]: f["value"]
            for f in item["request"]["body"]["formdata"]
            if f["type"] == "text"
        }
        for variable in collection["variable"]:
            data["extractors"] = data["extractors"].replace(
                "{{%s}}" % variable["key"], str(uuid.uuid4())
            )
        with open(os.path.join(FIXTURES, "two_page.pdf"), "rb") as f:
            data["file"] = SimpleUploadedFile("doc.pdf", f.read(), "application/pdf")
        ser = SubmitSerializer(data=data)
        assert ser.is_valid(), (item["name"], json.dumps(ser.errors))
        assert ser.validated_data["extraction_priority"] == "text"


@override_settings(
    AGENT_KV_KV_EXTRACTOR_ENABLED=True, AGENT_KV_PLATFORM_MODELS_ENABLED=True
)
def test_platform_models_add_a_kv_sample_that_names_no_adapters():
    """Where platform models are on, a caller can submit `kv` with no adapter at
    all, and the collection shows how.
    """
    collection = build_postman_collection(_key()).to_dict()
    sample = next(
        i
        for i in _submits(collection)
        if i["name"].startswith("Submit document (key-value,")
    )
    (entry,) = json.loads(_extractors_field(sample))
    assert entry["name"] == "kv"
    assert "adapters" not in entry

    data = {
        f["key"]: f["value"]
        for f in sample["request"]["body"]["formdata"]
        if f["type"] == "text"
    }
    with open(os.path.join(FIXTURES, "two_page.pdf"), "rb") as f:
        data["file"] = SimpleUploadedFile("doc.pdf", f.read(), "application/pdf")
    ser = SubmitSerializer(data=data)
    assert ser.is_valid(), json.dumps(ser.errors)
    # The three-id samples are still there beside it.
    assert any(
        "adapters" in json.loads(_extractors_field(i))[0]
        for i in _submits(collection)
        if i is not sample
    )


@override_settings(
    AGENT_KV_KV_EXTRACTOR_ENABLED=True, AGENT_KV_PLATFORM_MODELS_ENABLED=False
)
def test_no_adapters_sample_is_left_out_where_platform_models_are_off():
    """It would be a 400 there, so the collection does not offer it."""
    for item in _submits(build_postman_collection(_key()).to_dict()):
        assert all("adapters" in e for e in json.loads(_extractors_field(item)))


def test_every_routed_extractor_has_a_sample():
    assert set(_SAMPLES) == set(EXTRACTOR_ROUTES)


@override_settings(AGENT_KV_KV_EXTRACTOR_ENABLED=True)
def test_the_combined_submit_names_every_extractor_once():
    combined = _submits(build_postman_collection(_key()).to_dict())[-1]

    entries = json.loads(_extractors_field(combined))

    assert combined["name"] == "Submit document (kv and table in one job)"
    assert sorted(e["name"] for e in entries) == sorted(EXTRACTOR_ROUTES)


@override_settings(AGENT_KV_KV_EXTRACTOR_ENABLED=False)
def test_an_extractor_this_deployment_refuses_is_left_out():
    names = [i["name"] for i in _submits(build_postman_collection(_key()).to_dict())]
    assert names == ["Submit document (table)"]


# Pinned rather than read from the settings module. `base.py` defaults this to
# `http://localhost:3000`, but `cloud.py` reads it with no default, so under
# cloud settings it is None and both this test and `build_postman_collection`'s
# own `urljoin` raise TypeError. A real cloud deployment always sets it (the
# Stripe URLs are built from it), so the production read is sound and it is this
# test that should not depend on which settings module loaded it.
@override_settings(WEB_APP_ORIGIN_URL="http://localhost:3000")
def test_every_request_targets_a_real_route_with_the_key():
    key = _key()
    collection = build_postman_collection(key).to_dict()
    origin = settings.WEB_APP_ORIGIN_URL.rstrip("/")

    for item in collection["item"]:
        request = item["request"]
        assert request["url"].startswith(f"{origin}/{settings.AGENT_KV_PATH_PREFIX}/")
        path = (
            request["url"].removeprefix(origin).replace("{{job_id}}", str(uuid.uuid4()))
        )
        try:
            view = resolve(path).func.view_class
        except Resolver404:
            pytest.fail(f"{item['name']} targets an unrouted path: {path}")
        assert hasattr(view, request["method"].lower()), item["name"]
        assert request["header"] == [
            {"key": "Authorization", "value": "Bearer {{api_key}}"}
        ]

    variables = {v["key"]: v["value"] for v in collection["variable"]}
    assert variables["api_key"] == str(key.key)


def test_every_variable_a_request_uses_is_defined():
    import re

    collection = build_postman_collection(_key()).to_dict()
    used = set(re.findall(r"\{\{(\w+)\}\}", json.dumps(collection["item"])))
    assert used == {v["key"] for v in collection["variable"]}


def _download(key):
    view = AgentKVKeyViewSet()
    view.get_object = lambda: key
    return view.download_postman_collection(mock.Mock(), pk=str(key.id))


def test_download_is_a_json_attachment_named_after_the_key():
    response = _download(_key())
    assert response["Content-Type"] == "application/json"
    assert response["Content-Disposition"] == 'attachment; filename="invoices.json"'
    assert json.loads(response.content)["info"]["name"] == "SuperExtract API - invoices"


def test_an_inactive_key_is_refused():
    with pytest.raises(InactiveKey):
        _download(_key(is_active=False))
