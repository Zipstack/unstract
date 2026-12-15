"""List the migration files on the newest release branch, with their git blob ids.

``test_migration_compat.py`` reads the list from the file named by
UNSTRACT_MIGRATION_RELEASED. A listed migration is released: not checked, and pinned
to its blob id. CI writes the file; to do the same locally, from the repository root:

    python backend/backend/tests/released_migrations.py --repo . --out released.txt

Unset, the test reads this clone's origin/release/X.Y refs as last fetched.

Zipstack/unstract-cloud adds its own migrations to the same backend and lists both
repositories against its newest line, because the two release branches of a line ship
together. From this repository's root, with the cloud clone at ../cloud:

    python backend/backend/tests/released_migrations.py --repo . --repo ../cloud \\
        --line-of ../cloud --out released.txt

Standard library and git only.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from collections.abc import Iterable
from pathlib import Path

# release/v0.181.1001 and the like are legacy branches, not release lines.
RELEASE = re.compile(r"release/(\d+)\.(\d+)")
# Every module in a migrations package: the migrations, and the helper modules they
# import, which change what a released migration does just the same.
MIGRATION = re.compile(r"^backend/(.+/migrations/(?!__init__\.py$)[^/]+\.py)$")


def git(repo: Path, *args: str) -> str:
    # C locale: local() reads git's "not a git repository", which git translates.
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        env={**os.environ, "LC_ALL": "C", "LANGUAGE": ""},
    )
    if result.returncode:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def network(repo: Path, *args: str) -> str:
    """git against origin, tried three times over 30 seconds, so a brief GitHub error
    is not a failure."""
    for wait in (10, 20, 0):
        try:
            return git(repo, *args)
        except RuntimeError:
            if not wait:
                raise
            time.sleep(wait)
    raise AssertionError("unreachable")


def newest(branches: Iterable[str]) -> str | None:
    """The highest release/X.Y among branch names, or None."""
    lines = [(int(m[1]), int(m[2]), m[0]) for b in branches if (m := RELEASE.fullmatch(b))]
    return max(lines)[2] if lines else None


def listing(repo: Path, ref: str, branch: str) -> list[str]:
    """``<blob id>  <path relative to backend/>`` for each migration module on ref."""
    commit = git(repo, "rev-parse", "--short", f"{ref}^{{commit}}").strip()
    lines = [f"# released-through: {repo} {branch} @ {commit}"]
    tree = git(repo, "ls-tree", "-r", "-z", "--full-tree", ref, "--", "backend")
    for entry in filter(None, tree.split("\0")):
        meta, path = entry.split("\t", 1)
        if match := MIGRATION.match(path):
            lines.append(f"{meta.split()[2]}  {match[1]}")
    return lines


def local(repo: Path) -> list[str] | None:
    """From the newest origin/release/X.Y as this clone last fetched it; None if none."""
    try:
        refs = git(
            repo, "for-each-ref", "--format=%(refname:short)", "refs/remotes/origin/release"
        )
    except RuntimeError as error:
        if "not a git repository" in str(error):
            return None
        raise
    branch = newest(ref.removeprefix("origin/") for ref in refs.split())
    return listing(repo, f"origin/{branch}", branch) if branch else None


def remote_newest(repo: Path) -> str:
    heads = network(repo, "ls-remote", "--heads", "origin", "release/*")
    branch = newest(line.split("\trefs/heads/", 1)[1] for line in heads.splitlines())
    if not branch:
        raise RuntimeError(f"{repo}: origin has no release/X.Y branch")
    return branch


def fetched(repo: Path, branch: str) -> list[str]:
    fetch = ["fetch", "-q", "--no-tags", "origin", branch]
    # --depth in a full clone would cut its history at the fetched commit, and --filter
    # would make it a partial clone. A full clone mostly has the branch already.
    if git(repo, "rev-parse", "--is-shallow-repository").strip() != "true":
        network(repo, *fetch)
    else:
        try:
            git(repo, *fetch, "--depth=1", "--filter=blob:none")
        except RuntimeError:  # a git without partial clone: take the blobs too
            network(repo, *fetch, "--depth=1")
    return listing(repo, "FETCH_HEAD", branch)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--repo", type=Path, action="append", required=True, help="a clone; repeatable"
    )
    parser.add_argument(
        "--line-of", type=Path, help="use this clone's newest release line for every --repo"
    )
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        line = remote_newest(args.line_of) if args.line_of else None
        lines = [
            entry
            for repo in args.repo
            for entry in fetched(repo, line or remote_newest(repo))
        ]
    except RuntimeError as error:
        sys.exit(str(error))
    args.out.write_text("\n".join(lines) + "\n")
    print(*(line for line in lines if line.startswith("#")), sep="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
