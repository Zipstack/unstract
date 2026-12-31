"""Synthetic-repo tests for relstate and relmgr. Run: python test_relstate.py"""

import contextlib
import datetime as dt
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
import urllib.error
import urllib.parse

os.environ["GITHUB_REPOSITORY"] = (
    "Zipstack/unstract-cloud"  # pin relstate to the cloud config
)
os.environ["GITHUB_SERVER_URL"] = (
    "https://github.com"  # CI sets it, and summaries link only with it
)
import relmgr as rm
import relstate as rs

# A test reaching main() must not write these; CI fails the run if one does.
for _var in ("GITHUB_STEP_SUMMARY", "GITHUB_OUTPUT"):
    os.environ.pop(_var, None)

os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
NOW = dt.datetime(2026, 9, 29, tzinfo=dt.UTC)
CUT = {"branch": "release/1.5", "line": "1.5"}


def ago(days):
    return (NOW - dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


class Scenario(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo, self.reg, self.n = self._tmp.name, {}, 0
        rm.git(self.repo, "init", "-q", "-b", "main")
        self.commit("base")

    def g(self, *args):
        return rm.git(
            self.repo, "-c", "user.name=Dev", "-c", "user.email=dev@example.com", *args
        )

    def commit(self, msg, branch="main"):
        if branch != "main":
            self.g("checkout", "-q", branch)
        self.g("commit", "-q", "--allow-empty", "-m", msg)
        if branch != "main":
            self.g("checkout", "-q", "main")
        return self.g("rev-parse", branch)

    def cut(self, line):
        self.g("branch", f"release/{line}", "main")
        return self.commit(f"work on {line}", f"release/{line}")

    def push(self, artifact, tag, days=1, git_ref=None):
        if (
            git_ref
        ):  # a chart pushed as X.Y.Z has the git tag vX.Y.Z (Publish requires it)
            self.g("tag", tag if tag.startswith("v") else f"v{tag}", git_ref)
        self.n += 1
        self.reg.setdefault(artifact, {})[tag] = {
            "digest": f"sha256:{self.n:064x}",
            "pushed_at": ago(days),
        }

    def state(self):
        return rs.derive(self.repo, NOW, lambda a: self.reg.get(a, {}))

    def branch(self, st, name):
        return next(b for b in st["branches"] if b["branch"] == name)

    def ga(self, artifact, tag):
        return {"tag": tag, **self.reg[artifact][tag]}

    # Each scenario builds on the previous one. The RCs and cloud GA share one push time, before any chart: on-prem is
    # enabled before cloud GA, so no target is late.
    def cut_with_rc(self):
        self.cut("1.5")
        self.push("cloud/backend", "v1.5.0-rc.1", days=400, git_ref="release/1.5")

    def cloud_ga(self):
        self.cut_with_rc()
        self.push("cloud/backend", "v1.5.0", days=400, git_ref="release/1.5")

    def onprem_rc(self):
        self.cloud_ga()
        self.push("on-prem/backend", "v1.5.0-rc.3", days=400, git_ref="release/1.5")

    def onprem_ga(self, chart_days=10):
        self.onprem_rc()
        self.push(
            "chart/unstract-platform", "v1.5.1", days=chart_days, git_ref="release/1.5"
        )

    def newer_cloud_ga(self, chart_days=10):
        self.onprem_ga(chart_days)
        self.cut("1.6")
        self.push("cloud/backend", "v1.6.0-rc.1", git_ref="release/1.6")
        self.push("cloud/backend", "v1.6.0", git_ref="release/1.6")

    def cloud_after_2(self, state):
        ga = self.ga("cloud/backend", "v1.5.0")
        return {
            "state": state,
            "rcs": ["v1.5.0-rc.1"],
            "ga": ga,
            "promoted": ga,
            "late": False,
        }

    def onprem(self, state, chart=True):
        return {
            "state": state,
            "rcs": ["v1.5.0-rc.3"],
            "ga": self.ga("chart/unstract-platform", "v1.5.1") if chart else None,
            "promoted": None,
            "late": False,
        }

    def test_cut_with_cloud_rc(self):
        self.cut_with_rc()
        st = self.state()
        self.assertEqual(
            self.branch(st, "release/1.5"),
            {
                **CUT,
                "state": "stabilizing",
                "enabled": ["cloud"],
                "next_rc": None,
                "tip_rc": "v1.5.0-rc.1",
                "ahead_of_ga": None,
                "targets": {
                    "cloud": {
                        "state": "stabilizing",
                        "rcs": ["v1.5.0-rc.1"],
                        "ga": None,
                        "promoted": None,
                        "late": False,
                    }
                },
            },
        )
        self.assertEqual(st["backport_targets"]["rc"], ["release/1.5"])
        self.assertEqual(st["supported"], {"cloud": ["release/1.5"], "on-prem": []})

    def test_cloud_ga(self):
        self.cloud_ga()
        st = self.state()
        self.assertEqual(
            self.branch(st, "release/1.5"),
            {
                **CUT,
                "state": "stabilized",
                "enabled": ["cloud"],
                "next_rc": None,
                "tip_rc": "v1.5.0-rc.1",
                "ahead_of_ga": 0,
                "targets": {"cloud": self.cloud_after_2("stabilized")},
            },
        )
        self.assertEqual(
            st["backport_targets"],
            {
                "rc": [],
                "ga": [{"branch": "release/1.5"}],
            },
        )

    def test_cloud_ga_stabilizes_a_line_with_onprem_pending(self):
        # The live case: on-prem RCs from before cloud GA, no on-prem GA.
        self.onprem_rc()
        st = self.state()
        self.assertEqual(
            self.branch(st, "release/1.5"),
            {
                **CUT,
                "state": "stabilized",
                "enabled": ["cloud", "on-prem"],
                "next_rc": None,
                "tip_rc": "v1.5.0-rc.1",
                "ahead_of_ga": 0,
                "targets": {
                    "cloud": self.cloud_after_2("stabilized"),
                    "on-prem": self.onprem("stabilizing", chart=False),
                },
            },
        )
        self.assertEqual(
            st["backport_targets"],
            {
                "rc": [],
                "ga": [{"branch": "release/1.5"}],
            },
        )
        self.assertEqual(st["supported"]["on-prem"], ["release/1.5"])

    def test_pending_onprem_on_a_line_past_eos_for_cloud(self):
        # The pending target keeps the line supported and blocks on-prem Promote of a newer line. Retire one shipped
        # line now takes it without force once a newer line is cloud production: the target is neither stabilized
        # nor late.
        self.onprem_rc()
        self.cut("1.6")
        self.push("cloud/backend", "v1.6.0-rc.1", git_ref="release/1.6")
        self.push("on-prem/backend", "v1.6.0-rc.1")
        st = self.state()
        self.assertEqual(
            rs.retire_line_refusal(st, "release/1.5"),
            "cloud is production (newest cloud GA); it retires once a newer line is promoted",
        )
        self.push("cloud/backend", "v1.6.0", git_ref="release/1.6")
        st = self.state()
        b = self.branch(st, "release/1.5")
        self.assertEqual(
            (b["state"], b["targets"]["cloud"]["state"], b["targets"]["on-prem"]),
            (
                "stabilized",
                "past-eos",
                {
                    "state": "stabilizing",
                    "rcs": ["v1.5.0-rc.3"],
                    "ga": None,
                    "promoted": None,
                    "late": False,
                },
            ),
        )
        self.assertEqual(st["retire"], [])
        self.assertEqual(len(rs.promote_blockers(st, "release/1.6", "on-prem")), 1)
        self.assertEqual(rs.retire_line_held(st, "release/1.5"), [])
        self.assertIsNone(rs.retire_line_refusal(st, "release/1.5"))

    def late_onprem(self):
        self.cloud_ga()
        self.push(
            "on-prem/backend", "v1.5.0-rc.1"
        )  # the tip's RC tag, built after the cloud GA

    def test_late_onprem_keeps_the_line_stabilized(self):
        self.late_onprem()
        st = self.state()
        b = self.branch(st, "release/1.5")
        self.assertEqual(
            (b["state"], b["targets"]["on-prem"]),
            (
                "stabilized",
                {
                    "state": "stabilizing",
                    "rcs": ["v1.5.0-rc.1"],
                    "ga": None,
                    "promoted": None,
                    "late": True,
                },
            ),
        )
        self.assertFalse(b["targets"]["cloud"]["late"])
        self.assertEqual(
            st["backport_targets"],
            {
                "rc": [],
                "ga": [{"branch": "release/1.5"}],
            },
        )
        self.assertEqual(st["supported"]["on-prem"], ["release/1.5"])
        self.assertIn(
            "| stabilized | stabilized (GA [`v1.5.0`](https://github.com/Zipstack/unstract-cloud/releases/tag/v1.5.0)) "
            "| stabilizing (rc.1, late) |",
            rs.summary(st),
        )
        self.push(
            "chart/unstract-platform", "1.5.0"
        )  # on-prem GA, on the cloud GA's commit
        b = self.branch(self.state(), "release/1.5")
        self.assertEqual(
            (b["state"], b["targets"]["on-prem"]["state"]), ("stabilized", "stabilized")
        )

    def test_late_onprem_after_a_patch_pick(self):
        self.cloud_ga()
        self.commit("pick", "release/1.5")
        self.push("on-prem/backend", "v1.5.1-rc.1", git_ref="release/1.5")
        st = self.state()
        b = self.branch(st, "release/1.5")
        self.assertEqual(
            (b["state"], b["targets"]["on-prem"]["late"]), ("stabilized", True)
        )
        self.assertEqual(st["backport_targets"]["rc"], [])

    def test_late_onprem_holds_a_line_past_eos_for_cloud(self):
        self.cloud_ga()
        self.cut("1.6")
        self.push("cloud/backend", "v1.6.0-rc.1", git_ref="release/1.6")
        self.push("cloud/backend", "v1.6.0", git_ref="release/1.6")
        self.push("on-prem/backend", "v1.5.0-rc.1")
        st = self.state()
        b = self.branch(st, "release/1.5")
        self.assertEqual(
            (b["state"], b["targets"]["cloud"]["state"]), ("stabilized", "past-eos")
        )
        self.assertEqual(st["retire"], [])
        self.assertNotIn("release/1.5", st["backport_targets"]["rc"])
        self.assertEqual(
            rs.retire_line_refusal(st, "release/1.5"),
            "on-prem still supported (stabilized, or late with no GA yet); to retire it inside the window, rerun with force",
        )
        self.assertIsNone(rs.retire_line_refusal(st, "release/1.5", force=True))
        self.push("chart/unstract-platform", "1.5.0", days=0)  # GA after its RC
        st = rs.derive(  # window over
            self.repo, NOW + dt.timedelta(days=200), lambda a: self.reg.get(a, {})
        )
        self.assertTrue(self.branch(st, "release/1.5")["targets"]["on-prem"]["late"])
        self.assertIsNone(rs.retire_line_refusal(st, "release/1.5"))

    def test_onprem_rc_after_cloud_ga_is_not_late_when_enabled_before(self):
        # Late is judged by the target's first RC, not a later RC after cloud GA.
        self.onprem_rc()
        self.commit("pick", "release/1.5")
        self.push("on-prem/backend", "v1.5.1-rc.1", git_ref="release/1.5")
        st = self.state()
        b = self.branch(st, "release/1.5")
        self.assertEqual(
            (b["state"], b["targets"]["on-prem"]["late"]), ("stabilized", False)
        )
        self.assertEqual(st["backport_targets"]["rc"], [])

    def test_ga_sharing_its_rc_registry_version_is_timed_by_its_tag(self):
        # One repository for RC and stable: the GA tag lands on the RC's version and keeps its push time.
        self.cut_with_rc()
        self.push("cloud/backend", "v1.5.0", days=400)
        os.environ["GIT_COMMITTER_DATE"] = ago(5)
        try:
            self.g("tag", "-a", "v1.5.0", "-m", "promote", "release/1.5")
        finally:
            del os.environ["GIT_COMMITTER_DATE"]
        self.push("on-prem/backend", "v1.5.0-rc.3", days=10, git_ref="release/1.5")
        b = self.branch(self.state(), "release/1.5")
        self.assertFalse(b["targets"]["on-prem"]["late"])

    def test_late_cloud_with_no_ga_retires_with_force(self):
        # Shipped on-prem first, cloud enabled later: cloud is not production until its own GA.
        self.cut("1.5")
        self.push("on-prem/backend", "v1.5.0-rc.1", days=400, git_ref="release/1.5")
        self.push("chart/unstract-platform", "v1.5.0", days=10, git_ref="release/1.5")
        self.commit("pick", "release/1.5")
        self.push("cloud/backend", "v1.5.1-rc.1", git_ref="release/1.5")
        st = self.state()
        b = self.branch(st, "release/1.5")
        self.assertEqual(
            (b["state"], b["targets"]["cloud"]["late"]), ("stabilized", True)
        )
        self.assertEqual(
            rs.retire_line_refusal(st, "release/1.5"),
            "cloud, on-prem still supported (stabilized, or late with no GA yet); to retire it inside the window, "
            "rerun with force",
        )
        self.assertIsNone(rs.retire_line_refusal(st, "release/1.5", force=True))

    def test_failed_registry_read_is_never_not_late(self):
        self.late_onprem()

        def registry(a):
            if a == "on-prem/backend":
                raise RuntimeError("registry read on-prem/backend: HTTP 503")
            return self.reg.get(a, {})

        with self.assertRaisesRegex(RuntimeError, "HTTP 503"):
            rs.derive(self.repo, NOW, registry)

    def test_both_stabilized(self):
        self.onprem_ga()
        st = self.state()
        self.assertEqual(
            self.branch(st, "release/1.5"),
            {
                **CUT,
                "state": "stabilized",
                "enabled": ["cloud", "on-prem"],
                "next_rc": None,
                "tip_rc": "v1.5.0-rc.1",
                "ahead_of_ga": 0,
                "targets": {
                    "cloud": self.cloud_after_2("stabilized"),
                    "on-prem": self.onprem("stabilized"),
                },
            },
        )
        self.assertEqual(st["supported"]["on-prem"], ["release/1.5"])

    def test_onprem_window_over(self):
        self.onprem_ga(chart_days=200)
        st = self.state()
        self.assertEqual(
            self.branch(st, "release/1.5"),
            {
                **CUT,
                "state": "stabilized",
                "enabled": ["cloud", "on-prem"],
                "next_rc": None,
                "tip_rc": "v1.5.0-rc.1",
                "ahead_of_ga": 0,
                "targets": {
                    "cloud": self.cloud_after_2("stabilized"),
                    "on-prem": self.onprem("past-eos"),
                },
            },
        )
        self.assertEqual(st["supported"], {"cloud": ["release/1.5"], "on-prem": []})
        self.assertEqual(st["retire"], [])

    def test_onprem_window_from_first_ga(self):
        self.onprem_ga(chart_days=200)
        self.push("chart/unstract-platform", "v1.5.2", days=1, git_ref="release/1.5")
        tt = self.branch(self.state(), "release/1.5")["targets"]["on-prem"]
        self.assertEqual(tt["state"], "past-eos")
        self.assertEqual(tt["ga"], self.ga("chart/unstract-platform", "v1.5.1"))

    def test_newer_cloud_ga(self):
        self.newer_cloud_ga()
        st = self.state()
        self.assertEqual(
            self.branch(st, "release/1.5"),
            {
                **CUT,
                "state": "stabilized",
                "enabled": ["cloud", "on-prem"],
                "next_rc": None,
                "tip_rc": "v1.5.0-rc.1",
                "ahead_of_ga": 0,
                "targets": {
                    "cloud": self.cloud_after_2("past-eos"),
                    "on-prem": self.onprem("stabilized"),
                },
            },
        )
        self.assertEqual(
            st["supported"], {"cloud": ["release/1.6"], "on-prem": ["release/1.5"]}
        )

    def test_retire(self):
        self.newer_cloud_ga(chart_days=200)
        st = self.state()
        self.assertEqual(
            self.branch(st, "release/1.5"),
            {
                **CUT,
                "state": "past-eos",
                "enabled": ["cloud", "on-prem"],
                "next_rc": None,
                "tip_rc": "v1.5.0-rc.1",
                "ahead_of_ga": 0,
                "targets": {
                    "cloud": self.cloud_after_2("past-eos"),
                    "on-prem": self.onprem("past-eos"),
                },
            },
        )
        self.assertEqual(st["retire"], ["release/1.5"])
        self.assertEqual(st["supported"], {"cloud": ["release/1.6"], "on-prem": []})

    def test_onprem_newest_six(self):
        for y in range(1, 9):
            self.cut(f"1.{y}")
            self.push("on-prem/backend", f"v1.{y}.0-rc.1", git_ref=f"release/1.{y}")
            self.push(
                "chart/unstract-platform", f"v1.{y}.0", days=10, git_ref=f"release/1.{y}"
            )
        self.cut("1.9")  # no on-prem GA: does not count toward the six
        self.push("on-prem/backend", "v1.9.0-rc.1", git_ref="release/1.9")
        st = self.state()
        self.assertEqual(
            st["supported"]["on-prem"], [f"release/1.{y}" for y in range(9, 2, -1)]
        )
        self.assertEqual(st["retire"], ["release/1.2", "release/1.1"])

    def test_state_skips_an_rc_number_the_rc_chart_holds(self):
        self.onprem_ga()
        self.cut("1.7")
        self.push(rs.RC_CHART, "1.7.0-rc.1")  # kept by an abandon; images and tag gone
        self.assertEqual(
            self.branch(self.state(), "release/1.7")["next_rc"], "v1.7.0-rc.2"
        )

    def test_cut_no_artifacts(self):
        self.onprem_ga()
        self.cut("1.7")
        st = self.state()
        self.assertEqual(
            self.branch(st, "release/1.7"),
            {
                "branch": "release/1.7",
                "line": "1.7",
                "state": "stabilizing",
                "enabled": [],
                "next_rc": "v1.7.0-rc.1",
                "tip_rc": None,
                "ahead_of_ga": None,
                "targets": {},
            },
        )
        self.assertTrue(all("release/1.7" not in v for v in st["supported"].values()))
        self.assertIn("release/1.7", st["backport_targets"]["rc"])

    def test_tag_not_on_branch(self):
        self.cut_with_rc()
        self.push("on-prem/backend", "v1.5.0-rc.9", git_ref=self.commit("main-only"))
        st = self.state()
        self.assertEqual(self.branch(st, "release/1.5")["enabled"], ["cloud"])
        self.assertEqual(
            st["anomalies"],
            [
                {
                    "target": "on-prem",
                    "artifact": "on-prem/backend",
                    "tag": "v1.5.0-rc.9",
                    "branch": "release/1.5",
                    "reason": "commit not on branch",
                }
            ],
        )

    def test_registry_failure(self):
        self.cut_with_rc()

        def boom(artifact):
            raise RuntimeError("HTTP 403")

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = rs.main(
                ["--repo", self.repo, "--now", "2026-09-29T00:00:00Z"], registry=boom
            )
        self.assertNotEqual(code, 0)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("HTTP 403", err.getvalue())

    def test_next_minor_ignores_legacy(self):
        self.cut("1.5")
        self.cut("1.6")
        self.g("branch", "release/v0.148.1001", "main")
        st = self.state()
        self.assertEqual(st["next_minor"], "1.7")
        self.assertEqual(
            [b["branch"] for b in st["branches"]], ["release/1.6", "release/1.5"]
        )
        # Nor is it a line in RC, so Cut's cap and environment check never count it.
        self.assertEqual(st["backport_targets"]["rc"], ["release/1.6", "release/1.5"])

    def test_retired_lines_are_history_not_anomalies(self):
        self.onprem_ga()
        retired = self.commit("1.6 work")
        self.push(
            "cloud/backend", "v1.6.0-rc.1", git_ref=retired
        )  # promoted, published, then retired: no branch
        self.push("cloud/backend", "v1.6.0", git_ref=retired)
        self.push("on-prem/backend", "v1.6.0")
        self.push("chart/unstract-platform", "v1.6.0", days=400)
        self.push(
            "cloud/backend", "v1.9.0-rc.1", git_ref=self.commit("never promoted")
        )  # still an anomaly
        st = self.state()
        self.assertEqual(
            st["anomalies"],
            [
                {
                    "target": "cloud",
                    "artifact": "cloud/backend",
                    "tag": "v1.9.0-rc.1",
                    "branch": "release/1.9",
                    "reason": "no branch",
                }
            ],
        )
        self.assertEqual([b["branch"] for b in st["branches"]], ["release/1.5"])

    def test_next_rc_moves_after_tip_is_built(self):
        self.cloud_ga()
        self.commit("pick", "release/1.5")
        self.assertEqual(
            {
                k: self.branch(self.state(), "release/1.5")[k]
                for k in ("next_rc", "tip_rc")
            },
            {"next_rc": "v1.5.1-rc.1", "tip_rc": None},
        )

    def test_summary(self):
        self.newer_cloud_ga()
        with unittest.mock.patch.dict(os.environ, {"GITHUB_SERVER_URL": ""}):
            out = rs.summary(self.state())
        self.assertIn(
            "| `release/1.6` | stabilized | stabilized (GA `v1.6.0`) | - | `v1.6.0-rc.1` | - | 0 |",
            out,
        )
        self.assertIn(
            "| `release/1.5` | stabilized | past-eos | stabilized (GA `v1.5.1`) | `v1.5.0-rc.1` | - | 0 |",
            out,
        )
        self.assertIn("next_minor: 1.7", out)
        for opening in (
            "States:",
            "- stabilizing: no GA yet; still supported.",
            "- stabilized: has a GA, and at least one product is inside its support rule",
            "- past-eos: past end of support",
            "- An on-prem target with RCs but no GA stays stabilizing",
        ):
            self.assertIn(opening, out)
        self.assertIn(
            f"on-prem: newest {rs.WINDOW_LINES} on-prem GA lines, up to {rs.WINDOW.days} days from the line's first stable chart",
            out,
        )
        web = "https://github.com/Zipstack/unstract-cloud"
        env = {
            "GITHUB_SERVER_URL": "https://github.com",
            "GITHUB_REPOSITORY": "Zipstack/unstract-cloud",
        }
        with unittest.mock.patch.dict(os.environ, env):
            out = rs.summary(self.state())
        self.assertIn(
            f"| [`release/1.6`]({web}/tree/release/1.6) | stabilized "
            f"| stabilized (GA [`v1.6.0`]({web}/releases/tag/v1.6.0)) | - "
            f"| [`v1.6.0-rc.1`]({web}/releases/tag/v1.6.0-rc.1) | - | 0 |",
            out,
        )

    def test_summary_retired_lines(self):
        self.cloud_ga()
        st = self.state()
        self.assertNotIn("Retired lines", rs.summary(st, self.repo))
        # Tag dates run against name order, so a sort by name would pick other tags.
        for i, day in enumerate([3, 6, 1, 5, 2, 4]):
            reason = "line one\nline two" if i == 5 else f"reason {i}"
            subprocess.run(
                [
                    "git",
                    "-C",
                    self.repo,
                    "-c",
                    "user.name=Dev",
                    "-c",
                    "user.email=dev@example.com",
                    "tag",
                    "-a",
                    f"retired/1.{i}-abc{i}",
                    "-m",
                    f"retired release/1.{i}: {reason}",
                ],
                check=True,
                env={
                    **os.environ,
                    "GIT_COMMITTER_DATE": f"2026-01-0{day}T00:00:00+00:00",
                },
            )
        with unittest.mock.patch.dict(os.environ, {"GITHUB_SERVER_URL": ""}):
            out = rs.summary(st, self.repo)
            self.assertNotIn("Retired lines", rs.summary(st))
        self.assertIn(
            "\n".join(
                [
                    "- 1.1, 2026-01-06: reason 1 (`retired/1.1-abc1`)",
                    "- 1.3, 2026-01-05: reason 3 (`retired/1.3-abc3`)",
                    "- 1.5, 2026-01-04: line one line two (`retired/1.5-abc5`)",
                    "- 1.0, 2026-01-03: reason 0 (`retired/1.0-abc0`)",
                    "- 1.4, 2026-01-02: reason 4 (`retired/1.4-abc4`)",
                ]
            ),
            out,
        )
        self.assertNotIn("retired/1.2-abc2", out)

    def test_ahead_of_ga(self):
        self.cloud_ga()
        self.g("tag", "v1.5.1", "release/1.5")  # latest stable tag counts, not the first
        self.commit("pick 1", "release/1.5")
        self.commit("pick 2", "release/1.5")
        self.cut("1.6")
        st = self.state()
        self.assertEqual(
            [self.branch(st, b)["ahead_of_ga"] for b in ("release/1.5", "release/1.6")],
            [2, None],
        )
        self.assertIn("| v1.5.2-rc.1 | 2 |", rs.summary(st))

    def test_rbo_line_in_squash_message(self):
        self.cut("1.5")
        squash = (
            "UN-1 [MISC] pin redis (#9)\n\n* chore: pin redis\n\nwhy it is pinned\n\n"
            "* Release-branch-only: UN-1\n\n---------\n\nCo-authored-by: x <x@example.com>"
        )
        cases = {
            squash: "release-branch-only",  # COMMIT_MESSAGES squash: the bot's subject-only commit as `* ...`
            "fix: pin\n\nbody\n\nRelease-branch-only: UN-1": "release-branch-only",
            "fix: pin\n\nsee the Release-branch-only: UN-1 note": "invalid",  # mid-line is not the line
            "fix: pin\n\n** Release-branch-only: UN-1": "invalid",
        }
        for msg, kind in cases.items():
            sha = self.commit(msg, "release/1.5")
            self.assertEqual(rm.classify_commit(self.repo, sha), kind, msg)
        self.assertEqual(rm.RBO_RE.findall(squash), ["UN-1"])

    def test_promote_blockers(self):
        """Promote order per target: only an older line with the target enabled and not GA for it blocks."""
        msg = "release/{} is not GA for {} yet: promote and publish it first, or retire it (Retire one shipped line now; Abandon a line that never shipped when it has no GA); to override, rerun with force and a reason"
        self.onprem_rc()
        self.cut("1.6")
        self.push("cloud/backend", "v1.6.0-rc.1", git_ref="release/1.6")
        self.cut("1.7")
        st = self.state()
        self.assertEqual(
            rs.promote_blockers(st, "release/1.5", "cloud"), []
        )  # no older line
        self.assertEqual(rs.promote_blockers(st, "release/1.6", "cloud"), [])
        self.assertEqual(
            rs.promote_blockers(st, "release/1.6", "on-prem"),
            [msg.format("1.5", "on-prem")],
        )
        # (b) on-prem is not enabled on 1.6, so 1.6 never blocks on-prem
        self.assertEqual(
            rs.promote_blockers(st, "release/1.7", "on-prem"),
            [msg.format("1.5", "on-prem")],
        )
        self.assertEqual(
            rs.promote_blockers(st, "release/1.7", "cloud"), [msg.format("1.6", "cloud")]
        )
        self.assertEqual(
            rs.promote_blockers(st, "release/1.8", "cloud"), [msg.format("1.6", "cloud")]
        )
        self.push("chart/unstract-platform", "v1.5.1", git_ref="release/1.5")
        self.assertEqual(rs.promote_blockers(self.state(), "release/1.6", "on-prem"), [])
        self.g("branch", "-D", "release/1.6")
        self.assertEqual(rs.promote_blockers(self.state(), "release/1.7", "cloud"), [])

    def test_enable_blockers(self):
        """A target is enabled only on a line newer than every line already GA for it."""
        msg = "release/{} is older than release/{}, already GA for {}: enable {} on a newer line instead"
        self.cut("1.4")
        self.push("cloud/backend", "v1.4.0-rc.1", git_ref="release/1.4")
        self.newer_cloud_ga()
        st = self.state()
        self.assertEqual(
            rs.enable_blockers(st, "release/1.4", "on-prem"),
            [msg.format("1.4", "1.5", "on-prem", "on-prem")],
        )
        self.assertEqual(rs.enable_blockers(st, "release/1.6", "on-prem"), [])
        # (c) a target already enabled on the older line is not affected: a patch RC still builds
        self.assertEqual(rs.enable_blockers(st, "release/1.4", "cloud"), [])
        self.assertEqual(rs.enable_blockers(st, "release/1.5", "on-prem"), [])

    def test_no_order_block_on_a_ga_line(self):
        """Invariant: in a state reached only by moves the enable rule and the promote order allow, a patch on a
        line already GA for a target is never order-blocked. Without the enable rule it can be.
        """
        rc, ga = (
            {"cloud": ("cloud/backend", ".0"), "on-prem": ("on-prem/backend", ".1")},
            {"cloud": "cloud/backend", "on-prem": "chart/unstract-platform"},
        )
        refused = []

        def enable(line, t):
            if rs.enable_blockers(self.state(), f"release/{line}", t):
                return refused.append(("enable", line, t))
            self.push(
                rc[t][0], f"v{line}{rc[t][1]}-rc.{self.n}", git_ref=f"release/{line}"
            )  # a later call is a patch RC

        def go_ga(line, t):
            st = self.state()
            if t not in self.branch(st, f"release/{line}")[
                "targets"
            ] or rs.promote_blockers(st, f"release/{line}", t):
                return refused.append(("ga", line, t))
            self.push(ga[t], f"v{line}{rc[t][1]}", git_ref=f"release/{line}")

        def check():
            st = self.state()
            for b in st["branches"]:
                for t, v in b["targets"].items():
                    if v["ga"]:
                        self.assertEqual(
                            rs.promote_blockers(st, b["branch"], t), [], (b["branch"], t)
                        )

        self.cut("1.4")
        self.cut("1.5")
        moves = [
            (enable, "1.5", "cloud"),
            (go_ga, "1.5", "cloud"),
            (enable, "1.5", "on-prem"),
            (self.cut, "1.6"),
            (enable, "1.6", "cloud"),
            (enable, "1.6", "on-prem"),
            (go_ga, "1.6", "on-prem"),
            (go_ga, "1.6", "cloud"),
            (go_ga, "1.5", "on-prem"),
            (enable, "1.4", "on-prem"),
            (enable, "1.4", "cloud"),
            (go_ga, "1.6", "on-prem"),
            (self.cut, "1.7"),
            (enable, "1.7", "on-prem"),
            (enable, "1.5", "on-prem"),
        ]
        for f, *args in moves:
            f(*args)
            check()
        self.assertEqual(
            refused,
            [
                ("ga", "1.6", "on-prem"),
                ("enable", "1.4", "on-prem"),
                ("enable", "1.4", "cloud"),
            ],
        )
        # enabling on-prem on 1.4 behind GA lines anyway order-blocks every newer GA line's patch
        self.push("on-prem/backend", "v1.4.1-rc.1", git_ref="release/1.4")
        self.assertTrue(rs.promote_blockers(self.state(), "release/1.6", "on-prem"))

    def chart(self, ver, branch, msg, email="dev@example.com"):
        self.g("checkout", "-q", branch)
        os.makedirs(os.path.join(self.repo, os.path.dirname(rm.CHART)), exist_ok=True)
        with open(os.path.join(self.repo, rm.CHART), "w") as f:
            f.write(f"name: x\nversion: {ver}\n")
        self.g("add", rm.CHART)
        rm.git(
            self.repo,
            "-c",
            "user.name=bot",
            "-c",
            f"user.email={email}",
            "commit",
            "-q",
            "-m",
            msg,
        )
        self.g("checkout", "-q", "main")

    # The repo's own chart files, bumped with Take RC's and Promote's seds: GA commit fixtures from real chart files.
    ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
    on_chart = unittest.skipUnless(
        os.path.exists(os.path.join(ROOT, rm.CHART)), "the cloud repo's chart"
    )

    def sed_chart(self, tag, bare=False):
        """bare: the chart version without the v, as older bumps set it."""
        chart, values = (os.path.join(self.repo, f) for f in (rm.CHART, rm.VALUES))
        subprocess.run(
            [
                "sed",
                "-i",
                "-E",
                f's/^version: .*/version: {tag[1:] if bare else tag}/; s/^appVersion: .*/appVersion: "{tag}"/',
                chart,
            ],
            check=True,
        )
        subprocess.run(
            ["sed", "-i", "-E", f"s/(&UNSTRACT_APPS_VERSION ).*/\\1{tag}/", values],
            check=True,
        )

    def bot_commit(self, msg, *paths):
        rm.git(
            self.repo,
            "-c",
            "user.name=releases-bot",
            "-c",
            f"user.email={rm.BOT_EMAIL}",
            "commit",
            "-q",
            "-m",
            msg,
            "--",
            *paths,
        )
        return self.g("rev-parse", "HEAD")

    def rc_on_chart(self, tag, branch="release/1.5"):
        """Take RC's bump commit for tag on branch, tagged; the real chart files are added on the first one."""
        self.g("checkout", "-q", branch)
        for f in (rm.CHART, rm.VALUES):
            dst = os.path.join(self.repo, f)
            if not os.path.exists(dst):
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                with open(os.path.join(self.ROOT, f)) as src, open(dst, "w") as out:
                    out.write(src.read())
                self.g("add", f)
                self.g("commit", "-q", "-m", f"add {f}")
        self.sed_chart(tag)
        sha = self.bot_commit(f"release: chart {tag}", rm.CHART, rm.VALUES)
        self.g("tag", tag)
        self.g("checkout", "-q", "main")
        return sha

    def ga_commit(self, stable, on, tag=True, bare=False):
        """Promote's GA commit on the RC commit on, off the line."""
        self.g("checkout", "-q", "--detach", on)
        self.sed_chart(stable, bare)
        ver = stable[1:] if bare else stable
        sha = self.bot_commit(f"release: chart {ver}", rm.CHART, rm.VALUES)
        if tag:
            self.g("tag", stable)
        self.g("checkout", "-q", "main")
        return sha

    @on_chart
    def test_ga_commit_off_the_line(self):
        self.cut("1.5")
        rc = self.rc_on_chart("v1.5.0-rc.1")
        self.push("cloud/backend", "v1.5.0-rc.1")
        self.assertEqual(rm.promote_version(self.repo, "v1.5.0-rc.1"), "v1.5.0")
        # A backport lands during QA; the GA commit still goes on the RC commit.
        self.commit("fix during QA", "release/1.5")
        ga = self.ga_commit("v1.5.0", rc)
        self.push("cloud/backend", "v1.5.0")
        self.assertFalse(rm.is_ancestor(self.repo, ga, "release/1.5"))
        self.assertTrue(rm.is_ga_bump(self.repo, ga, rc, "v1.5.0"))
        self.assertEqual(rm.rc_commit(self.repo, "v1.5.0"), rc)
        self.assertEqual(rm.rc_commit(self.repo, rc), rc)
        chart = self.g("show", f"v1.5.0:{rm.VALUES}").splitlines()[0]
        self.assertEqual(chart, "UNSTRACT_APPS_VERSION: &UNSTRACT_APPS_VERSION v1.5.0")
        # On-prem later promotes rc.1 onto the same v1.5.0.
        self.assertEqual(rm.promote_version(self.repo, "v1.5.0-rc.1"), "v1.5.0")
        state = self.state()
        self.assertEqual(state["anomalies"], [])
        row = self.branch(state, "release/1.5")
        self.assertEqual(row["targets"]["cloud"]["ga"]["tag"], "v1.5.0")
        self.assertEqual(row["ahead_of_ga"], 1)  # the fix, not the GA commit
        self.assertEqual(rm.rc_version(self.repo, "release/1.5"), "v1.5.1-rc.1")
        self.g("update-ref", "refs/remotes/origin/release/1.5", "release/1.5")
        import backport as bp

        self.assertEqual(bp.latest_tag(self.repo, "release/1.5"), ("v1.5.0", 1))
        # The next patch: its RC and stable follow v1.5.0, and the old RC is a downgrade.
        rc2 = self.rc_on_chart("v1.5.1-rc.1")
        self.assertEqual(rm.promote_version(self.repo, "v1.5.1-rc.1"), "v1.5.1")
        self.assertEqual(rm.rc_commit(self.repo, rc2), rc2)
        # A GA commit made before the chart version had the v still resolves to its RC commit.
        old = self.ga_commit("v1.5.1", rc2, bare=True)
        self.assertTrue(rm.is_ga_bump(self.repo, old, rc2, "v1.5.1"))
        self.assertEqual(rm.rc_commit(self.repo, "v1.5.1"), rc2)
        # A stable tag on a GA commit whose RC commit is off the line is an anomaly.
        self.g("checkout", "-q", "--detach", rc)
        self.g("commit", "-q", "--allow-empty", "-m", "off the line")
        off = self.g("rev-parse", "HEAD")
        self.g("tag", "-d", "v1.5.0")
        self.g("tag", "v1.5.0", self.ga_commit("v1.5.0", off, tag=False))
        self.assertEqual(
            [a["reason"] for a in self.state()["anomalies"]], ["commit not on branch"]
        )

    @on_chart
    def test_ga_commit_guard(self):
        self.cut("1.5")
        self.g("checkout", "-q", "release/1.5")
        with open(os.path.join(self.repo, "notes.txt"), "w") as f:
            f.write("")
        self.g("add", "notes.txt")
        self.g("commit", "-q", "-m", "notes")
        self.g("checkout", "-q", "main")
        rc = self.rc_on_chart("v1.5.0-rc.1")

        def stray(
            edit,
            msg="release: chart v1.5.0",
            bot=True,
            paths=(rm.CHART, rm.VALUES),
            bare=False,
        ):
            self.g("checkout", "-q", "--detach", rc)
            self.sed_chart("v1.5.0", bare)
            edit()
            self.g("add", *paths)
            if bot:
                sha = self.bot_commit(msg, *paths)
            else:
                self.g("commit", "-q", "-m", msg, "--", *paths)
                sha = self.g("rev-parse", "HEAD")
            self.g("checkout", "-q", "main")
            return rm.ga_bump_stray(self.repo, rc, sha, "v1.5.0"), rm.is_ga_bump(
                self.repo, sha, rc, "v1.5.0"
            )

        def append(path, text):
            def edit():
                with open(os.path.join(self.repo, path), "a") as f:
                    f.write(text)

            return edit

        self.assertEqual(stray(lambda: None), ([], True))
        # Older GA commits: chart version and subject without the v.
        self.assertEqual(
            stray(lambda: None, "release: chart 1.5.0", bare=True), ([], True)
        )

        def chmod():
            os.chmod(os.path.join(self.repo, rm.CHART), 0o755)

        # Each case trips one check only: another file, a mode change, an unknown line, a key set twice.
        for edit, paths, want in (
            (
                append("notes.txt", "x\n"),
                (rm.CHART, rm.VALUES, "notes.txt"),
                ["M: notes.txt"],
            ),
            (chmod, (rm.CHART, rm.VALUES), ["mode, create or delete"]),
            (
                append(rm.VALUES, "extra: 1\n"),
                (rm.CHART, rm.VALUES),
                [f"{rm.VALUES}: +extra: 1"],
            ),
            (
                append(rm.CHART, "version: v1.5.0\n"),
                (rm.CHART, rm.VALUES),
                [f"{rm.CHART}: version: changed 2 times"],
            ),
        ):
            self.assertEqual(stray(edit, paths=paths), (want, False))
        # A key left unchanged.
        self.assertEqual(
            stray(lambda: self.g("checkout", "-q", rc, "--", rm.VALUES)),
            (
                [
                    f"{rm.VALUES}: UNSTRACT_APPS_VERSION: &UNSTRACT_APPS_VERSION changed 0 times"
                ],
                False,
            ),
        )
        # A wrong value, a human author, a wrong subject.
        self.assertEqual(
            stray(lambda: self.sed_chart("v1.5.9"))[0][:3],
            [
                f"{rm.CHART}: +version: v1.5.9",
                f'{rm.CHART}: +appVersion: "v1.5.9"',
                f"{rm.VALUES}: +UNSTRACT_APPS_VERSION: &UNSTRACT_APPS_VERSION v1.5.9",
            ],
        )
        self.assertFalse(stray(lambda: None, bot=False)[1])
        self.assertFalse(stray(lambda: None, msg="release: chart v1.5.0-rc.1")[1])
        # Not on the RC commit: a commit in between.
        self.commit("in between", "release/1.5")
        ga = self.ga_commit("v1.5.0", "release/1.5", tag=False)
        self.assertFalse(rm.is_ga_bump(self.repo, ga, rc, "v1.5.0"))

    def test_already_bumped(self):
        self.cut("1.5")
        # Older bumps: version and subject without the v.
        self.chart("1.5.0-rc.1", "release/1.5", "release: chart 1.5.0-rc.1", rm.BOT_EMAIL)
        self.assertTrue(rm.already_bumped(self.repo, "release/1.5", "v1.5.0-rc.1"))
        self.chart(
            "v1.5.0-rc.1", "release/1.5", "release: chart 1.5.0-rc.2", rm.BOT_EMAIL
        )
        self.assertFalse(rm.already_bumped(self.repo, "release/1.5", "v1.5.0-rc.1"))
        self.chart(
            "v1.5.0-rc.3", "release/1.5", "release: chart v1.5.0-rc.3", rm.BOT_EMAIL
        )
        self.assertTrue(rm.already_bumped(self.repo, "release/1.5", "v1.5.0-rc.3"))
        self.assertFalse(
            rm.already_bumped(self.repo, "release/1.5", "v1.5.0-rc.2")
        )  # chart not at the version
        self.commit(
            "fix after the bump", "release/1.5"
        )  # chart still at the version, tip is a normal commit
        self.assertFalse(rm.already_bumped(self.repo, "release/1.5", "v1.5.0-rc.3"))
        self.chart(
            "1.5.0-rc.2", "release/1.5", "release: chart 1.5.0-rc.2"
        )  # right subject, not the bot
        self.assertFalse(rm.already_bumped(self.repo, "release/1.5", "v1.5.0-rc.2"))

    def test_promoted_from_build_artifact(self):
        self.onprem_rc()
        self.push(
            "on-prem/backend", "v1.5.1", git_ref="release/1.5"
        )  # Promote on-prem, chart not published
        onprem = self.branch(self.state(), "release/1.5")["targets"]["on-prem"]
        self.assertEqual(
            onprem,
            {
                "state": "stabilizing",
                "rcs": ["v1.5.0-rc.3"],
                "ga": None,
                "promoted": self.ga("on-prem/backend", "v1.5.1"),
                "late": False,
            },
        )
        self.push(
            "chart/unstract-platform", "v1.5.1"
        )  # Publish: GA and state move, promoted does not
        onprem = self.branch(self.state(), "release/1.5")["targets"]["on-prem"]
        self.assertEqual(
            (onprem["state"], onprem["ga"], onprem["promoted"]),
            (
                "stabilized",
                self.ga("chart/unstract-platform", "v1.5.1"),
                self.ga("on-prem/backend", "v1.5.1"),
            ),
        )
        self.push(
            "on-prem/backend", "v1.5.2", git_ref="release/1.5"
        )  # a patch: promoted is the newer stable
        onprem = self.branch(self.state(), "release/1.5")["targets"]["on-prem"]
        self.assertEqual(onprem["promoted"], self.ga("on-prem/backend", "v1.5.2"))

    def test_tip_rc_slack(self):
        self.cut_with_rc()
        self.assertNotIn(
            "tip_rc_slack", self.branch(self.state(), "release/1.5")
        )  # lightweight tag: no key
        url = "https://example.slack.com/archives/C0123ABC/p1759900000000100"
        self.g(
            "tag",
            "-f",
            "-a",
            "v1.5.0-rc.1",
            "-m",
            "rc: built for x",
            "-m",
            f"Slack: {url}",
            "release/1.5",
        )
        st = self.state()
        self.assertEqual(self.branch(st, "release/1.5")["tip_rc_slack"], url)
        self.assertIn(
            f"| [`v1.5.0-rc.1`](https://github.com/Zipstack/unstract-cloud/releases/tag/v1.5.0-rc.1) ([Slack]({url})) |",
            rs.summary(st),
        )

    def test_next_minor_cutover_fallback(self):
        self.g("tag", "v0.181.0")
        self.g("tag", "v0.181.1001")
        self.g("tag", "v0.182.0-rc.1")  # RC tags do not count
        self.g("branch", "side", "main")
        self.commit("off-main", "side")
        self.g("tag", "v0.190.0", "side")  # stable, but not reachable from main
        self.g(
            "branch", "release/v0.148.1001", "main"
        )  # legacy head: still the cutover case
        st = self.state()
        self.assertEqual((st["branches"], st["next_minor"]), ([], "0.182"))
        self.cut("0.182")
        self.assertEqual(self.state()["next_minor"], "0.183")

    def built_by_mistake(self):
        """release/1.9: cut, one bot commit, built once as v1.9.0-rc.1 on cloud and on-prem."""
        self.g("checkout", "-q", "-b", "release/1.9")
        rm.git(
            self.repo,
            "-c",
            "user.name=bot",
            "-c",
            f"user.email={rm.BOT_EMAIL}",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "pin",
        )
        self.g("checkout", "-q", "main")
        self.push("cloud/backend", "v1.9.0-rc.1", git_ref="release/1.9")
        self.push("on-prem/backend", "v1.9.0-rc.1")
        self.push(
            "cloud/backend", "v1.5.0"
        )  # other versions keep the cloud package non-empty

    def test_abandon_plan_built_by_mistake(self):
        self.built_by_mistake()
        self.push("cloud/backend", "v1.9.0-rc.2")
        self.reg["cloud/backend"]["edge"] = self.reg["cloud/backend"][
            "v1.9.0-rc.2"
        ]  # mixed tags: kept
        plan = rs.abandon_plan(
            self.repo, "release/1.9", lambda a: self.reg.get(a, {}), dict
        )
        rc1 = self.reg["cloud/backend"]["v1.9.0-rc.1"]["digest"]
        self.assertEqual(
            plan,
            {
                "ga": [],
                "used": [],
                "rc_tags": ["v1.9.0-rc.1"],
                "versions": {
                    "cloud/backend": [
                        {"id": None, "digest": rc1, "tags": ["v1.9.0-rc.1"]}
                    ]
                },
                "kept": ["on-prem/backend:v1.9.0-rc.1"],
            },
        )  # last version of on-prem/backend
        self.g("branch", "release/1.8", "main")  # never built: nothing to delete
        self.assertEqual(
            rs.abandon_plan(self.repo, "release/1.8", lambda a: {}, dict)["versions"], {}
        )

    def test_abandoned_minor_passes_the_cut_check(self):
        self.built_by_mistake()
        reg = lambda a: self.reg.get(a, {})
        self.assertEqual(rs.used_tags(self.repo, "1.9", reg), ["v1.9.0-rc.1"])
        plan = rs.abandon_plan(self.repo, "release/1.9", reg, dict)
        for a, versions in plan["versions"].items():
            for v in versions:
                for t in v["tags"]:
                    del self.reg[a][t]
        self.g("tag", "-d", *plan["rc_tags"])
        self.g("branch", "-D", "release/1.9")
        self.assertEqual(self.reg["on-prem/backend"], {"v1.9.0-rc.1": unittest.mock.ANY})
        self.assertEqual(rs.used_tags(self.repo, "1.9", reg), [])
        self.push("on-prem/backend", "v1.9.0")  # a GA in the registry: the minor shipped
        self.assertEqual(rs.used_tags(self.repo, "1.9", reg), ["v1.9.0"])

    def test_abandon_plan_keeps_the_newest_rc(self):
        self.built_by_mistake()
        for n in range(2, 11):
            self.push("on-prem/backend", f"v1.9.0-rc.{n}")
        plan = rs.abandon_plan(
            self.repo, "release/1.9", lambda a: self.reg.get(a, {}), dict
        )
        self.assertIn("on-prem/backend:v1.9.0-rc.10", plan["kept"])
        dropped = [t for v in plan["versions"]["on-prem/backend"] for t in v["tags"]]
        self.assertEqual(dropped, [f"v1.9.0-rc.{n}" for n in range(1, 10)])

    def test_abandon_plan_deletes_rc_charts(self):
        self.built_by_mistake()
        chart = {
            f"1.9.0-rc.{n}": {"id": None, "digest": f"sha256:c{n}", "pushed_at": "x"}
            for n in (1, 2)
        }
        chart["1.8.0-rc.1"] = {"id": None, "digest": "sha256:c0", "pushed_at": "x"}
        plan = rs.abandon_plan(
            self.repo,
            "release/1.9",
            lambda a: self.reg.get(a, {}),
            lambda: {"on-prem/unstract-platform": chart},
        )
        self.assertEqual(
            plan["versions"]["on-prem/unstract-platform"],
            [
                {"id": None, "digest": "sha256:c1", "tags": ["1.9.0-rc.1"]},
                {"id": None, "digest": "sha256:c2", "tags": ["1.9.0-rc.2"]},
            ],
        )  # another line's chart keeps the package from emptying

    def test_abandon_keeps_the_newest_rc_chart(self):
        self.built_by_mistake()
        chart = {
            f"1.9.0-rc.{n}": {"id": None, "digest": f"sha256:c{n}", "pushed_at": "x"}
            for n in range(1, 11)
        }
        plan = rs.abandon_plan(
            self.repo,
            "release/1.9",
            lambda a: self.reg.get(a, {}),
            lambda: {"on-prem/unstract-platform": chart},
        )
        self.assertIn(
            "on-prem/unstract-platform:1.9.0-rc.10", plan["kept"]
        )  # rc.10 sorts after rc.9
        dropped = [
            t for v in plan["versions"]["on-prem/unstract-platform"] for t in v["tags"]
        ]
        self.assertEqual(dropped, [f"1.9.0-rc.{n}" for n in range(1, 10)])

    def test_rc_chart_tags_are_never_allocated_again(self):
        asked = []
        # Older RC charts were pushed without the v.
        chart = {"1.9.0-rc.1": {}, "v1.9.0-rc.2": {}, "1.9.0": {}, "latest": {}}
        tags = rs.rc_chart_tags(lambda a: asked.append(a) or chart)
        self.assertEqual(asked, [rs.RC_CHART])
        self.assertEqual(tags, {"v1.9.0-rc.1", "v1.9.0-rc.2"})

    def test_abandon_plan_refusals(self):
        self.built_by_mistake()
        plan = lambda: rs.abandon_plan(
            self.repo, "release/1.9", lambda a: self.reg.get(a, {}), dict
        )
        self.push("chart/unstract-platform", "v1.9.0")
        self.assertEqual(plan()["ga"], ["chart/unstract-platform:v1.9.0"])
        self.g("tag", "v1.9.0", "release/1.9")
        self.assertEqual(plan()["ga"], ["v1.9.0", "chart/unstract-platform:v1.9.0"])
        human = self.commit("human RBO-less work", "release/1.9")
        self.assertEqual(plan()["used"], [human[:12]])

    def test_ga_tag_off_the_branch_is_not_the_lines(self):
        self.cut_with_rc()
        self.push("cloud/backend", "v1.5.0")
        self.assertIsNone(
            self.branch(self.state(), "release/1.5")["targets"]["cloud"]["ga"]
        )
        self.commit("later")
        self.push("cloud/backend", "v1.5.0", git_ref="main")
        self.assertIsNone(
            self.branch(self.state(), "release/1.5")["targets"]["cloud"]["ga"]
        )
        self.push("cloud/backend", "v1.5.1", git_ref="release/1.5")  # its own GA counts
        self.assertEqual(
            self.branch(self.state(), "release/1.5")["targets"]["cloud"]["ga"]["tag"],
            "v1.5.1",
        )

    def test_used_tags(self):
        self.commit("old")
        self.g("tag", "v1.5.0-rc.1", "main")
        self.push("chart/unstract-platform", "1.6.0")  # registry only, read as v1.6.0
        self.push("on-prem/backend", "v1.6.1-rc.2")
        self.push("cloud/backend", "v1.60.0")
        self.push("cloud/backend", "v1.7.0-dev")  # not a version tag
        reg = lambda a: self.reg.get(a, {})
        self.assertEqual(rs.used_tags(self.repo, "1.5", reg), ["v1.5.0-rc.1"])
        self.assertEqual(rs.used_tags(self.repo, "1.6", reg), ["v1.6.0"])
        self.assertEqual(rs.used_tags(self.repo, "1.7", reg), [])

    def test_chart_push_without_v(self):
        # Publish pushes the chart as its Chart.yaml version, X.Y.Z: it anchors on-prem GA as vX.Y.Z.
        self.onprem_rc()
        self.push("chart/unstract-platform", "1.5.1", git_ref="release/1.5")
        tt = self.branch(self.state(), "release/1.5")["targets"]["on-prem"]
        self.assertEqual(
            (tt["state"], tt["ga"]),
            (
                "stabilized",
                {"tag": "v1.5.1", **self.reg["chart/unstract-platform"]["1.5.1"]},
            ),
        )
        self.push("cloud/backend", "1.5.1")  # only a chart tag is read this way
        self.assertEqual(
            self.branch(self.state(), "release/1.5")["targets"]["cloud"]["promoted"][
                "tag"
            ],
            "v1.5.0",
        )
        self.built_by_mistake()
        self.push("chart/unstract-platform", "1.9.0")
        self.assertEqual(
            rs.abandon_plan(
                self.repo, "release/1.9", lambda a: self.reg.get(a, {}), dict
            )["ga"],
            ["chart/unstract-platform:v1.9.0"],
        )

    def test_oss_repo_config(self):
        # The OSS repo runs this same file: one target, oss, read from ee- git tags; plain v* community tags never count.
        self.addCleanup(rs.use, rs.SLUG)
        rs.use("unstract")
        self.state = lambda: rs.derive(
            self.repo, NOW, lambda a: self.fail(f"registry read of {a}")
        )
        self.g("tag", "v1.9.0")  # a community release on main
        for line in ("1.5", "1.6"):
            self.cut(line)
            self.g("tag", f"ee-v{line}.0-rc.1", f"release/{line}")
            self.g("tag", f"ee-v{line}.0", f"release/{line}")
            self.g("tag", f"v{line}.7", f"release/{line}")  # never the line's GA
        self.cut("1.7")
        self.g("tag", "ee-v1.7.0-rc.1", "release/1.7")
        # Stabilized from its own ee-vX.Y.0, which the paired cloud line's first Promote tags.
        st = self.state()
        self.assertEqual(
            [(b["branch"], b["state"]) for b in st["branches"]],
            [
                ("release/1.7", "stabilizing"),
                ("release/1.6", "stabilized"),
                ("release/1.5", "stabilized"),
            ],
        )
        # No support window: past on-prem's, an OSS GA line stays stabilized; the cloud lines pinning it retire it.
        late = rs.derive(
            self.repo, NOW + 2 * rs.WINDOW, lambda a: self.fail(f"registry read of {a}")
        )
        self.assertEqual(
            ([b["state"] for b in late["branches"]], late["retire"]),
            (["stabilizing", "stabilized", "stabilized"], []),
        )
        self.assertEqual(
            (st["retire"], st["backport_targets"]["rc"], st["anomalies"]),
            ([], ["release/1.7"], []),
        )
        self.assertEqual(
            st["next_minor"], "1.8"
        )  # the community v1.9.0 on main is not this repo's minor
        self.assertEqual(
            self.branch(st, "release/1.6")["targets"]["oss"]["ga"]["tag"], "ee-v1.6.0"
        )
        self.assertIn(
            "| branch | state | oss | tip_rc | next_rc | ahead_of_ga |", rs.summary(st)
        )
        web = "https://github.com/Zipstack/unstract"
        with unittest.mock.patch.dict(
            os.environ, {"GITHUB_REPOSITORY": "Zipstack/unstract"}
        ):
            out = rs.summary(st)
        self.assertIn(
            f"| [`release/1.6`]({web}/tree/release/1.6) | stabilized "
            f"| stabilized (GA [`ee-v1.6.0`]({web}/releases/tag/ee-v1.6.0)) "
            f"| [`ee-v1.6.0-rc.1`]({web}/releases/tag/ee-v1.6.0-rc.1) | - | 0 |",
            out,
        )
        self.commit("fix on 1.6", "release/1.6")
        self.assertEqual(
            self.branch(self.state(), "release/1.6")["next_rc"], "ee-v1.6.1-rc.1"
        )
        # No promote order for OSS: 1.8 promotes while 1.7 is not GA; cloud's order would block it.
        self.cut("1.8")
        self.g("tag", "ee-v1.8.0-rc.1", "release/1.8")
        st = self.state()
        self.assertEqual(rs.promote_blockers(st, "release/1.8", "oss"), [])
        rs.KEPT = set()
        self.assertEqual(
            rs.promote_blockers(st, "release/1.8", "oss"),
            [
                "release/1.7 is not GA for oss yet: promote and publish it first, or retire it (Retire one shipped line now; Abandon a line that never shipped when it has no GA); to override, rerun with force and a reason"
            ],
        )

    def test_next_minor_past_stable_tag_on_main(self):
        self.g("tag", "v1.5.14")
        self.commit("more main work")
        self.g("tag", "v1.6.0")
        self.g("branch", "release/1.5", "v1.5.14")
        self.assertEqual(self.state()["next_minor"], "1.7")

    def test_already_bumped_no_chart(self):
        self.cut("1.5")

        def bump(msg):
            rm.git(
                self.repo,
                "-c",
                "user.name=bot",
                "-c",
                f"user.email={rm.BOT_EMAIL}",
                "commit",
                "-q",
                "--allow-empty",
                "-m",
                msg,
            )

        self.g("checkout", "-q", "release/1.5")
        bump("release: 1.5.0-rc.1")
        self.assertTrue(rm.already_bumped(self.repo, "release/1.5", "v1.5.0-rc.1"))
        self.assertFalse(rm.already_bumped(self.repo, "release/1.5", "v1.5.0-rc.2"))
        bump("release: chart 1.5.0-rc.2")  # the chart subject needs a chart
        self.assertFalse(rm.already_bumped(self.repo, "release/1.5", "v1.5.0-rc.2"))

    def test_retire_line(self):
        refusal = lambda force=False: rs.retire_line_refusal(
            self.state(), "release/1.5", force
        )
        self.onprem_rc()
        self.assertEqual(
            refusal(True),
            "cloud is production (newest cloud GA); it retires once a newer line is promoted",
        )
        self.cut("1.6")
        self.push("cloud/backend", "v1.6.0-rc.1", git_ref="release/1.6")
        self.push("cloud/backend", "v1.6.0", git_ref="release/1.6")
        self.assertIsNone(refusal())  # cloud past-eos, on-prem never promoted: may go
        self.push(
            "chart/unstract-platform", "v1.5.1", git_ref="release/1.5"
        )  # on-prem chart in its window
        self.assertEqual(
            refusal(),
            "on-prem still supported (stabilized, or late with no GA yet); to retire it inside the window, rerun with force",
        )
        self.assertIsNone(refusal(True))
        self.assertEqual(
            rs.retire_line_refusal(self.state(), "release/9.9"), "no such branch"
        )
        # The newest line retired before any GA (its RCs deleted): the next cut reuses its minor.
        self.cut("1.7")
        tip = self.g("rev-parse", "release/1.7")
        self.g("tag", f"retired/1.7-{tip[:7]}", tip)
        self.g("branch", "-D", "release/1.7")
        self.assertEqual(self.state()["next_minor"], "1.7")
        # Retired after a GA (forced on-prem, say): the minor shipped and is skipped.
        self.g("tag", "v1.7.0", tip)
        self.assertEqual(self.state()["next_minor"], "1.8")

    def pick_of(self, fix):  # a non-empty pick of fix on the checked-out branch
        with open(os.path.join(self.repo, "p.txt"), "a") as f:
            f.write("x\n")
        self.g("add", "p.txt")
        self.g("commit", "-q", "-m", f"fix on main\n\n(cherry picked from commit {fix})")

    def test_rc_version_skips_registry_rcs(self):
        # An artifact pushed by a run whose tag push failed: its RC is never allocated again once the tip moves.
        self.cut("1.5")
        taken = {"v1.5.0-rc.1", "v1.5.0-rc.2", "v1.4.0-rc.9", "v1.5.1-rc.7", "edge"}
        self.assertEqual(rm.rc_version(self.repo, "release/1.5"), "v1.5.0-rc.1")
        self.assertEqual(
            rm.rc_version(self.repo, "release/1.5", taken=taken), "v1.5.0-rc.3"
        )
        # A tip that is already the bot's bump for a pushed RC resumes that run, and so does a fresh bump.
        for n in (2, 3):
            self.chart(
                f"1.5.0-rc.{n}",
                "release/1.5",
                f"release: chart 1.5.0-rc.{n}",
                rm.BOT_EMAIL,
            )
            self.assertEqual(
                rm.rc_version(self.repo, "release/1.5", taken=taken), f"v1.5.0-rc.{n}"
            )
        self.chart(
            "1.5.0-rc.2", "release/1.5", "release: chart 1.5.0-rc.2"
        )  # not the bot: no resume
        self.assertEqual(
            rm.rc_version(self.repo, "release/1.5", taken=taken), "v1.5.0-rc.3"
        )
        self.push("cloud/backend", "v1.5.0-rc.3")
        self.push("on-prem/backend", "v1.5.0-rc.4")
        self.assertEqual(
            self.branch(self.state(), "release/1.5")["next_rc"], "v1.5.0-rc.5"
        )

    def test_reused_minor_skips_its_kept_rc(self):
        # 1.7 abandoned: git RC tag deleted, registry RC kept (package's last version); the re-cut's
        # first RC skips it.
        self.cut("1.6")
        tip = self.cut("1.7")
        self.push("on-prem/backend", "v1.7.0-rc.1")
        self.g("tag", f"retired/1.7-{tip[:7]}", tip)
        self.g("branch", "-D", "release/1.7")
        self.assertEqual(self.state()["next_minor"], "1.7")
        self.cut("1.7")
        self.assertEqual(
            self.branch(self.state(), "release/1.7")["next_rc"], "v1.7.0-rc.2"
        )

    def test_shallow_clone_refused(self):
        clone = os.path.join(self._tmp.name, "shallow")
        self.commit("second")
        rm.git(
            self._tmp.name, "clone", "-q", "--depth", "1", f"file://{self.repo}", clone
        )
        with self.assertRaisesRegex(RuntimeError, "is a shallow clone"):
            rm.git(clone, "log", "-1")
        self.assertNotIn(clone, rm._FULL)

    def test_conflict_markers_git_error(self):
        with open(os.path.join(self.repo, "f.txt"), "w") as f:
            f.write("a\n<<<<<<< ours\nb\n=======\nc\n>>>>>>> theirs\n")
        self.g("add", "f.txt")
        self.g("commit", "-q", "-m", "markers")
        self.assertEqual(rm.conflict_markers(self.repo), ["f.txt"])
        with self.assertRaisesRegex(RuntimeError, r"git grep \(exit 128\)"):
            rm.conflict_markers(self.repo, "no-such-rev")

    def test_reverted_pick_only_on_its_own_branch(self):
        fix = self.commit("fix on main")
        self.cut("1.5")
        self.cut("1.6")
        self.g("checkout", "-q", "release/1.6")
        self.pick_of(fix)
        pick = self.g("rev-parse", "HEAD")
        self.g("checkout", "-q", "main")
        revert = f"Revert pick\n\nThis reverts commit {pick}."
        self.assertEqual(
            rm.reverted_pick(self.repo, self.commit(revert, "release/1.6")), pick
        )
        other = self.commit(
            revert, "release/1.5"
        )  # the pick is on another line, not this one
        self.assertIsNone(rm.reverted_pick(self.repo, other))
        self.assertEqual(rm.classify_commit(self.repo, other), "invalid")
        self.assertIsNone(
            rm.reverted_pick(
                self.repo,
                self.commit(f"Revert\n\nThis reverts commit {fix}.", "release/1.5"),
            )
        )

    def test_forged_pick_trailer_is_invalid(self):
        # A trailer naming a commit that is not on main is not a pick of a main original.
        self.cut("1.5")
        work = self.g("rev-parse", "release/1.5")  # on the line only
        before = work
        forged = self.commit(f"fix\n\n(cherry picked from commit {work})", "release/1.5")
        self.assertEqual(rm.classify_commit(self.repo, forged, main="main"), "invalid")
        self.g("checkout", "-q", "release/1.5")
        self.assertEqual(
            rm.ci_commits(self.repo, "release/1.5", "push", before=before, main="main")[
                0
            ],
            [(forged, "invalid")],
        )

    def test_ci_commits(self):
        fix = self.commit("fix on main")
        self.cut("1.5")  # one invalid commit, `work on 1.5`
        before = self.g("rev-parse", "release/1.5")
        self.g("checkout", "-q", "-b", "head", "release/1.5")
        self.pick_of(fix)
        pick = self.g("rev-parse", "HEAD")
        self.g("commit", "-q", "--allow-empty", "-m", "resolution")
        human = self.g("rev-parse", "HEAD")
        work = self.g("rev-parse", "release/1.5")
        pr = "PR into release/1.5"
        ci = lambda event, **kw: rm.ci_commits(
            self.repo, "release/1.5", event, main="main", **kw
        )
        cases = [
            (
                ("pull_request",),
                {"head_ref": "fix/x"},
                [(pick, "cherry-pick"), (human, "invalid")],
                pr,
            ),
            (
                ("pull_request",),
                {"head_ref": "fix/x", "labelled": True},
                [(pick, "cherry-pick"), (human, "release-branch-only (label)")],
                pr,
            ),
            (
                ("pull_request",),
                {"head_ref": f"backport/1.5/{fix[:7]}"},
                [(pick, "cherry-pick")],
                pr,
            ),
            (
                ("pull_request",),
                {"head_ref": "backport/anything"},
                [(pick, "cherry-pick"), (human, "invalid")],
                pr,
            ),
            (
                ("push",),
                {"before": before, "labelled": True},
                [(pick, "cherry-pick"), (human, "invalid")],
                "push to release/1.5",
            ),
            (("push",), {"before": "0" * 40}, [(work, "invalid")], "release/1.5"),
            (
                ("push",),
                {"before": "f" * 40},
                [(work, "invalid")],
                "release/1.5",
            ),  # a force push: old tip gone
            (("push",), {}, [(work, "invalid")], "release/1.5"),
        ]
        for args, kw, rows, where in cases:
            self.assertEqual(ci(*args, **kw), (rows, where), (args, kw))
        self.g("checkout", "-q", "main")
        other = self.commit("other fix on main")
        self.g("checkout", "-q", "head")
        self.assertEqual(
            ci("pull_request", head_ref=f"backport/1.5/{other[:7]}")[0],
            [(pick, "invalid")],
        )  # not its fix
        self.g("checkout", "-q", "-B", "two", "release/1.5")
        self.commit(
            f"fix on main\n\n(cherry picked from commit {fix})\n(cherry picked from commit {other})"
        )
        self.assertEqual(
            ci("pull_request", head_ref=f"backport/1.5/{fix[:7]}")[0][0][1], "invalid"
        )  # names a second fix
        self.g("checkout", "-q", "head")
        with open(os.path.join(self.repo, "f.txt"), "w") as f:
            f.write(">>>>>>> theirs\n")
        self.g("add", "f.txt")
        self.g("commit", "-q", "-m", "left a marker")
        with self.assertRaisesRegex(ValueError, "conflict markers in f.txt"):
            ci("pull_request", head_ref=f"backport/1.5/{fix[:7]}")
        self.assertEqual(
            len(ci("pull_request", head_ref="fix/x")[0]), 3
        )  # only a backport PR's tree is checked
        self.g("checkout", "-q", "main")

    def test_is_backport(self):
        for ref, want in (
            ("backport/1.5/abcdef0", True),
            ("backport/0.192/1234567", True),
            ("backport/1.5/abcdef01", False),
            ("backport/1.5/ABCDEF0", False),
            ("backport/x", False),
            ("evil/backport/1.5/abcdef0", False),
            ("backport/1.5/abcdef0/x", False),
            ("", False),
        ):
            self.assertEqual(rm.is_backport(ref), want, ref)

    def test_unknown_repo_config(self):
        with self.assertRaisesRegex(
            RuntimeError, "relstate has no config for repo 'nope'"
        ):
            rs.use("nope")
        self.assertEqual(rs.PREFIX, "")  # the loaded config is untouched


class PrFixClass(unittest.TestCase):
    """Lint PR / Backport class rule: labels only; the title is validated but does not route."""

    def test_pr_fix_class(self):
        c = rm.pr_fix_class
        self.assertEqual(c("UN-1 [MISC] x", ["backport/0.187"]), "0.187")
        self.assertEqual(c("UN-1 [FIX] x", ["backport/0.10"]), "0.10")
        self.assertIsNone(c("UN-1 [FIX] x", ["main-only"]))
        self.assertIsNone(c("UN-1 [MISC] x", ["main-only", "bug"]))
        self.assertEqual(c("UN-1 [FEAT] x", ["backport/0.186", "bug"]), "0.186")
        for labels in (
            ["backport/x"],
            ["Backport/0.187"],
            ["backport-0.187"],
            ["backports/0.187"],
            ["backport/0.187.1"],
            ["backport/v0.187"],
            ["fix/typo"],
            ["fix-class/security"],
            ["Fix/security"],
            ["fixclass"],
            ["patch-0.188"],
            ["Patch/0.188"],
            ["patch/x"],
            ["patches/0.188"],
            ["patch_0.188"],
            ["Security-Update"],
            ["security_update"],
            ["security-updates"],
        ):
            with self.assertRaisesRegex(ValueError, "unknown label", msg=labels) as e:
                c("UN-1 [FIX] x", labels)
            self.assertIn(
                "use `patch/X.Y`, `security-update` or `main-only`", str(e.exception)
            )
        # Ordinary labels that only start like one stay unknown-but-harmless.
        for x in ("patch-notes", "security", "security-review"):
            self.assertIsNone(c("UN-1 [FIX] x", ["main-only", x]))
        with self.assertRaisesRegex(
            ValueError, "more than one backport label .*: keep only the oldest"
        ):
            c("UN-1 [FIX] x", ["backport/0.187", "backport/0.186"])
        # Backport's own status labels must not read as a near-miss.
        for x in ("backport-conflict", "backport-merged", "backport-declined"):
            self.assertIsNone(c("UN-1 [FIX] x", ["main-only", x]))

    def test_retired_class_labels_refused(self):
        for old in ("backport/rc", "backport/ga"):
            for labels in ([old], [old, "main-only"], [old, "backport/0.187"]):
                with self.assertRaisesRegex(
                    ValueError, f"`{old}` is no longer used", msg=labels
                ) as e:
                    rm.main_fix_class("UN-1 [FIX] x", labels)
                self.assertNotIn("active:", str(e.exception))
            # A pick or conflict PR into a release line keeps its source PR's old label: inert there.
            c = rm.pr_fix_class
            self.assertIsNone(c("UN-1 [FIX] x", [old, "backport-conflict"]))
            self.assertEqual(c("UN-1 [FIX] x", [old, "backport/0.186"]), "0.186")
        with self.assertRaises(ValueError) as e:
            rm.pr_fix_class("UN-1 [FIX] x", ["backport/rc"], ["0.188", "0.187"])
        self.assertIn("(active: `patch/0.188`, `patch/0.187`)", str(e.exception))

    def test_active_lines_gate_new_labels(self):
        c = rm.pr_fix_class
        active = [
            "0.188",
            "0.187",
            "0.186",
        ]  # the OSS repo's live lines when line labels started
        self.assertEqual(c("UN-1 [FIX] x", ["backport/0.186"], active), "0.186")
        with self.assertRaisesRegex(
            ValueError,
            r"`backport/0.185` names no active release line: use one of `patch/0.188`, `patch/0.187`, "
            r"`patch/0.186`, or `main-only`",
        ):
            c("UN-1 [FIX] x", ["backport/0.185"], active)
        with self.assertRaisesRegex(
            ValueError, r"unknown label.*\(active: `patch/0.188`"
        ):
            c("UN-1 [FIX] x", ["backport/latest"], active)
        # Without active lines (Backport reading a merged PR) a since-retired line still classes.
        self.assertEqual(c("UN-1 [FIX] x", ["backport/0.185"]), "0.185")

    def test_active_lines_from_release_heads(self):
        heads = "\n".join(
            f"refs/heads/release/{n}"
            for n in ("0.186", "v0.148.1001", "0.188", "v0.181.1001", "0.187", "0.2")
        )
        calls = []
        gh = lambda *a: calls.append(a) or heads
        self.assertEqual(rm.active_lines("o/r", gh), ["0.188", "0.187", "0.186", "0.2"])
        self.assertIn("repos/o/r/git/matching-refs/heads/release/", calls[0])
        for out in ("", "refs/heads/release/v0.148.1001"):
            with self.assertRaisesRegex(
                RuntimeError, "no release/X.Y branch found in o/r"
            ):
                rm.active_lines("o/r", lambda *a, out=out: out)

    def test_owes(self):
        self.assertTrue(rm.owes("0.187", "release/0.187"))
        self.assertTrue(rm.owes("0.187", "release/0.188"))
        self.assertTrue(rm.owes("0.9", "release/0.10"))  # numeric, not string, order
        self.assertFalse(rm.owes("0.188", "release/0.187"))
        self.assertFalse(rm.owes(None, "release/0.188"))

    def test_line_label_upkeep(self):
        # Errors as backport.run raises them: gh's stderr only (a real 404 on a missing label).
        missing = "gh api -X (exit 1): gh: Not Found (HTTP 404)"
        labels = {}

        def gh(*a):
            calls.append(a)
            if a[:3] == ("api", "-X", "PATCH"):
                if a[3] not in labels:
                    raise RuntimeError(missing)
                labels[a[3]] = a[-1]
            else:
                labels["repos/o/r/labels/" + a[3][5:].replace("/", "%2F")] = a[-1]
            return ""

        calls = []
        self.assertEqual(
            rm.line_label("o/r", "0.189", gh),
            "label `backport/0.189` created in o/r; label `patch/0.189` created in o/r; "
            "label `security-update` created in o/r",
        )
        self.assertIn("name=security-update", calls[-1])
        self.assertIn("Fix for release/0.189", labels["repos/o/r/labels/patch%2F0.189"])
        self.assertIn("same as patch/0.189", labels["repos/o/r/labels/backport%2F0.189"])
        self.assertIn(
            "only on an explicit ask", labels["repos/o/r/labels/security-update"]
        )
        # Retire keeps both labels; a re-cut of the same minor finds them and makes them active again.
        self.assertEqual(
            rm.line_label("o/r", "0.189", gh, retired="abandoned"),
            "label `backport/0.189` marked retired in o/r; label `patch/0.189` marked retired in o/r",
        )
        for n in ("backport%2F0.189", "patch%2F0.189"):
            self.assertIn("Retired", labels[f"repos/o/r/labels/{n}"])
        self.assertIn(
            "only on an explicit ask", labels["repos/o/r/labels/security-update"]
        )
        self.assertEqual(
            rm.line_label("o/r", "0.189", gh),
            "label `backport/0.189` updated in o/r; label `patch/0.189` updated in o/r; "
            "label `security-update` updated in o/r",
        )
        self.assertIn("Fix for release/0.189", labels["repos/o/r/labels/patch%2F0.189"])
        self.assertEqual(
            rm.line_label("o/r", "0.185", gh, retired="past end of support"),
            "no label `backport/0.185` in o/r to mark retired; no label `patch/0.185` in o/r to mark retired",
        )
        self.assertNotIn("DELETE", [x for c in calls for x in c])

        def denied(*a):
            raise RuntimeError("HTTP 403: Resource not accessible by integration")

        for kw, cmd in (
            ({}, "gh label create 'backport/0.189' -R o/r"),
            ({"retired": "x"}, "gh label edit 'backport/0.189' -R o/r"),
        ):
            with self.assertRaises(RuntimeError) as e:
                rm.line_label("o/r", "0.189", denied, **kw)
            self.assertIn(cmd, str(e.exception))
            self.assertIn("HTTP 403", str(e.exception))

    def test_old_label_names_are_unknown(self):
        for old in ("fix/needs-backport", "fix/security", "fix/critical"):
            for labels in ([old], [old, "backport/0.188"], [old, "main-only"]):
                with self.assertRaisesRegex(ValueError, "unknown label", msg=labels):
                    rm.main_fix_class("UN-1 [FIX] x", labels)

    def test_main_needs_one_routing_label(self):
        c = rm.main_fix_class
        for title in ("UN-1 [FIX] x", "UN-1 [HOT-FIX] x", "UN-1 [MISC] x"):
            for labels in ([], ["bug"]):
                with self.assertRaisesRegex(
                    ValueError,
                    r"no backport label: add `patch/X.Y` \(the oldest release line that needs the fix\), "
                    r"`security-update` or `main-only`",
                ):
                    c(title, labels)
                self.assertIsNone(rm.pr_fix_class(title, labels))
            self.assertIsNone(c(title, ["main-only"]))
            self.assertEqual(c(title, ["backport/0.187"]), "0.187")
        with self.assertRaisesRegex(
            ValueError, "conflicting labels `main-only`, `backport/0.187`: keep one"
        ):
            c("UN-1 [MISC] x", ["main-only", "backport/0.187"])
        with self.assertRaisesRegex(ValueError, "no recognised"):
            c("no prefix", [])  # the title error wins over the missing label

    def test_patch_is_backport(self):
        c = rm.pr_fix_class
        active = ["0.188", "0.187", "0.186"]
        for f in (lambda l: c("UN-1 [FIX] x", l), lambda l: c("UN-1 [FIX] x", l, active)):
            self.assertEqual(f(["patch/0.187"]), "0.187")
            self.assertEqual(
                f(["patch/0.187", "backport/0.187"]), "0.187"
            )  # one line, said twice
        self.assertEqual(rm.main_fix_class("UN-1 [FIX] x", ["patch/0.187"]), "0.187")
        with self.assertRaisesRegex(
            ValueError,
            r"more than one backport label \(`patch/0.186`, `backport/0.187`\)",
        ):
            c("UN-1 [FIX] x", ["backport/0.187", "patch/0.186"])
        with self.assertRaisesRegex(
            ValueError,
            "`patch/0.185` names no active release line: use one of `patch/0.188`",
        ):
            c("UN-1 [FIX] x", ["patch/0.185"], active)
        with self.assertRaisesRegex(
            ValueError, "conflicting labels `main-only`, `patch/0.187`: keep one"
        ):
            c("UN-1 [FIX] x", ["main-only", "patch/0.187"])
        self.assertEqual(
            rm.line_labels(["patch/0.10", "backport/0.9", "bug"]), ["0.9", "0.10"]
        )

    def test_security_update_is_the_oldest_active_line(self):
        c = rm.pr_fix_class
        active = ["0.188", "0.187", "0.186"]  # newest first, as active_lines returns them
        self.assertEqual(c("UN-1 [FIX] x", ["security-update"], active), "0.186")
        self.assertEqual(c("UN-1 [FIX] x", ["security-update"], oldest="0.186"), "0.186")
        # Numeric order, not string order.
        self.assertEqual(c("UN-1 [FIX] x", ["security-update"], ["0.10", "0.9"]), "0.9")
        # A line label beside it would become a second line once the oldest retires, so Lint refuses it.
        with self.assertRaisesRegex(
            ValueError,
            r"`security-update` already reaches every active line: remove `patch/0.186`",
        ):
            c("UN-1 [FIX] x", ["security-update", "patch/0.186"], active)
        # A merged PR that has both still classes while they name the same line.
        self.assertEqual(
            c("UN-1 [FIX] x", ["security-update", "patch/0.186"], oldest="0.186"),
            "0.186",
        )
        # Without the release state it names no line; Backport refuses rather than dropping the fix.
        self.assertIsNone(c("UN-1 [FIX] x", ["security-update"]))
        with self.assertRaisesRegex(
            ValueError, "`security-update` needs the active release lines"
        ):
            rm.main_fix_class("UN-1 [FIX] x", ["security-update"])
        self.assertEqual(
            rm.main_fix_class("UN-1 [FIX] x", ["security-update"], oldest="0.186"),
            "0.186",
        )
        # The error names the labels the developer set, not the line they stand for.
        with self.assertRaisesRegex(
            ValueError,
            r"more than one backport label \(`security-update`, `patch/0.188`\): keep only the oldest",
        ):
            c("UN-1 [FIX] x", ["patch/0.188", "security-update"], oldest="0.186")
        with self.assertRaisesRegex(
            ValueError, "conflicting labels `main-only`, `security-update`: keep one"
        ):
            c("UN-1 [FIX] x", ["main-only", "security-update"], active)
        self.assertIsNone(
            rm.release_only_refusal("main", ["security-update"], "UN-1 [FIX] x")
        )
        self.assertIn(
            "`security-update` is for PRs into main",
            rm.release_only_refusal("release/0.186", ["security-update"]),
        )

    def test_title_type_decides_only_whether_a_label_is_required(self):
        f = rm.release_only_refusal
        for t in ("FIX", "HOT-FIX", "MISC"):
            title = f"UN-1 [{t}] x"
            self.assertIn("no backport label", f("main", [], title), t)
            self.assertIn("no backport label", f("main", ["bug"], title), t)
            for labels in (
                ["main-only"],
                ["patch/0.187"],
                ["backport/0.187"],
                ["security-update"],
            ):
                self.assertIsNone(f("main", labels, title), (t, labels))
        for t in ("FEAT", "GATED-FEAT", "DOCS", "DEPS", "DEV", "WIP"):
            title = f"UN-1 [{t}] x"
            self.assertIsNone(f("main", [], title), t)
            self.assertIsNone(f("main", ["main-only"], title), t)
            self.assertEqual(rm.main_fix_class(title, []), None)
            # A label still routes it: the type never does.
            self.assertEqual(rm.main_fix_class(title, ["patch/0.187"]), "0.187")
        # A revert is judged by the type of the PR it reverts.
        self.assertIn("no backport label", f("main", [], 'Revert "UN-1 [FIX] x"'))
        self.assertIsNone(f("main", [], 'Revert "Revert "UN-1 [FEAT] x""'))
        # A title with no type, or no title at all (an older caller), still needs a label.
        self.assertIn("no backport label", f("main", [], "fix: x"))
        self.assertIn("no backport label", f("main", []))
        # Pick and conflict PRs into a release line need none, whatever the type.
        for t in ("FIX", "MISC", "FEAT"):
            self.assertIsNone(f("release/0.186", [], f"UN-1 [{t}] x"))
            self.assertIsNone(
                f("release/0.186", ["patch/0.186", "backport-conflict"], f"UN-1 [{t}] x")
            )

    def test_a_release_pr_needs_no_routing_label(self):
        f = rm.release_only_refusal
        self.assertIsNone(f("release/0.186", []))
        self.assertIsNone(f("release/0.186", ["bug"]))
        for labels in ([], ["bug"], ["release-branch-only"]):
            self.assertIsNone(rm.pr_fix_class("UN-1 [FIX] x", labels))
        self.assertIn("no backport label", f("main", []))
        self.assertIn("no backport label", f("main", ["bug"]))
        # A retired label passes here so pr_fix_class names it, rather than "no backport label".
        for label in ("main-only", "backport/0.187", "backport/rc", "backport/ga"):
            self.assertIsNone(f("main", [label]), label)

    def test_revert_validates_the_inner_title(self):
        c = rm.pr_fix_class
        nb = ["backport/0.187"]
        self.assertEqual(c('Revert "UN-1 [FIX] x"', nb), "0.187")
        self.assertIsNone(c('Revert "UN-1 [FIX] x"', ["main-only"]))
        self.assertEqual(c('Revert "Revert "UN-1 [FIX] x""', nb), "0.187")
        with self.assertRaisesRegex(ValueError, "no backport label"):
            rm.main_fix_class('Revert "UN-1 [FIX] x"')  # GitHub's revert PR is unlabelled
        for title in ('Revert "fix x"', "Revert UN-1 [FIX] x", 'revert "UN-1 [FIX] x"'):
            with self.assertRaisesRegex(ValueError, "no recognised", msg=title):
                c(title, ["main-only"])
        with self.assertRaisesRegex(ValueError, "no recognised"):
            c("no prefix", ["main-only"])
        # A backport label does not excuse a bad title.
        with self.assertRaisesRegex(ValueError, "no recognised"):
            c("no prefix", nb)
        self.assertIsNone(c("[MISC] x", ["main-only"]))

    def test_ticketless_title_validated(self):
        c = rm.pr_fix_class
        self.assertEqual(c("[HOT-FIX] x", ["backport/0.186"]), "0.186")
        self.assertIsNone(c("[MISC] x", ["main-only"]))
        self.assertEqual(c("[FEAT] x", ["backport/0.188"]), "0.188")
        self.assertIsNone(c('Revert "[FIX] x"', ["main-only"]))
        self.assertIsNone(
            c(" UN-1 [FIX] x", ["main-only"])
        )  # GitHub keeps a typo'd leading space
        # The revert button copies the title, leading space included.
        self.assertIsNone(c('Revert " UN-1 [FIX] x"', ["main-only"]))
        for title in ("[fix] x", "[FIX]x", "UN-1[FIX] x", "un-1 [FIX] x"):
            with self.assertRaisesRegex(ValueError, "no recognised", msg=title):
                c(title, ["main-only"])

    def test_release_only_label_refused_off_release(self):
        f = rm.release_only_refusal
        self.assertIn(
            "for PRs into a release/X.Y branch", f("main", ["release-branch-only"])
        )
        self.assertIsNone(f("release/0.192", ["release-branch-only"]))
        self.assertIsNone(f("main", ["backport/0.186"]))

    def test_main_only_label_refused_on_release(self):
        f = rm.release_only_refusal
        self.assertEqual(
            f("release/0.192", ["main-only"]),
            "label `main-only` is for PRs into main; remove it here",
        )
        self.assertIsNone(f("main", ["main-only"]))
        self.assertIsNone(f("release/0.192", ["backport/0.192"]))

    def test_rbo_key_ticket_else_pr(self):
        self.assertEqual(rm.rbo_key("UN-1 [FIX] x", "45"), "UN-1")
        self.assertEqual(rm.rbo_key("[FIX] x", "45"), "#45")
        self.assertEqual(rm.rbo_key(" UN-1 [FIX] x", "45"), "UN-1")
        self.assertEqual(rm.rbo_key("no prefix", "45"), "#45")
        self.assertEqual(rm.RBO_RE.findall("Release-branch-only: #45"), ["#45"])


class Inputs(unittest.TestCase):
    def test_line(self):
        for v in ("0.186", "release/0.186"):
            self.assertEqual(rm.line(v), "0.186")
        for bad in (
            "",
            "release/",
            "0.186.1",
            "v0.186",
            "release/release/0.186",
            "0.x",
            "refs/heads/release/0.186",
            " 0.186 ",
            "release/0.186\n",
            "\u0660.\u0661",
        ):
            with self.assertRaisesRegex(ValueError, "not a release line X.Y"):
                rm.line(bad)

    def test_vtag(self):
        for v in ("0.186.0-rc.2", "v0.186.0-rc.2", " v0.186.0-rc.2 "):
            self.assertEqual(rm.vtag(v), "v0.186.0-rc.2")
        self.assertEqual(rm.vtag("0.186.1"), "v0.186.1")

    def test_cli(self):
        run = lambda *a: subprocess.run(
            [sys.executable, os.path.join(os.path.dirname(__file__), "relmgr.py"), *a],
            capture_output=True,
            text=True,
        )
        self.assertEqual(run("line", "release/0.186").stdout, "0.186\n")
        self.assertEqual(run("vtag", "0.186.0").stdout, "v0.186.0\n")
        r = run("line", "0.186.0")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(
            r.stderr, "::error::not a release line X.Y (e.g. 0.186): '0.186.0'\n"
        )


class ArtifactRegistry(unittest.TestCase):
    """Known limit: the response shape follows the versions.list (view=FULL) API reference, not a recorded call."""

    REPO = "projects/p/locations/us-central1/repositories/unstract"

    def setUp(self):
        env = {
            "RELSTATE_AR_TOKEN": "t",
            "RELSTATE_AR_CLOUD": self.REPO,
            "RELSTATE_AR_ON_PREM": "projects/p/locations/us-central1/repositories/unstract-on-prem",
        }
        patcher = unittest.mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        for k in ("RELSTATE_AR_CLOUD_RC", "RELSTATE_AR_ON_PREM_RC"):
            os.environ.pop(
                k, None
            )  # a test sets _RC itself; the shell's must not leak in (restored on stop)
        self.urls, self.pages, self.waits = [], {}, []
        urlopen = unittest.mock.patch.object(rs.urllib.request, "urlopen", self.urlopen)
        urlopen.start()
        self.addCleanup(urlopen.stop)
        sleep = unittest.mock.patch.object(rs.time, "sleep", self.waits.append)
        sleep.start()
        self.addCleanup(sleep.stop)

    def urlopen(self, req, timeout):
        self.urls.append(req.full_url)
        self.assertEqual(req.get_header("Authorization"), "Bearer t")
        path, _, query = req.full_url.partition("?")
        key = (path, urllib.parse.parse_qs(query).get("pageToken", [""])[0])
        page = self.pages.get(key, 404)
        if isinstance(page, int):
            raise urllib.error.HTTPError(
                req.full_url, page, "err", {}, io.BytesIO(b"denied")
            )
        return io.BytesIO(json.dumps(page).encode())

    def test_packages_paged_and_unquoted(self):
        url = f"{rs.AR_API}/{self.REPO}/packages"
        self.pages[(url, "")] = {
            "packages": [{"name": f"{self.REPO}/packages/backend"}],
            "nextPageToken": "n",
        }
        self.pages[(url, "n")] = {
            "packages": [{"name": f"{self.REPO}/packages/tools%2Fsidecar"}]
        }
        self.assertEqual(rs._ar_packages(self.REPO), ["backend", "tools/sidecar"])
        with self.assertRaisesRegex(
            RuntimeError, "HTTP 404"
        ):  # a missing repository is no empty one
            rs._ar_packages(self.REPO + "-gone")

    def version(self, package, digest, created, *tags, repo=REPO):
        name = f"{repo}/packages/{package}/versions/sha256:{digest}"
        return {
            "name": name,
            "createTime": created,
            "updateTime": "2030-01-01T00:00:00Z",  # differs from createTime: pushed_at must not read it
            "relatedTags": [
                {"name": f"{repo}/packages/{package}/tags/{t}", "version": name}
                for t in tags
            ],
        }

    def url(self, package, kind="unstract"):
        return f"{rs.AR_API}/projects/p/locations/us-central1/repositories/{kind}/packages/{package}/versions"

    def test_tags_across_pages(self):
        self.pages[(self.url("backend"), "")] = {
            "versions": [
                self.version(
                    "backend",
                    "aa",
                    "2026-10-01T10:00:00.123456789Z",
                    "v0.192.0-rc.1",
                    "v0.192.0",
                )
            ],
            "nextPageToken": "n2",
        }
        self.pages[(self.url("backend"), "n2")] = {
            "versions": [
                self.version("backend", "bb", "2026-09-01T10:00:00Z", "v0.191.0"),
                self.version("backend", "cc", "2026-08-01T10:00:00.5Z"),
            ]
        }
        got = rs.registry_tags("cloud/backend")
        v1 = f"{self.REPO}/packages/backend/versions/sha256:aa"
        self.assertEqual(
            got["v0.192.0-rc.1"],
            {"id": v1, "digest": "sha256:aa", "pushed_at": "2026-10-01T10:00:00Z"},
        )
        self.assertEqual(got["v0.192.0"]["digest"], "sha256:aa")
        self.assertEqual(got["v0.191.0"]["pushed_at"], "2026-09-01T10:00:00Z")
        self.assertEqual(
            set(got), {"v0.192.0-rc.1", "v0.192.0", "v0.191.0"}
        )  # an untagged version adds nothing
        self.assertIn("view=FULL", self.urls[0])

    def test_404_is_empty_only_when_repository_reads(self):
        onprem = "projects/p/locations/us-central1/repositories/unstract-on-prem"
        self.pages[(f"{rs.AR_API}/{onprem}", "")] = {"name": onprem}
        self.assertEqual(rs.registry_tags("on-prem/backend"), {})
        self.assertEqual(
            self.urls[-1], f"{rs.AR_API}/{onprem}"
        )  # its own repository, not cloud's
        self.pages[(f"{rs.AR_API}/{self.REPO}", "")] = {"name": self.REPO}
        self.pages[(f"{rs.AR_API}/{onprem}", "")] = 404
        with self.assertRaisesRegex(
            RuntimeError, f"404 and repository {onprem} not found"
        ):
            rs.registry_tags("on-prem/backend")
        self.pages[(f"{rs.AR_API}/{onprem}", "")] = 403
        with self.assertRaisesRegex(RuntimeError, "HTTP 403: denied"):
            rs.registry_tags("on-prem/backend")

    def test_network_json_and_later_page_errors_raise(self):
        self.pages[(self.url("backend"), "")] = {"versions": [], "nextPageToken": "n2"}
        with self.assertRaisesRegex(RuntimeError, "HTTP 404 on page n2"):
            rs.registry_tags("cloud/backend")
        for err in (  # what urlopen and the body read raise
            urllib.error.URLError("dns"),
            TimeoutError("timed out"),
            rs.http.client.IncompleteRead(b""),
            ConnectionResetError(),
        ):
            with (
                unittest.mock.patch.object(rs.urllib.request, "urlopen", side_effect=err),
                self.assertRaisesRegex(
                    RuntimeError, f"registry read cloud/backend: {type(err).__name__}"
                ),
            ):
                rs.registry_tags("cloud/backend")
        with (
            unittest.mock.patch.object(
                rs.urllib.request, "urlopen", return_value=io.BytesIO(b"<html>")
            ),
            self.assertRaisesRegex(
                RuntimeError, "registry read cloud/backend: JSONDecodeError"
            ),
        ):
            rs.registry_tags("cloud/backend")

    def test_other_http_errors_raise(self):
        self.pages[(self.url("backend"), "")] = 403
        with self.assertRaisesRegex(RuntimeError, "HTTP 403: denied"):
            rs.registry_tags("cloud/backend")
        cut = urllib.error.HTTPError("u", 503, "err", {}, None)
        cut.read = unittest.mock.Mock(side_effect=rs.http.client.IncompleteRead(b""))
        with (
            unittest.mock.patch.object(rs.urllib.request, "urlopen", side_effect=cut),
            self.assertRaisesRegex(
                RuntimeError, "registry read cloud/backend: HTTP 503: IncompleteRead"
            ),
        ):  # the error body itself cut off
            rs.registry_tags("cloud/backend")

    def test_transient_errors_retry(self):
        url = self.url("backend")
        answers = [500, {"versions": []}]
        self.pages[(url, "")] = answers.pop(0)
        real = self.urlopen

        def flaky(req, timeout):
            try:
                return real(req, timeout)
            finally:
                if answers:
                    self.pages[(url, "")] = answers.pop(0)

        with unittest.mock.patch.object(rs.urllib.request, "urlopen", flaky):
            self.assertEqual(rs._ar_get(url, "cloud/backend"), {"versions": []})
        self.assertEqual((len(self.urls), self.waits), (2, [2]))
        for code in (500, 429):
            self.urls = []
            self.waits.clear()
            self.pages[(url, "")] = code
            with self.assertRaisesRegex(
                RuntimeError, f"HTTP {code}: denied \\(after 3 attempts\\)"
            ):
                rs._ar_get(url, "cloud/backend")
            self.assertEqual((len(self.urls), self.waits), (3, [2, 4]))
        err = urllib.error.URLError("dns")
        with (
            unittest.mock.patch.object(
                rs.urllib.request, "urlopen", side_effect=err
            ) as m,
            self.assertRaisesRegex(RuntimeError, "URLError.*after 3 attempts"),
        ):
            rs._ar_get(url, "cloud/backend")
        self.assertEqual(m.call_count, 3)

    def test_client_errors_and_bad_json_do_not_retry(self):
        url = self.url("backend")
        for code in (403, 400):
            self.urls = []
            self.waits.clear()
            self.pages[(url, "")] = code
            with self.assertRaisesRegex(RuntimeError, f"HTTP {code}: denied$"):
                rs._ar_get(url, "cloud/backend")
            self.assertEqual((len(self.urls), self.waits), (1, []))
        self.pages[(url, "")] = 404
        self.assertIsNone(rs._ar_get(url, "cloud/backend"))
        with (
            unittest.mock.patch.object(
                rs.urllib.request, "urlopen", return_value=io.BytesIO(b"<html>")
            ) as m,
            self.assertRaisesRegex(RuntimeError, "JSONDecodeError"),
        ):
            rs._ar_get(url, "cloud/backend")
        self.assertEqual((m.call_count, self.waits), (1, []))

    def test_unset_location_or_token_raises(self):
        os.environ.pop("RELSTATE_AR_CHART", None)
        with self.assertRaisesRegex(RuntimeError, "set RELSTATE_AR_CHART"):
            rs.registry_tags("chart/unstract-platform")
        del os.environ["RELSTATE_AR_TOKEN"]
        with self.assertRaisesRegex(RuntimeError, "set RELSTATE_AR_TOKEN"):
            rs.registry_tags("cloud/backend")
        self.assertEqual(self.urls, [])

    RC = "projects/s/locations/l/repositories/rc"

    def test_42_rc_repository_reads_with_the_stable_one(self):
        rc_url = f"{rs.AR_API}/{self.RC}/packages/backend/versions"
        self.pages[(self.url("backend"), "")] = {
            "versions": [
                self.version("backend", "aa", "2026-10-02T10:00:00Z", "v0.192.0")
            ]
        }
        self.pages[(rc_url, "")] = {
            "versions": [
                self.version(
                    "backend", "aa", "2026-10-01T10:00:00Z", "v0.192.0-rc.1", repo=self.RC
                )
            ]
        }
        self.assertEqual(
            set(rs.registry_tags("cloud/backend")), {"v0.192.0"}
        )  # _RC unset: one repository
        with unittest.mock.patch.dict(os.environ, {"RELSTATE_AR_CLOUD_RC": self.RC}):
            got = rs.registry_tags("cloud/backend")
            self.assertEqual(
                got["v0.192.0-rc.1"]["id"],
                f"{self.RC}/packages/backend/versions/sha256:aa",
            )
            self.assertEqual(
                got["v0.192.0"]["id"], f"{self.REPO}/packages/backend/versions/sha256:aa"
            )
            self.assertEqual(rs.ar_repositories("cloud"), [self.REPO, self.RC])
        with unittest.mock.patch.dict(os.environ, {"RELSTATE_AR_CLOUD_RC": self.REPO}):
            self.assertEqual(
                rs.ar_repositories("cloud"), [self.REPO]
            )  # the same repository is read once

    def test_43_a_tag_at_two_digests_raises(self):
        self.pages[(self.url("backend"), "")] = {
            "versions": [
                self.version("backend", "aa", "2026-10-01T10:00:00Z", "v0.192.0-rc.1")
            ]
        }
        self.pages[(f"{rs.AR_API}/{self.RC}/packages/backend/versions", "")] = {
            "versions": [
                self.version(
                    "backend", "bb", "2026-10-01T10:00:00Z", "v0.192.0-rc.1", repo=self.RC
                )
            ]
        }
        with (
            unittest.mock.patch.dict(os.environ, {"RELSTATE_AR_CLOUD_RC": self.RC}),
            self.assertRaisesRegex(
                RuntimeError,
                "tag v0.192.0-rc.1 is .*sha256:aa \\(pushed .*\\) and .*sha256:bb .*promotes the RC repository",
            ),
        ):
            rs.registry_tags("cloud/backend")

    def test_44_rc_repository_404_is_empty_only_when_it_reads(self):
        self.pages[(self.url("backend"), "")] = {
            "versions": [
                self.version("backend", "aa", "2026-10-01T10:00:00Z", "v0.191.0")
            ]
        }
        with unittest.mock.patch.dict(os.environ, {"RELSTATE_AR_CLOUD_RC": self.RC}):
            with self.assertRaisesRegex(
                RuntimeError, f"404 and repository {self.RC} not found"
            ):
                rs.registry_tags("cloud/backend")  # a wrong _RC never reads as "no RCs"
            self.pages[(f"{rs.AR_API}/{self.RC}", "")] = {"name": self.RC}
            self.assertEqual(set(rs.registry_tags("cloud/backend")), {"v0.191.0"})

    def test_47_a_package_only_in_the_rc_repository(self):
        # a service first built on a release line after the split: stable answers 404 for the package but reads
        self.pages[(f"{rs.AR_API}/{self.REPO}", "")] = {"name": self.REPO}
        self.pages[(f"{rs.AR_API}/{self.RC}/packages/backend/versions", "")] = {
            "versions": [
                self.version(
                    "backend", "aa", "2026-10-01T10:00:00Z", "v0.192.0-rc.1", repo=self.RC
                )
            ]
        }
        with unittest.mock.patch.dict(os.environ, {"RELSTATE_AR_CLOUD_RC": self.RC}):
            self.assertEqual(set(rs.registry_tags("cloud/backend")), {"v0.192.0-rc.1"})

    def test_45_abandon_keeps_the_last_version_per_repository(self):
        stable = f"{self.REPO}/packages/backend/versions/sha256:"
        rc = f"{self.RC}/packages/backend/versions/sha256:"
        reg = {
            "cloud/backend": {
                "v1.9.0-rc.1": {
                    "id": stable + "01",
                    "digest": "sha256:01",
                    "pushed_at": "x",
                },  # before the split
                "v1.5.0": {"id": stable + "02", "digest": "sha256:02", "pushed_at": "x"},
                # rc.1's digest again (a reproducible rebuild): still its own version in the RC repository
                "v1.9.0-rc.2": {"id": rc + "01", "digest": "sha256:01", "pushed_at": "x"},
                "v1.9.0-rc.3": {"id": rc + "04", "digest": "sha256:04", "pushed_at": "x"},
            }
        }
        with tempfile.TemporaryDirectory() as d:
            rm.git(d, "init", "-q", "-b", "main")
            rm.git(
                d,
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@t",
                "commit",
                "-q",
                "--allow-empty",
                "-m",
                "base",
            )
            rm.git(d, "branch", "release/1.9")
            plan = rs.abandon_plan(d, "release/1.9", lambda a: reg.get(a, {}), dict)
        self.assertEqual(
            [v["id"] for v in plan["versions"]["cloud/backend"]],
            [stable + "01", rc + "01"],
        )  # the stable repository keeps v1.5.0; the RC repository keeps its last RC
        self.assertEqual(plan["kept"], ["cloud/backend:v1.9.0-rc.3"])

    def test_46_image_link_names_the_rc_repository(self):
        with unittest.mock.patch.dict(
            os.environ, {"RELSTATE_AR_CLOUD_RC": self.RC, "RELSTATE_AR_CLOUD": self.REPO}
        ):
            self.assertIn(
                "/artifacts/docker/s/l/rc)",
                rm.image_link("cloud", "v1-rc.1"),
            )


class Guards(unittest.TestCase):
    OUTSIDE = (
        "/nonexistent/repo"  # resolves outside the working directory and the temp dirs
    )

    def test_option_free(self):
        self.assertEqual(rm.option_free("release/1.2"), "release/1.2")
        with self.assertRaises(rm.Refused):
            rm.option_free("--upload-pack=x")

    def test_local_path(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(rm.local_path(d), d)
            os.symlink("/usr", os.path.join(d, "out"))
            escape = os.path.join(d, "out", "x")  # a link out of the roots
            with self.assertRaises(rm.Refused):
                rm.local_path(escape)
        for path in (self.OUTSIDE, "-C"):
            with self.subTest(path=path), self.assertRaises(rm.Refused):
                rm.local_path(path)

    def test_local_path_runner_roots(self):
        """GITHUB_WORKSPACE, RUNNER_TEMP and the step summary file count, each outside the other roots."""
        with tempfile.TemporaryDirectory() as d:
            summary = os.path.join(d, "summary", "step.md")
            for key, path in (
                ("GITHUB_WORKSPACE", d),
                ("RUNNER_TEMP", d),
                ("GITHUB_STEP_SUMMARY", summary),
            ):
                env = dict.fromkeys(
                    ("GITHUB_WORKSPACE", "RUNNER_TEMP", "GITHUB_STEP_SUMMARY"), ""
                )
                env[key] = path
                with (
                    self.subTest(key=key),
                    unittest.mock.patch.dict(os.environ, env),
                    unittest.mock.patch.object(
                        rm.os, "getcwd", return_value="/nonexistent/cwd"
                    ),
                    unittest.mock.patch.object(
                        rm.tempfile, "gettempdir", return_value="/nonexistent/tmp"
                    ),
                ):
                    self.assertEqual(rm.local_path(path), path)
                    with self.assertRaises(rm.Refused):
                        rm.local_path(self.OUTSIDE)

    def test_git_refuses_a_repo_outside(self):
        with self.assertRaises(rm.Refused):
            rm.git(self.OUTSIDE, "status")

    def test_main_refuses_an_option_as_rc(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            rs.main(["--repo", self.OUTSIDE, "--rc=-x"], registry=lambda a: {})


class LineEnvironment(unittest.TestCase):
    """Runs in both repos: no workflow file needed."""

    def test_line_env(self):
        self.assertEqual(rs.line_env("release/0.186"), "staging")
        self.assertEqual(rs.line_env("0.187"), "integration")
        self.assertEqual(rs.line_env("release/0.188"), "staging")
        self.assertEqual(rs.line_env("0.189"), "integration")
        self.assertEqual(rs.line_env("release/0.191"), "integration")
        with self.assertRaises(ValueError):
            rs.line_env("release/v0.181.1001")

    def test_cut_refusal(self):
        def refusal(line, *rc):
            return rs.cut_refusal({"backport_targets": {"rc": list(rc)}}, line)

        self.assertIsNone(refusal("0.189"))
        self.assertIsNone(refusal("0.189", "release/0.188"))
        self.assertEqual(
            refusal("0.190", "release/0.188"),
            "its environment staging is held by release/0.188, still in RC",
        )
        self.assertEqual(
            refusal("0.189", "release/0.187"),
            "its environment integration is held by release/0.187, still in RC",
        )
        self.assertEqual(
            refusal("0.190", "release/0.188", "release/0.189"),
            "2 lines already in RC (release/0.188, release/0.189); the cap is 2",
        )


if __name__ == "__main__":
    unittest.main()
