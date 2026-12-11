"""Unfinished release runs: a release workflow refuses to write while another that writes the same state runs.

Usage: inflight.py WORKFLOW...   prints the links of the unfinished runs, one per line; exit 1 when a listing fails.
Needs GITHUB_REPOSITORY and GH_TOKEN.
"""

import json
import os
import sys

import backport_merge as bm

TAKE_RC = "take-rc-build.yaml"
# Take RC's run-name starts with this, formatted with the line's branch.
TAKE_RC_TITLE = "Take RC · {} · "


def runs(slug, wf, query="per_page=100", *flags):
    """Runs of workflow wf, newest first. A failed listing raises."""
    rows = bm.gh(
        "api",
        *flags,
        f"repos/{slug}/actions/workflows/{wf}/runs?{query}",
        "--jq",
        ".workflow_runs[] | {status, conclusion, html_url, display_title, created_at}",
    )
    return [json.loads(r) for r in rows.splitlines() if r.strip()]


def holds(wf, run, branch=None):
    """Whether run, of workflow wf, is unfinished and can write. A Retire dry run writes nothing. With branch, another
    line's Take RC does not count: Take RC serializes per line.
    """
    return (
        run["status"] != "completed"
        and not (wf == "retire.yaml" and "(dry run)" in run["display_title"])
        and not (
            branch
            and wf == TAKE_RC
            and not run["display_title"].startswith(TAKE_RC_TITLE.format(branch))
        )
    )


def unfinished(slug, wf):
    """Links to the unfinished runs of wf that can write, from its latest 100."""
    return [r["html_url"] for r in runs(slug, wf) if holds(wf, r)]


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        for wf in argv:
            print("\n".join(unfinished(os.environ["GITHUB_REPOSITORY"], wf)))
    except RuntimeError as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
