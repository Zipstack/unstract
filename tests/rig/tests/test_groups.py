"""Self-tests for the rig's manifest loader and dep-graph expansion."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.rig.groups import GroupDefinition, load_groups


def _write_manifest(tmp_path: Path, body: str) -> Path:
    p = tmp_path / "groups.yaml"
    p.write_text(body)
    return p


def test_cycle_detection(tmp_path: Path) -> None:
    manifest = _write_manifest(
        tmp_path,
        """
        version: 1
        groups:
          a:
            tier: unit
            paths: [x]
            depends_on: [b]
            optional: true
          b:
            tier: unit
            paths: [y]
            depends_on: [a]
            optional: true
        """,
    )
    with pytest.raises(ValueError, match="cycle"):
        load_groups(manifest)


def test_unknown_dep_target(tmp_path: Path) -> None:
    manifest = _write_manifest(
        tmp_path,
        """
        version: 1
        groups:
          a:
            tier: unit
            paths: [x]
            depends_on: [does-not-exist]
            optional: true
        """,
    )
    with pytest.raises(ValueError, match="unknown group"):
        load_groups(manifest)


def test_expand_topological_order(tmp_path: Path) -> None:
    manifest = _write_manifest(
        tmp_path,
        """
        version: 1
        groups:
          leaf:
            tier: unit
            paths: [x]
            optional: true
          mid:
            tier: unit
            paths: [x]
            depends_on: [leaf]
            optional: true
          root:
            tier: e2e
            paths: [x]
            depends_on: [mid]
            optional: true
        """,
    )
    expanded = load_groups(manifest).expand(["root"])
    assert expanded == ["leaf", "mid", "root"]


def test_transitive_deps_reaches_indirect_dependencies(tmp_path: Path) -> None:
    manifest = _write_manifest(
        tmp_path,
        """
        version: 1
        groups:
          leaf:
            tier: unit
            paths: [x]
            optional: true
          mid:
            tier: unit
            paths: [x]
            depends_on: [leaf]
            optional: true
          root:
            tier: e2e
            paths: [x]
            depends_on: [mid]
            optional: true
        """,
    )
    loaded = load_groups(manifest)
    # Indirect deps count: a red `leaf` must be able to block `root`.
    assert loaded.transitive_deps("root") == {"mid", "leaf"}
    assert loaded.transitive_deps("leaf") == set()


def test_invalid_tier_rejected(tmp_path: Path) -> None:
    manifest = _write_manifest(
        tmp_path,
        """
        version: 1
        groups:
          a:
            tier: bogus
            paths: [x]
            optional: true
        """,
    )
    with pytest.raises(ValueError, match="tier"):
        load_groups(manifest)


def test_invalid_runner_rejected(tmp_path: Path) -> None:
    manifest = _write_manifest(
        tmp_path,
        """
        version: 1
        groups:
          a:
            tier: unit
            runner: cargo-test
            paths: [x]
            optional: true
        """,
    )
    with pytest.raises(ValueError, match="runner"):
        load_groups(manifest)


def test_platform_group_must_depend_on_smoke(tmp_path: Path) -> None:
    manifest = _write_manifest(
        tmp_path,
        """
        version: 1
        groups:
          e2e-smoke:
            tier: e2e
            paths: [x]
            requires_platform: true
            optional: true
          e2e-rogue:
            tier: e2e
            paths: [x]
            requires_platform: true
            optional: true
        """,
    )
    with pytest.raises(ValueError, match="depend on 'e2e-smoke'"):
        load_groups(manifest)


def test_platform_groups_without_gate_definition_fails(tmp_path: Path) -> None:
    """If a manifest declares platform groups but never defines the gate
    (``e2e-smoke`` by default), validation must fail — silently no-oping the
    smoke-gate check would defeat the whole invariant.
    """
    manifest = _write_manifest(
        tmp_path,
        """
        version: 1
        groups:
          e2e-orphan:
            tier: e2e
            paths: [x]
            requires_platform: true
            optional: true
        """,
    )
    with pytest.raises(ValueError, match="platform gate 'e2e-smoke' is not defined"):
        load_groups(manifest)


def test_custom_gate_name_via_defaults(tmp_path: Path) -> None:
    """Forks can rename the gate via defaults.platform_gate_group."""
    manifest = _write_manifest(
        tmp_path,
        """
        version: 1
        defaults:
          platform_gate_group: my-custom-smoke
        groups:
          my-custom-smoke:
            tier: e2e
            paths: [x]
            requires_platform: true
            optional: true
          downstream:
            tier: e2e
            paths: [x]
            requires_platform: true
            depends_on: [my-custom-smoke]
            optional: true
        """,
    )
    # Must not raise.
    assert "downstream" in load_groups(manifest).names()


def test_real_manifest_is_valid() -> None:
    """The committed groups.yaml + critical_paths.yaml must always pass loading."""
    manifest = load_groups()
    assert "e2e-smoke" in manifest.names()
    # Every platform group depends transitively on smoke.
    for name in manifest.names():
        g = manifest.get(name)
        if name != "e2e-smoke" and g.requires_platform:
            assert "e2e-smoke" in manifest.expand([name])


def test_group_env_is_frozen() -> None:
    """A frozen GroupDefinition with a mutable env dict still lets callers
    scribble onto the shared record. __post_init__ coerces to a read-only
    proxy so that's no longer possible.
    """
    group = GroupDefinition(
        name="g", tier="unit", paths=("x",), env={"A": "1"}
    )
    assert group.env["A"] == "1"
    with pytest.raises(TypeError):
        group.env["B"] = "2"  # type: ignore[index]


def _base_manifest(tmp_path: Path) -> Path:
    return _write_manifest(
        tmp_path,
        """
        version: 1
        groups:
          unit-base:
            tier: unit
            paths: [x]
            optional: true
        """,
    )


def _overlay_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str
) -> Path:
    """Point the default manifest at a fixture and register an overlay.

    Overlays only apply when `load_groups` is called with no path, so tests must
    drive that call.
    """
    base = _base_manifest(tmp_path)
    overlay = tmp_path / "groups.cloud.yaml"
    overlay.write_text(body)
    monkeypatch.setattr("tests.rig.groups.DEFAULT_MANIFEST", base)
    monkeypatch.setenv("UNSTRACT_RIG_EXTRA_MANIFESTS", str(overlay))
    return base


def test_extra_manifest_merged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _overlay_env(
        tmp_path,
        monkeypatch,
        """
        version: 1
        groups:
          unit-cloud:
            tier: unit
            paths: [y]
            depends_on: [unit-base]
            optional: true
        """,
    )
    manifest = load_groups()
    assert "unit-cloud" in manifest.names()
    # Cross-manifest depends_on resolves against the merged set.
    assert "unit-base" in manifest.expand(["unit-cloud"])


def test_extra_manifest_name_collision_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _overlay_env(
        tmp_path,
        monkeypatch,
        """
        version: 1
        groups:
          unit-base:
            tier: unit
            paths: [y]
            optional: true
        """,
    )
    with pytest.raises(ValueError, match="already defined"):
        load_groups()


def _overlay_disabling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, disable: str, groups: str = ""
) -> None:
    _overlay_env(
        tmp_path,
        monkeypatch,
        f"""
        version: 1
        disable: {disable}
        groups:
          unit-cloud:
            tier: unit
            paths: [y]
            optional: true
          {groups}
        """,
    )


def test_extra_manifest_disables_inherited_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _overlay_disabling(tmp_path, monkeypatch, "[unit-base]")
    manifest = load_groups()
    assert manifest.names() == ["unit-cloud"]
    with pytest.raises(KeyError, match="'unit-base' is disabled by .*groups.cloud.yaml"):
        manifest.expand(["unit-base"])


@pytest.mark.parametrize(
    ("disable", "groups", "error"),
    [
        ("[unit-nope]", "", "no prior manifest defines it"),
        ("[unit-cloud]", "", "no prior manifest defines it"),
        ("unit-base", "", "must be a list of group names"),
        ('""', "", "must be a list of group names"),
        ("false", "", "must be a list of group names"),
        ("[unit-base, unit-base]", "", "lists a group twice"),
        (
            "[unit-base]",
            "unit-base:\n            tier: unit\n            paths: [z]",
            "both disabled and defined",
        ),
        (
            "[unit-base]",
            "unit-dep:\n            tier: unit\n            paths: [z]"
            "\n            depends_on: [unit-base]",
            "depends_on unknown group 'unit-base'",
        ),
    ],
)
def test_extra_manifest_disable_rejected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    disable: str,
    groups: str,
    error: str,
) -> None:
    _overlay_disabling(tmp_path, monkeypatch, disable, groups)
    with pytest.raises(ValueError, match=error):
        load_groups()


def test_later_overlay_cannot_redefine_a_disabled_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _overlay_disabling(tmp_path, monkeypatch, "[unit-base]")
    later = tmp_path / "groups.later.yaml"
    later.write_text(
        """
        version: 1
        groups:
          unit-base:
            tier: unit
            paths: [z]
            optional: true
        """
    )
    first = os.environ["UNSTRACT_RIG_EXTRA_MANIFESTS"]
    monkeypatch.setenv("UNSTRACT_RIG_EXTRA_MANIFESTS", f"{first}{os.pathsep}{later}")
    with pytest.raises(ValueError, match="'unit-base' was disabled by .*groups.cloud.yaml"):
        load_groups()


def test_explicit_manifest_ignores_overlays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ad-hoc manifest must not absorb a downstream repo's overlay."""
    base = _base_manifest(tmp_path)
    overlay = tmp_path / "groups.cloud.yaml"
    overlay.write_text(
        """
        version: 1
        groups:
          unit-cloud:
            tier: unit
            paths: [y]
            optional: true
        """
    )
    monkeypatch.setenv("UNSTRACT_RIG_EXTRA_MANIFESTS", str(overlay))
    # `base` is deliberately not the default manifest here.
    assert "unit-cloud" not in load_groups(base).names()


def test_explicit_default_path_ignores_overlays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Isolation keys on `path` being omitted, not on which file it names."""
    base = _overlay_env(
        tmp_path,
        monkeypatch,
        """
        version: 1
        groups:
          unit-cloud:
            tier: unit
            paths: [y]
            optional: true
        """,
    )
    assert "unit-cloud" not in load_groups(base).names()


def test_extra_manifest_defaults_applied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An overlay's own `defaults` reach its groups instead of being dropped."""
    _overlay_env(
        tmp_path,
        monkeypatch,
        """
        version: 1
        defaults:
          parallel: false
          timeout_seconds: 42
        groups:
          unit-cloud:
            tier: unit
            paths: [y]
            optional: true
        """,
    )
    group = load_groups().get("unit-cloud")
    assert group.parallel is False
    assert group.timeout_seconds == 42


def test_extra_manifest_malformed_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _overlay_env(tmp_path, monkeypatch, "- not: a-mapping\n")
    with pytest.raises(ValueError, match="expected top-level `groups:` mapping"):
        load_groups()


def test_extra_manifest_missing_path_names_env_var(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = _base_manifest(tmp_path)
    monkeypatch.setattr("tests.rig.groups.DEFAULT_MANIFEST", base)
    monkeypatch.setenv("UNSTRACT_RIG_EXTRA_MANIFESTS", str(tmp_path / "nope.yaml"))
    with pytest.raises(ValueError, match="UNSTRACT_RIG_EXTRA_MANIFESTS"):
        load_groups()


def test_postgres_migrate_spec_parsed(tmp_path: Path) -> None:
    manifest = _write_manifest(
        tmp_path,
        """
        version: 1
        defaults:
          postgres_migrate:
            workdir: backend
            apps: [pg_queue]
            env:
              DB_SCHEMA: public
        groups:
          a:
            tier: integration
            paths: [x]
            optional: true
            requires_services: [postgres]
        """,
    )
    spec = load_groups(manifest).postgres_migrate
    assert spec is not None
    assert spec.apps == ("pg_queue",)
    assert spec.env["DB_SCHEMA"] == "public"
    assert spec.absolute_workdir().name == "backend"


def test_postgres_migrate_absent_by_default(tmp_path: Path) -> None:
    manifest = _write_manifest(
        tmp_path,
        """
        version: 1
        groups:
          a:
            tier: integration
            paths: [x]
            optional: true
        """,
    )
    assert load_groups(manifest).postgres_migrate is None


def test_postgres_migrate_workdir_must_hold_manage_py(tmp_path: Path) -> None:
    """A bad workdir would otherwise surface only after infra is up, as every
    DB-backed test skipping on a missing table."""
    manifest = _write_manifest(
        tmp_path,
        """
        version: 1
        defaults:
          postgres_migrate:
            workdir: workers
        groups:
          a:
            tier: integration
            paths: [x]
            optional: true
            requires_services: [postgres]
        """,
    )
    with pytest.raises(ValueError, match=r"manage\.py"):
        load_groups(manifest)


def test_postgres_migrate_requires_workdir(tmp_path: Path) -> None:
    manifest = _write_manifest(
        tmp_path,
        """
        version: 1
        defaults:
          postgres_migrate:
            apps: [pg_queue]
        groups:
          a:
            tier: integration
            paths: [x]
            optional: true
        """,
    )
    with pytest.raises(ValueError, match="workdir"):
        load_groups(manifest)


def _vitest_manifest(tmp_path: Path, extra: str, *, runner: str = "vitest") -> Path:
    workdir = tmp_path / "frontend"
    workdir.mkdir(exist_ok=True)
    (workdir / "src").mkdir(exist_ok=True)
    return _write_manifest(
        tmp_path,
        f"""
        version: 1
        groups:
          web:
            tier: unit
            runner: {runner}
            workdir: {workdir}
            paths: [src]
            {extra}
        """,
    )


def test_vitest_config_is_loaded(tmp_path: Path) -> None:
    manifest = _vitest_manifest(tmp_path, "vitest_config: vitest.v1.config.mts")
    (tmp_path / "frontend" / "vitest.v1.config.mts").write_text("export default {}")
    assert load_groups(manifest).get("web").vitest_config == "vitest.v1.config.mts"


def test_vitest_config_defaults_to_none(tmp_path: Path) -> None:
    assert load_groups(_vitest_manifest(tmp_path, "")).get("web").vitest_config is None


def test_vitest_config_rejected_on_other_runners(tmp_path: Path) -> None:
    manifest = _vitest_manifest(
        tmp_path, "vitest_config: vitest.config.mjs", runner="playwright"
    )
    with pytest.raises(ValueError, match="applies only to runner `vitest`"):
        load_groups(manifest)


@pytest.mark.parametrize("value", ['""', "[a.mts]", "3"])
def test_vitest_config_must_be_a_path(tmp_path: Path, value: str) -> None:
    manifest = _vitest_manifest(tmp_path, f"vitest_config: {value}")
    with pytest.raises(ValueError, match="must be a non-empty path"):
        load_groups(manifest)


def test_vitest_config_must_exist(tmp_path: Path) -> None:
    manifest = _vitest_manifest(tmp_path, "vitest_config: missing.config.mts")
    with pytest.raises(ValueError, match="`vitest_config` does not exist"):
        load_groups(manifest)


def test_vitest_config_must_stay_inside_workdir(tmp_path: Path) -> None:
    (tmp_path / "outside.config.mts").write_text("export default {}")
    manifest = _vitest_manifest(tmp_path, "vitest_config: ../outside.config.mts")
    with pytest.raises(ValueError, match="must be inside workdir"):
        load_groups(manifest)


def test_frontend_groups_run_separate_vitest_configs() -> None:
    """v0 and v1 share a workdir, so only the config keeps one suite's result
    out of the other's (UN-4329). `frontend` must stay on vitest's default
    config, which excludes src/v1; `frontend-v1-unit` runs the v1 one.
    """
    manifest = load_groups()
    assert manifest.get("frontend").vitest_config is None
    v1 = manifest.get("frontend-v1-unit")
    assert v1.runner == "vitest"
    assert v1.workdir == "frontend"
    assert v1.vitest_config == "vitest.v1.config.mts"
