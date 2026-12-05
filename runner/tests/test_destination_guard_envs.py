"""Tool containers get the destination guard settings.

Tools build sdk1 adapters, so they must apply the same guard as backend and
workers. Containers only see the env the runner passes them.
"""

import logging
from unittest.mock import MagicMock, patch

from unstract.runner.runner import (
    DESTINATION_GUARD_ENVS,
    UnstractRunner,
    destination_guard_envs,
    log_destination_guard_settings,
)


def test_the_guard_settings_set_on_the_runner_are_forwarded(monkeypatch):
    monkeypatch.setenv("DESTINATION_GUARD_MODE", "enforce")
    monkeypatch.setenv("DESTINATION_GUARD_ALLOWED_HOSTS", "minio,unstract-minio")
    assert destination_guard_envs() == {
        "DESTINATION_GUARD_MODE": "enforce",
        "DESTINATION_GUARD_ALLOWED_HOSTS": "minio,unstract-minio",
    }


def test_unset_settings_are_not_invented(monkeypatch):
    for name in DESTINATION_GUARD_ENVS:
        monkeypatch.delenv(name, raising=False)
    assert destination_guard_envs() == {}


class _Stop(Exception):
    pass


def _tool_container_envs() -> dict[str, str]:
    """The env run_container hands the container client for a tool."""
    runner = UnstractRunner.__new__(UnstractRunner)
    runner.logger = logging.getLogger("test")
    runner.sidecar_enabled = False
    runner.client = MagicMock()
    captured: dict[str, dict[str, str]] = {}

    def capture(**kwargs):
        captured["envs"] = kwargs["envs"]
        raise _Stop

    runner.client.get_container_run_config.side_effect = capture
    with (
        patch("unstract.runner.runner.FileExecutionStatusTracker"),
        patch.object(UnstractRunner, "_get_container_command", return_value="true"),
        patch.object(UnstractRunner, "_parse_additional_envs", return_value={}),
    ):
        runner.run_container(
            organization_id="org",
            workflow_id="wf",
            execution_id="ex",
            file_execution_id="fe",
            settings={},
            envs={},
            container_name="c",
        )
    return captured["envs"]


def test_run_container_gives_the_tool_the_guard_settings(monkeypatch):
    monkeypatch.setenv("DESTINATION_GUARD_MODE", "enforce")
    monkeypatch.setenv("DESTINATION_GUARD_ALLOWED_HOSTS", "minio")
    envs = _tool_container_envs()
    assert envs["DESTINATION_GUARD_MODE"] == "enforce"
    assert envs["DESTINATION_GUARD_ALLOWED_HOSTS"] == "minio"


def test_the_runner_logs_the_mode_tools_get(monkeypatch, caplog):
    for name in DESTINATION_GUARD_ENVS:
        monkeypatch.delenv(name, raising=False)
    with caplog.at_level(logging.INFO):
        log_destination_guard_settings(logging.getLogger("test"))
    assert "mode=off (unset on the runner)" in caplog.text


def test_the_runner_logs_the_mode_applied_not_the_raw_value(monkeypatch, caplog):
    monkeypatch.setenv("DESTINATION_GUARD_MODE", "enforced")
    with caplog.at_level(logging.INFO):
        log_destination_guard_settings(logging.getLogger("test"))
    assert "mode=report" in caplog.text
    assert "mode=enforced" not in caplog.text
    errors = [
        r for r in caplog.records if r.name == "test" and r.levelno == logging.ERROR
    ]
    assert errors and "'enforced'" in errors[0].getMessage()


def test_the_runner_logs_a_known_mode_without_an_error(monkeypatch, caplog):
    monkeypatch.setenv("DESTINATION_GUARD_MODE", " Enforce ")
    with caplog.at_level(logging.INFO):
        log_destination_guard_settings(logging.getLogger("test"))
    assert "mode=enforce," in caplog.text
    assert not [r for r in caplog.records if r.levelno == logging.ERROR]
