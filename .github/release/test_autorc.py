"""Tests for autorc against real git, with gh faked. Run: python test_autorc.py"""

import datetime as dt
import json
import os
import re
import tempfile
import unittest
from unittest import mock

os.environ["GITHUB_REPOSITORY"] = (
    "Zipstack/unstract-cloud"  # pin relstate to the cloud config
)
import autorc
import relmgr as rm

# CI runs these with the job's own files set: a test reaching main() must not write them.
for _var in ("GITHUB_STEP_SUMMARY", "GITHUB_OUTPUT"):
    os.environ.pop(_var, None)

CLOUD, OSS = "Zipstack/unstract-cloud", autorc.oss.OSS


def git(repo, *a):
    return rm.git(repo, "-c", "user.name=Dev", "-c", "user.email=dev@example.com", *a)


def commit(repo, name):
    with open(os.path.join(repo, name), "w") as f:
        f.write(name)
    git(repo, "add", name)
    git(repo, "commit", "-qm", name)
    return git(repo, "rev-parse", "HEAD")


def dated(when, committer_only=False):
    """Commits made inside get when as their committer date, and as their author date unless committer_only."""
    if when is None:
        return mock.patch.dict(os.environ)
    d = when.strftime("%Y-%m-%dT%H:%M:%S+0000")
    env = {"GIT_COMMITTER_DATE": d} | ({} if committer_only else {"GIT_AUTHOR_DATE": d})
    return mock.patch.dict(os.environ, env)


def take_rc(
    branch="release/0.186",
    targets="on-prem",
    status="completed",
    conclusion="failure",
    created=None,
):
    return (
        autorc.TAKE_RC,
        {
            "status": status,
            "conclusion": conclusion,
            "html_url": f"https://x/take-rc/{targets}",
            "display_title": f"Take RC · {branch} · {targets}",
            "created_at": (created or dt.datetime.now(dt.UTC)).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            ),
        },
    )


def unfinished(wf, title="Take RC · release/0.186 · on-prem", status="in_progress"):
    return (
        wf,
        {
            "status": status,
            "conclusion": None,
            "html_url": f"https://x/{wf}",
            "display_title": title,
            "created_at": "2020-01-01T00:00:00Z",
        },
    )


def target(state, rcs=(), ga=None, promoted=None):
    tag = lambda t: t and {"tag": t}
    return {"state": state, "rcs": list(rcs), "ga": tag(ga), "promoted": tag(promoted)}


def state(onprem="stabilized"):
    return {
        "branches": [
            {
                "branch": "release/0.186",
                "targets": {
                    "cloud": target("past-eos", ["v0.186.1-rc.1"]),
                    "on-prem": target(onprem, ["v0.186.0-rc.1"], "v0.186.0", "v0.186.0"),
                },
            }
        ]
    }


class Repos:
    """A cloud and an OSS repo, each with main and release/0.186 cut and tagged; origin/* refs point at the locals."""

    def __init__(self, test):
        self.dirs = {}
        for slug, tag, pin in (
            (CLOUD, "v0.186.0", 'unstract-platform-version = "ee-v0.186.0"\n'),
            (OSS, "ee-v0.186.0", ""),
        ):
            d = tempfile.TemporaryDirectory()
            test.addCleanup(d.cleanup)
            repo = self.dirs[slug] = d.name
            git(repo, "init", "-q", "-b", "main")
            with open(os.path.join(repo, "pyproject.toml"), "w") as f:
                f.write(pin)
            git(repo, "add", "pyproject.toml")
            git(repo, "commit", "-qm", "cut")
            git(repo, "branch", "release/0.186")
            for t in (tag, f"{tag}-rc.1"):
                git(repo, "tag", t, "release/0.186")
            self.sync(slug)
        self.prs = {CLOUD: [], OSS: []}

    def fix(self, slug, name, security=True, pick=True, merged=None, picked=None):
        """A main fix merged by its own PR, and picked onto the line unless pick is false.

        merged and picked date the main commit and the pick (default: now).
        """
        repo = self.dirs[slug]
        git(repo, "checkout", "-q", "main")
        with dated(merged):
            sha = commit(repo, name)
        n = len(self.prs[slug]) // 2 + 10
        label = rm.SECURITY_UPDATE if security else "bug"
        self.prs[slug] += [
            {"number": n, "mergeCommit": {"oid": sha}, "label": label},
            {"number": n + 100, "mergeCommit": None, "label": label},  # gh lists some so
        ]
        if pick:
            git(repo, "checkout", "-q", "release/0.186")
            with dated(picked, committer_only=True):
                git(repo, "cherry-pick", "-x", sha)
        self.sync(slug)
        return sha, f"{slug}#{n}"

    def decline(self, slug, sha, note="\n\nDeclined: not here"):
        repo = self.dirs[slug]
        git(repo, "checkout", "-q", "release/0.186")
        git(
            repo,
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            f"x\n\n(cherry picked from commit {sha}){note}",
        )
        self.sync(slug)

    def revert_pick(self, slug):
        repo = self.dirs[slug]
        git(repo, "checkout", "-q", "release/0.186")
        git(repo, "revert", "--no-edit", "HEAD")
        self.sync(slug)

    def sync(self, slug):
        repo = self.dirs[slug]
        for b in ("main", "release/0.186"):
            git(repo, "update-ref", f"refs/remotes/origin/{b}", b)


class Run(unittest.TestCase):
    def setUp(self):
        self.repos = Repos(self)
        self.now = dt.datetime.now(dt.UTC)
        self.runs, self.dispatched = [], []
        self.runs_later = None  # runs listed once the first full listing is done
        self.api_calls = 0
        self.conflicts, self.owed = [], []
        cwd = os.getcwd()
        os.chdir(self.repos.dirs[CLOUD])  # autorc reads the cloud clone as "."
        self.addCleanup(os.chdir, cwd)
        for target_, fake in (
            ("gh", self.gh),
            ("open_conflicts", self.fake_conflicts),
            ("onprem_rc_blockers", self.fake_owed),
        ):
            p = mock.patch.object(autorc.bp, target_, fake)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(autorc.inflight.bm, "gh", self.gh)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch("builtins.print")
        p.start()
        self.addCleanup(p.stop)
        self.pins = []  # the OSS pin each gate call read
        self.gate = []  # convgate.gate results, popped per call; empty: 0 (converged)
        p = mock.patch.object(autorc.convgate, "gate", self.fake_gate)
        p.start()
        self.addCleanup(p.stop)

    def fake_gate(self, repo, branch, target, state, promote_ref, oss_repo):
        self.assertEqual(
            (repo, branch, target, oss_repo),
            (".", "release/0.186", "on-prem", self.repos.dirs[OSS]),
        )
        probe = git(".", "rev-parse", f"refs/tags/{promote_ref}")
        tip = git(".", "rev-parse", "origin/release/0.186")
        pin = autorc.oss.pin(".", promote_ref)
        self.pins.append(pin)
        self.assertTrue(git(oss_repo, "tag", "-l", pin))  # the pinned OSS tag exists
        if pin == autorc.oss.pin(".", "origin/release/0.186"):
            self.assertEqual(probe, tip)
        else:  # the probe is the tip with only the pin moved, as Take RC's OSS pin step makes it
            self.assertEqual(git(".", "rev-parse", f"{probe}^"), tip)
            self.assertEqual(
                git(".", "diff", "--name-only", tip, probe), "pyproject.toml"
            )
        r = self.gate.pop(0) if self.gate else 0
        if isinstance(r, Exception):
            raise r
        return r, ["gate detail"], []

    def fake_conflicts(self, lines, annotate):
        self.assertEqual(
            lines, [(CLOUD, "release/0.186", None), (OSS, "release/0.186", None)]
        )
        return list(self.conflicts), None

    def fake_owed(self, sources, branch):
        self.assertEqual(
            [s[:2] for s in sources], [(CLOUD, "."), (OSS, self.repos.dirs[OSS])]
        )
        return list(self.owed), []

    def gh(self, *args, token=None, retry=True):
        if args[:2] == ("pr", "list"):
            flags = dict(zip(args[4::2], args[5::2], strict=False))
            self.assertEqual((flags["--state"], flags["--base"]), ("merged", "main"))
            return json.dumps(
                [p for p in self.repos.prs[args[3]] if p["label"] == flags["--label"]]
            )
        if args[0] == "api":
            self.api_calls += 1
            runs = self.runs
            if self.runs_later is not None and self.api_calls > len(autorc.BUSY) + 1:
                runs = self.runs_later
            url = next(a for a in args if a.startswith("repos/"))
            wf = url.split("/workflows/")[1].split("/")[0]
            rows = [r for w, r in runs if w == wf]
            if m := re.search(r"created=>=([\d-]+)", url):
                rows = [r for r in rows if r["created_at"][:10] >= m[1]]
            if "--paginate" not in args:
                rows = rows[:100]
            return "\n".join(json.dumps(r) for r in rows)
        if args[:2] == ("workflow", "run"):
            self.assertFalse(retry)  # a dispatch is a write
            self.dispatched.append(args)
            return ""
        raise AssertionError(args)

    def run_(self, st=None, now=None, dry_run=False):
        summary, alerts = [], []
        autorc.run(
            st or state(),
            CLOUD,
            self.repos.dirs[OSS],
            now or self.now,
            summary,
            alerts,
            dry_run,
        )
        return summary, alerts

    def late(self):
        return self.now + autorc.bp.CONFLICT_GRACE + dt.timedelta(minutes=5)

    def test_burst_gives_one_dispatch(self):
        _, a = self.repos.fix(CLOUD, "a")
        _, b = self.repos.fix(CLOUD, "b")
        summary, alerts = self.run_()
        self.assertEqual(len(self.dispatched), 1)
        d = self.dispatched[0]
        for want in (
            "take-rc-build.yaml",
            "--ref",
            "main",
            "line=release/0.186",
            "cloud=false",
            "on-prem=true",
            "environment=none",
            f"reason=Auto RC: security fixes {a}, {b}",
        ):
            self.assertIn(want, d)
        self.assertEqual((alerts, len(summary)), ([], 1))
        self.assertIn(f"({a}, {b})", summary[0])

    def test_oss_only_security_fix_dispatches(self):
        _, ref = self.repos.fix(OSS, "o")
        summary, _ = self.run_()
        self.assertEqual(len(self.dispatched), 1)
        self.assertIn(f"({ref})", summary[0])

    def test_dry_run_dispatches_nothing(self):
        self.repos.fix(CLOUD, "a")
        summary, _ = self.run_(dry_run=True)
        self.assertEqual(self.dispatched, [])
        self.assertIn("would dispatch", summary[0])

    def test_nothing_new_is_a_no_op(self):
        self.repos.fix(CLOUD, "a")
        git(
            self.repos.dirs[CLOUD], "tag", "v0.186.1-rc.1", "release/0.186"
        )  # the fix is in this build
        st = state()
        st["branches"][0]["targets"]["on-prem"]["rcs"].append("v0.186.1-rc.1")
        self.runs.append(unfinished("backport.yaml"))
        self.assertEqual(self.run_(st), (["No security fix awaits an on-prem RC."], []))
        self.assertEqual(self.dispatched, [])

    def test_non_security_fix_alone_does_not_dispatch(self):
        self.repos.fix(CLOUD, "a", security=False)
        self.repos.fix(OSS, "o", security=False)
        self.assertEqual(self.run_()[0], ["No security fix awaits an on-prem RC."])
        self.assertEqual(self.dispatched, [])

    def test_unpicked_or_declined_fix_does_not_dispatch(self):
        self.repos.fix(CLOUD, "a", pick=False)
        sha, _ = self.repos.fix(OSS, "o", pick=False)
        self.repos.decline(OSS, sha)
        self.assertEqual(self.run_()[0], ["No security fix awaits an on-prem RC."])

    def test_reverted_or_empty_pick_does_not_dispatch(self):
        sha, _ = self.repos.fix(CLOUD, "a")
        self.repos.revert_pick(CLOUD)
        self.assertEqual(self.run_()[0], ["No security fix awaits an on-prem RC."])
        sha, _ = self.repos.fix(OSS, "o", pick=False)
        self.repos.decline(OSS, sha, note="")  # empty, no Declined: line
        self.assertEqual(self.run_()[0], ["No security fix awaits an on-prem RC."])
        self.assertEqual(self.dispatched, [])

    def test_stabilizing_line_is_excluded(self):
        self.repos.fix(CLOUD, "a")
        self.run_(state("stabilizing"))
        self.assertEqual(self.dispatched, [])

    def test_unfinished_run_skips(self):
        self.repos.fix(CLOUD, "a")
        for wf in autorc.BUSY:
            for status in ("in_progress", "queued"):
                self.runs = [unfinished(wf, status=status)]
                summary, alerts = self.run_()
                self.assertEqual((self.dispatched, alerts), ([], []), wf)
                self.assertIn(f"https://x/{wf}", summary[1])
                _, alerts = self.run_(
                    now=self.late()
                )  # a run that never ends still alerts
                self.assertEqual(len(alerts), 1, wf)
        done = dict(
            unfinished("backport.yaml")[1], status="completed", conclusion="success"
        )
        self.runs = [
            unfinished("retire.yaml", "Retire 0.180 (dry run)"),
            unfinished(
                autorc.TAKE_RC, "Take RC · release/0.187 · on-prem"
            ),  # another line
            ("backport.yaml", done),
        ]
        self.run_()
        self.assertEqual(len(self.dispatched), 1)

    def test_own_backport_run_does_not_hold(self):
        self.repos.fix(CLOUD, "a")
        own = dict(
            unfinished("backport.yaml")[1], html_url="https://x/o/r/actions/runs/7"
        )
        self.runs = [("backport.yaml", own)]
        with mock.patch.dict(os.environ, {"GITHUB_RUN_ID": "7"}):
            self.run_()
        self.assertEqual(len(self.dispatched), 1)
        with mock.patch.dict(os.environ, {"GITHUB_RUN_ID": "70"}):
            self.run_()
        self.assertEqual(len(self.dispatched), 1)

    def test_run_started_during_checks_skips(self):
        self.repos.fix(CLOUD, "a")
        self.runs_later = [unfinished(autorc.TAKE_RC, status="queued")]
        summary, alerts = self.run_()
        self.assertEqual((self.dispatched, alerts), ([], []))
        self.assertIn("  unfinished release runs https://x/take-rc-build.yaml", summary)
        self.api_calls = 0
        self.assertEqual(len(self.run_(now=self.late())[1]), 1)

    def test_failed_dispatch_alerts_and_goes_on(self):
        self.repos.fix(CLOUD, "a")
        st = state()
        st["branches"].append(st["branches"][0])  # the same line twice: a second line
        gh = self.gh
        calls = []

        def flaky(*args, **kw):
            if args[:2] == ("workflow", "run") and not calls:
                calls.append(args)
                raise RuntimeError("gh: 502")
            return gh(*args, **kw)

        with mock.patch.object(autorc.bp, "gh", flaky):
            summary, alerts = self.run_(st)
        self.assertEqual(len(self.dispatched), 1)  # the second line still goes
        self.assertIn("  check or dispatch failed: gh: 502", summary)
        self.assertEqual(len(alerts), 1)

    def test_take_rc_ended_during_checks_skips(self):
        self.repos.fix(CLOUD, "a", picked=self.now - dt.timedelta(hours=1))
        self.runs_later = [take_rc()]  # started and failed while the checks ran
        summary, _ = self.run_()
        self.assertEqual(self.dispatched, [])
        self.assertIn(
            "  on-prem Take RC https://x/take-rc/on-prem (failure) ran after the fix",
            summary,
        )

    def test_take_rc_order_does_not_matter(self):
        picked = self.now - dt.timedelta(hours=2)
        self.repos.fix(CLOUD, "a", picked=picked)
        self.runs = [  # an older run listed first, as the two listings can merge
            take_rc(created=picked - dt.timedelta(hours=1)),
            take_rc(created=self.now - dt.timedelta(minutes=90)),
            take_rc(conclusion="success", created=self.now - dt.timedelta(hours=1)),
        ]
        summary, _ = self.run_()
        self.assertEqual(self.dispatched, [])
        self.assertIn(
            "  on-prem Take RC https://x/take-rc/on-prem (success) ran after the fix",
            summary,
        )

    def test_take_rc_past_100_newer_runs_blocks(self):
        self.repos.fix(CLOUD, "a", picked=self.now - dt.timedelta(hours=2))
        self.runs = [take_rc(targets="cloud") for _ in range(100)]
        self.runs.append(take_rc(created=self.now - dt.timedelta(hours=1)))
        self.run_()
        self.assertEqual(self.dispatched, [])

    def test_gate_reads_the_pin_take_rc_moves_to(self):
        self.repos.fix(
            OSS, "o"
        )  # the OSS line tip has no tag yet: oss.rc would tag a new RC there
        self.run_()
        self.assertEqual(len(self.dispatched), 1)
        self.assertNotEqual(self.pins, ["ee-v0.186.0"])
        oss_repo = self.repos.dirs[OSS]
        self.assertEqual(
            git(oss_repo, "tag", "-l", self.pins[0]), ""
        )  # the probe OSS tag is gone
        self.assertEqual(git(".", "tag", "-l", "autorc-probe"), "")
        self.pins = []
        self.repos.fix(CLOUD, "a")  # no OSS change: the pin stays
        git(oss_repo, "tag", "ee-v0.186.1-rc.1", "origin/release/0.186")
        self.run_()
        self.assertEqual(self.pins, ["ee-v0.186.1-rc.1"])

    def test_take_rc_since_the_fix_blocks(self):
        picked = self.now - dt.timedelta(hours=1)
        self.repos.fix(CLOUD, "a", picked=picked)
        for conclusion in ("failure", "success"):
            self.runs = [take_rc(conclusion=conclusion)]
            summary, alerts = self.run_()
            self.assertEqual((self.dispatched, alerts), ([], []), conclusion)
            self.assertIn(
                f"  on-prem Take RC https://x/take-rc/on-prem ({conclusion}) ran after the fix",
                summary,
            )
        # A newer cloud-only run, or an on-prem run before the pick, does not count.
        self.runs = [
            take_rc(targets="cloud"),
            take_rc(created=picked - dt.timedelta(hours=1)),
        ]
        self.run_()
        self.assertEqual(len(self.dispatched), 1)

    def test_blocked_line_skips_and_alerts_past_grace(self):
        _, ref = self.repos.fix(CLOUD, "a")
        for field, value in (
            ("conflicts", ["Zipstack/unstract#7"]),
            ("owed", ["- owed x"]),
            ("gate", [2, 2]),
        ):
            self.conflicts, self.owed, self.gate = [], [], []
            setattr(self, field, list(value))
            summary, alerts = self.run_()
            self.assertEqual((self.dispatched, alerts), ([], []), field)
            self.assertIn(f"release/0.186: skipped, blocked ({ref})", summary)
            _, alerts = self.run_(now=self.late())
            self.assertEqual(len(alerts), 1, field)
            self.assertIn(ref, alerts[0])
        self.gate = [RuntimeError("no git tag")]  # a check that cannot run alerts at once
        summary, alerts = self.run_()
        self.assertEqual(self.dispatched, [])
        self.assertIn("  convergence gate did not run: no git tag", summary)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(
            git(".", "tag", "-l", "autorc-probe"), ""
        )  # the probe tag is gone

    def test_failed_listing_blocks(self):
        self.repos.fix(CLOUD, "a")

        def down(lines, annotate):
            raise RuntimeError("gh down")

        with (
            mock.patch.object(autorc.bp, "open_conflicts", down),
            mock.patch.object(
                autorc.bp,
                "onprem_rc_blockers",
                lambda s, b: ([], ["Zipstack/unstract: gh down"]),
            ),
        ):
            summary, alerts = self.run_()
        self.assertEqual(self.dispatched, [])
        self.assertIn("  cannot list open backport conflict PRs: gh down", summary)
        self.assertIn("  cannot list owed fixes: Zipstack/unstract: gh down", summary)
        self.assertEqual(len(alerts), 1)  # at once, not after the grace

    def test_grace_runs_from_the_oldest_pick(self):
        self.conflicts = ["Zipstack/unstract#7"]
        week = self.now - dt.timedelta(days=7)
        # Merged on main a week ago, picked an hour ago: the clock starts at the pick.
        self.repos.fix(CLOUD, "a", merged=week, picked=self.now - dt.timedelta(hours=1))
        self.assertEqual(self.run_()[1], [])
        # A second pick does not restart the clock of the first.
        st = state()
        self.repos.fix(CLOUD, "b", picked=self.now)
        late = self.now + autorc.bp.CONFLICT_GRACE - dt.timedelta(minutes=30)
        self.assertEqual(len(self.run_(st, now=late)[1]), 1)

    def test_line_whose_picks_cannot_be_listed_alerts_alone(self):
        self.repos.fix(CLOUD, "a")
        st = state()
        st["branches"].insert(0, dict(st["branches"][0], branch="release/0.187"))
        summary, alerts = self.run_(st)
        self.assertEqual(len(self.dispatched), 1)  # release/0.186 still goes
        self.assertIn("release/0.187: skipped, cannot list its picks", summary)
        self.assertEqual(len(alerts), 1)
        self.assertIn("release/0.187", alerts[0])


class Main(unittest.TestCase):
    def test_alerts_exit_1_as_errors(self):
        for alerts, code in (([], 0), (["x: blocked"], 1)):

            def fake(
                state, slug, oss_repo, now, summary, alerts_, dry_run, alerts=alerts
            ):
                summary.append("s")
                alerts_.extend(alerts)

            with (
                tempfile.NamedTemporaryFile("w", suffix=".json") as f,
                mock.patch.dict(os.environ, {"OSS_REPO": "/x"}),
                mock.patch.object(autorc, "run", fake),
                mock.patch("builtins.print") as out,
            ):
                json.dump(state(), f)
                f.flush()
                self.assertEqual(autorc.main(["--state", f.name]), code)
            printed = [c.args[0] for c in out.call_args_list]
            self.assertEqual(
                [p for p in printed if p.startswith("::error::")],
                [f"::error::{a}" for a in alerts],
            )

    def test_crash_keeps_summary_and_alerts(self):
        def fake(state, slug, oss_repo, now, summary, alerts, dry_run):
            summary.append("s")
            alerts.append("a")
            raise RuntimeError("boom")

        with (
            tempfile.NamedTemporaryFile("w", suffix=".json") as f,
            tempfile.NamedTemporaryFile("r", suffix=".md") as step,
            mock.patch.dict(
                os.environ, {"OSS_REPO": "/x", "GITHUB_STEP_SUMMARY": step.name}
            ),
            mock.patch.object(autorc, "run", fake),
            mock.patch("builtins.print") as out,
        ):
            json.dump(state(), f)
            f.flush()
            with self.assertRaisesRegex(RuntimeError, "boom"):
                autorc.main(["--state", f.name])
            self.assertEqual(step.read(), "### Auto RC\n\n- s\n")
        self.assertEqual([c.args[0] for c in out.call_args_list], ["::error::a", "s"])


class Lines(unittest.TestCase):
    def test_latest_on_prem_build(self):
        st = state()
        self.assertEqual(autorc.lines(st), [("release/0.186", "v0.186.0-rc.1")])
        t = st["branches"][0]["targets"]["on-prem"]
        t["rcs"] = []  # RC versions cleaned up: the stable tag stands for the build
        self.assertEqual(autorc.lines(st), [("release/0.186", "v0.186.0")])
        t["rcs"] = ["v0.186.1-rc.2", "v0.186.1-rc.10"]
        self.assertEqual(autorc.lines(st), [("release/0.186", "v0.186.1-rc.10")])
        del st["branches"][0]["targets"]["on-prem"]
        self.assertEqual(autorc.lines(st), [])


TAKE_RC_YAML = os.path.join(os.path.dirname(__file__), "..", "workflows", autorc.TAKE_RC)


@unittest.skipUnless(os.path.exists(TAKE_RC_YAML), "take-rc-build.yaml is cloud-only")
class RunName(unittest.TestCase):
    def test_take_rc_run_name_matches_what_autorc_reads(self):
        with open(TAKE_RC_YAML) as f:
            name = re.search(r"^run-name: (.*)$", f.read(), re.M).group(1)
        self.assertIn("'" + autorc.inflight.TAKE_RC_TITLE.format("{0}") + "{1}", name)
        self.assertIn("'on-prem'", name)


if __name__ == "__main__":
    unittest.main()
