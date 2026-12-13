"""Tests for ``UnstractUtils.get_env``."""

import pytest

from unstract.core.utilities import UnstractUtils

KEY = "UNSTRACT_TEST_GET_ENV"


class TestGetEnv:
    def test_unset_without_raise_err_returns_none(self, monkeypatch):
        monkeypatch.delenv(KEY, raising=False)
        assert UnstractUtils.get_env(KEY) is None

    def test_unset_with_raise_err_raises(self, monkeypatch):
        monkeypatch.delenv(KEY, raising=False)
        with pytest.raises(RuntimeError, match=KEY):
            UnstractUtils.get_env(KEY, raise_err=True)

    def test_empty_with_raise_err_raises(self, monkeypatch):
        monkeypatch.setenv(KEY, "")
        with pytest.raises(RuntimeError, match=KEY):
            UnstractUtils.get_env(KEY, raise_err=True)

    def test_default_used_when_unset(self, monkeypatch):
        monkeypatch.delenv(KEY, raising=False)
        assert UnstractUtils.get_env(KEY, default="fallback") == "fallback"
