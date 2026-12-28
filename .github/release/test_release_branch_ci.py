"""Tests for release-branch-ci.yaml's "No migration in a release-branch-only PR" step. Run: python test_release_branch_ci.py"""

import os
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")


def step(workflow, name):
    """(the `if:` of the named step, its `run:` script)."""
    with open(os.path.join(ROOT, ".github", "workflows", workflow)) as fh:
        lines = fh.read().split("\n")
    i = lines.index(f"      - name: {name}")
    condition = next(l.strip() for l in lines[i:] if l.strip().startswith("if: "))
    i = next(n for n in range(i, len(lines)) if lines[n].strip() == "run: |")
    indent = len(lines[i]) - len(lines[i].lstrip()) + 2
    body = []
    for line in lines[i + 1 :]:
        if line.strip() and len(line) - len(line.lstrip()) < indent:
            break
        body.append(line[indent:])
    return condition, "\n".join(body)


class ReleaseBranchCiStep(unittest.TestCase):
    """A release-branch-only PR cannot carry a migration: no test tier runs on a release branch."""

    NAME = "No migration in a release-branch-only PR"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = tmp.name
        self.git("init", "-q", "-b", "main")
        self.commit(
            {
                "backend/app/migrations/0001_initial.py": "one\n",
                "backend/app/models.py": "m\n",
            }
        )
        self.git("update-ref", "refs/remotes/origin/release/1.0", "HEAD")
        self.git("checkout", "-q", "-b", "topic")

    def git(self, *args):
        env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        identity = ["-c", "user.name=Dev", "-c", "user.email=dev@example.com"]
        subprocess.run(
            ["git", "-C", self.repo, *identity, *args],
            check=True,
            env=env,
            capture_output=True,
        )

    def commit(self, files, message="change"):
        """files: path -> content, None to delete."""
        for path, content in files.items():
            full = os.path.join(self.repo, path)
            if content is None:
                os.remove(full)
                continue
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w") as fh:
                fh.write(content)
        self.git("add", "--", *files)
        # verbatim keeps a trailing space the default cleanup would strip.
        self.git("commit", "-q", "--cleanup=verbatim", "-m", message)

    def check(self, label="true"):
        _, script = step("release-branch-ci.yaml", self.NAME)
        r = subprocess.run(
            ["bash", "-e", "-c", script],
            cwd=self.repo,
            env={
                **os.environ,
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "BRANCH": "release/1.0",
                "RBO_LABEL": label,
            },
            capture_output=True,
            text=True,
        )
        return r.returncode, r.stdout + r.stderr

    def test_every_pr_runs_the_step_and_reads_the_live_label(self):
        condition, _ = step("release-branch-ci.yaml", self.NAME)
        self.assertEqual(condition, "if: github.event_name == 'pull_request'")
        with open(
            os.path.join(ROOT, ".github", "workflows", "release-branch-ci.yaml")
        ) as fh:
            block = (
                fh.read()
                .split(f"      - name: {self.NAME}\n", 1)[1]
                .split("        run: |", 1)[0]
            )
        self.assertIn("          RBO_LABEL: ${{ steps.labels.outputs.rbo }}\n", block)

    def test_a_trailer_without_the_label_is_checked_too(self):
        """A Release-branch-only trailer counts whatever the labels say, as in relmgr's RBO_RE."""
        mig = {"backend/app/migrations/0002_more.py": "two\n"}
        for name, message, checked in (
            ("trailer", "rbo\n\nRelease-branch-only: UN-1", True),
            ("squash bullet", "rbo\n\n* Release-branch-only: UN-1", True),
            ("no ticket", "rbo\n\nRelease-branch-only: ", False),
            ("not at line start", "rbo\n\nsee Release-branch-only: UN-1", False),
        ):
            with self.subTest(name):
                self.git(
                    "checkout", "-q", "-B", "topic", "refs/remotes/origin/release/1.0"
                )
                self.commit(mig, message)
                # A later commit does not hide the trailer.
                self.git("commit", "-q", "--allow-empty", "-m", "later")
                rc, out = self.check(label="false")
                if checked:
                    self.assertEqual(rc, 1, out)
                    self.assertIn(
                        "cannot add or change a migration (backend/app/migrations/0002_more.py)",
                        out,
                    )
                else:
                    self.assertEqual((rc, out), (0, ""))

    def test_a_pick_beside_a_trailer_keeps_its_migration(self):
        """Each commit is judged, and a pick line wins over the trailer, as relmgr checks PICK_RE first."""
        pick = (
            "fix\n\n(cherry picked from commit 0123456789abcdef0123456789abcdef01234567)"
        )
        self.commit({"backend/app/migrations/0002_picked.py": "picked\n"}, pick)
        self.commit(
            {"backend/app/models.py": "tweak\n"}, "tweak\n\nRelease-branch-only: UN-1"
        )
        self.assertEqual(self.check(label="false"), (0, ""))
        # A commit with both lines is a pick.
        self.commit(
            {"backend/app/migrations/0003_both.py": "x\n"},
            pick + "\nRelease-branch-only: UN-1",
        )
        self.assertEqual(self.check(label="false"), (0, ""))
        # The trailer commit's own migration is still caught, and only it is named.
        self.commit(
            {"backend/app/migrations/0004_rbo.py": "x\n"},
            "rbo\n\nRelease-branch-only: UN-1",
        )
        rc, out = self.check(label="false")
        self.assertEqual(rc, 1, out)
        self.assertIn("migration (backend/app/migrations/0004_rbo.py).", out)
        self.assertTrue(out.rstrip().endswith("backport it as a pick."), out)
        # The label still makes the whole PR release-branch-only.
        rc, out = self.check()
        self.assertEqual(rc, 1, out)
        self.assertIn("0002_picked.py backend/app/migrations/0003_both.py", out)

    def test_only_a_real_pick_line_exempts_a_trailer_commit(self):
        """A pick line is relmgr's PICK_RE: 7 to 40 lowercase hex digits in parentheses; anything else is not a pick."""
        for body in (
            "cherry picked from main",
            "(cherry picked from commit xyz)",
            "(cherry picked from commit 0123ABC)",
            "(cherry picked from commit 012345g)",
            "cherry picked from commit 0123456)",
            "(cherry picked from commit abc1234",
            "(cherry picked from commit 012345)",
            "(cherry picked from commit 0123456789abcdef0123456789abcdef012345678)",
        ):
            with self.subTest(body):
                self.git(
                    "checkout", "-q", "-B", "topic", "refs/remotes/origin/release/1.0"
                )
                self.commit(
                    {"backend/app/migrations/0002_more.py": "two\n"},
                    f"rbo\n\n{body}\nRelease-branch-only: UN-1",
                )
                self.assertEqual(self.check(label="false")[0], 1)
        # The shortest pick line PICK_RE accepts still exempts its commit.
        self.git("checkout", "-q", "-B", "topic", "refs/remotes/origin/release/1.0")
        self.commit(
            {"backend/app/migrations/0002_more.py": "two\n"},
            "fix\n\n(cherry picked from commit 0123456)\nRelease-branch-only: UN-1",
        )
        self.assertEqual(self.check(label="false"), (0, ""))

    def test_a_merge_or_root_commit_with_a_trailer_is_checked(self):
        """diff-tree shows nothing for either without --cc and --root."""
        rbo = "rbo\n\nRelease-branch-only: UN-1"
        # A migration added while resolving a merge.
        self.git("checkout", "-q", "-b", "side", "refs/remotes/origin/release/1.0")
        self.commit({"backend/app/models.py": "side\n"})
        self.git("checkout", "-q", "topic")
        self.git("merge", "-q", "--no-ff", "--no-commit", "side")
        self.commit({"backend/app/migrations/0002_merge.py": "x\n"}, rbo)
        rc, out = self.check(label="false")
        self.assertEqual(rc, 1, out)
        self.assertIn("migration (backend/app/migrations/0002_merge.py).", out)
        # A root commit brought in from an unrelated history.
        self.git("checkout", "-q", "-B", "topic", "refs/remotes/origin/release/1.0")
        self.git("checkout", "-q", "--orphan", "other")
        self.git("rm", "-q", "-r", "--cached", ".")
        self.commit({"backend/other/migrations/0001_root.py": "x\n"}, rbo)
        self.git("checkout", "-q", "-f", "topic")
        self.git("merge", "-q", "--allow-unrelated-histories", "-m", "merge", "other")
        rc, out = self.check(label="false")
        self.assertEqual(rc, 1, out)
        self.assertIn("migration (backend/other/migrations/0001_root.py).", out)

    def test_a_trailer_already_on_the_release_branch_is_not_the_prs(self):
        self.git("checkout", "-q", "-b", "line", "refs/remotes/origin/release/1.0")
        self.commit(
            {"backend/app/migrations/0002_line.py": "x\n"},
            "rbo\n\nRelease-branch-only: UN-1",
        )
        self.git("update-ref", "refs/remotes/origin/release/1.0", "HEAD")
        self.git("checkout", "-q", "-B", "topic", "HEAD")
        self.commit({"backend/app/migrations/0003_picked.py": "picked from main\n"})
        self.assertEqual(self.check(label="false"), (0, ""))

    def test_a_new_an_edited_and_a_deleted_migration_fail(self):
        for label, files in (
            ("new", {"backend/app/migrations/0002_more.py": "two\n"}),
            ("edited", {"backend/app/migrations/0001_initial.py": "one, edited\n"}),
            ("deleted", {"backend/app/migrations/0001_initial.py": None}),
            ("nested app", {"backend/a/b/migrations/0001_initial.py": "x\n"}),
        ):
            with self.subTest(label):
                self.git(
                    "checkout", "-q", "-B", "topic", "refs/remotes/origin/release/1.0"
                )
                self.commit({"backend/app/models.py": "changed\n", **files})
                rc, out = self.check()
                self.assertEqual(rc, 1, out)
                self.assertIn(
                    "::error title=Release branch CI::a release-branch-only change cannot add or change "
                    f"a migration ({next(iter(files))}). Merge it into main, where the migration guard checks "
                    "it, and backport it as a pick. A pick from main that adds or changes a migration cannot "
                    "sit in a labelled PR: open the pick as its own backport PR. A pick and a Release-branch-only "
                    "commit in one PR squash into one commit that relmgr reads as a pick, so keep them apart.",
                    out,
                )

    def test_a_pr_without_a_migration_passes(self):
        self.commit(
            {
                "backend/app/models.py": "changed\n",
                "backend/app/tests/test_migrations.py": "t\n",
            }
        )
        self.assertEqual(self.check(), (0, ""))

    def test_a_migration_that_only_the_release_branch_gained_is_not_the_prs(self):
        self.commit({"backend/app/models.py": "changed\n"})
        self.git("checkout", "-q", "-b", "line", "refs/remotes/origin/release/1.0")
        self.commit({"backend/app/migrations/0002_picked.py": "picked from main\n"})
        self.git("update-ref", "refs/remotes/origin/release/1.0", "HEAD")
        self.git("checkout", "-q", "topic")
        self.assertEqual(self.check(), (0, ""))

    def test_an_unreadable_base_fails_the_step(self):
        self.git("update-ref", "-d", "refs/remotes/origin/release/1.0")
        for label in ("true", "false"):
            with self.subTest(label=label):
                rc, out = self.check(label)
                self.assertNotEqual(rc, 0, out)

    def test_a_base_without_a_merge_base_fails_the_step(self):
        """An unrelated base: with the label, the three-dot diff fails on it."""
        self.git("checkout", "-q", "--orphan", "unrelated")
        self.git("commit", "-q", "--allow-empty", "-m", "unrelated")
        self.git("update-ref", "refs/remotes/origin/release/1.0", "HEAD")
        self.git("checkout", "-q", "topic")
        rc, out = self.check()
        self.assertNotEqual(rc, 0, out)


if __name__ == "__main__":
    unittest.main()
