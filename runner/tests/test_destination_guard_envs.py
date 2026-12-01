"""Tool containers get the destination guard settings (UN-4686).

Tools build sdk1 adapters, so they must apply the same guard as backend and
workers. Containers only see the env the runner passes them.
"""

from unstract.runner.runner import DESTINATION_GUARD_ENVS, destination_guard_envs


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
