"""GET /platform_model serves Unstract-funded model configs, one role per call."""

import json
import logging
from collections.abc import Iterator

import pytest
from flask import Flask
from flask.testing import FlaskClient

from unstract.platform_service.controller import platform
from unstract.platform_service.env import Env

BEARER = "00000000-0000-0000-0000-000000000001"
CALLER_KEY = "fake-caller-key-for-tests"
SECRET = "sk-fake-secret-value"
CONFIG = {
    "llm": {
        "adapter_id": "anthropic|fake",
        "adapter_metadata": {"model": "m-llm", "api_key": SECRET},
        "adapter_name": "Platform LLM",
    },
    "lite_llm": {
        "adapter_id": "anthropic|fake-lite",
        "adapter_metadata": {"model": "m-lite", "api_key": SECRET},
        "adapter_name": "Platform lite LLM",
    },
}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[FlaskClient]:
    monkeypatch.setattr(Env, "PLATFORM_MODELS", json.dumps(CONFIG), raising=False)
    monkeypatch.setattr(Env, "PLATFORM_MODELS_CALLER_KEY", CALLER_KEY, raising=False)
    monkeypatch.setattr(platform, "validate_bearer_token", lambda token: token == BEARER)
    monkeypatch.setattr(
        platform, "get_organization_from_bearer_token", lambda token: (1, "org-1")
    )
    app = Flask(__name__)  # NOSONAR
    app.register_blueprint(platform_bp := platform.platform_bp)
    assert platform_bp
    with app.test_client() as c:
        yield c


def _get(client: FlaskClient, role: str = "lite_llm", **kw):
    headers = {"Authorization": f"Bearer {BEARER}", "X-Platform-Models-Key": CALLER_KEY}
    headers.update(kw.get("headers", {}))
    for k in kw.get("drop", ()):
        headers.pop(k, None)
    return client.get(f"/platform_model?role={role}", headers=headers)


def test_returns_the_configured_role(client: FlaskClient) -> None:
    resp = _get(client)
    assert resp.status_code == 200
    assert resp.get_json() == CONFIG["lite_llm"]


def test_not_configured_is_404(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Env, "PLATFORM_MODELS", "")
    resp = _get(client)
    assert resp.status_code == 404
    assert resp.get_json()["error"] == "platform models are not configured"


def test_role_missing_from_config_is_404(client: FlaskClient) -> None:
    resp = _get(client, role="x2text")
    assert resp.status_code == 404
    assert resp.get_json()["error"] == "platform models are not configured"


def test_unknown_role_is_400(client: FlaskClient) -> None:
    assert _get(client, role="embedding").status_code == 400


def test_without_a_bearer_is_refused(client: FlaskClient) -> None:
    assert _get(client, drop=("Authorization",)).status_code == 401


def test_the_config_is_never_logged(
    client: FlaskClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        _get(client)
        _get(client, role="x2text")
    assert SECRET not in caplog.text
    assert CALLER_KEY not in caplog.text


def test_without_the_caller_key_is_refused(client: FlaskClient) -> None:
    resp = _get(client, drop=("X-Platform-Models-Key",))
    assert resp.status_code == 403
    assert "X-Platform-Models-Key" in resp.get_data(as_text=True)


def test_a_wrong_caller_key_is_refused(client: FlaskClient) -> None:
    resp = _get(client, headers={"X-Platform-Models-Key": "wrong-key-value"})
    assert resp.status_code == 403
    assert "wrong-key-value" not in resp.get_data(as_text=True)


def test_caller_key_unset_on_the_server_is_404(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Env, "PLATFORM_MODELS_CALLER_KEY", "")
    resp = _get(client)
    assert resp.status_code == 404
    assert resp.get_json()["error"] == "platform models are not configured"
