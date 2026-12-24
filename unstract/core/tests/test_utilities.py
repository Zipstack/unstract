"""Tests for ``UnstractUtils.get_env``."""

import pytest

from unstract.core.utilities import UnstractUtils

ENV_KEY = "UNSTRACT_TEST_GET_ENV"


def test_get_env_unset_without_raise_err_returns_none(monkeypatch):
    monkeypatch.delenv(ENV_KEY, raising=False)
    assert UnstractUtils.get_env(ENV_KEY) is None


def test_get_env_unset_with_raise_err_raises(monkeypatch):
    monkeypatch.delenv(ENV_KEY, raising=False)
    with pytest.raises(RuntimeError, match=ENV_KEY):
        UnstractUtils.get_env(ENV_KEY, raise_err=True)


def test_get_env_empty_with_raise_err_raises(monkeypatch):
    monkeypatch.setenv(ENV_KEY, "")
    with pytest.raises(RuntimeError, match=ENV_KEY):
        UnstractUtils.get_env(ENV_KEY, raise_err=True)


def test_get_env_returns_value_or_default(monkeypatch):
    monkeypatch.delenv(ENV_KEY, raising=False)
    assert UnstractUtils.get_env(ENV_KEY, default="fallback") == "fallback"
    monkeypatch.setenv(ENV_KEY, "value")
    assert UnstractUtils.get_env(ENV_KEY, raise_err=True) == "value"
