"""Auto RC: dispatch an on-prem Take RC build for each released line that carries a security fix its latest on-prem
build lacks.

Usage: autorc.py --state state.json [--dry-run]

Run from a full cloud clone with origin/release/* heads, with OSS_REPO a full OSS clone, and GH_TOKEN able to read
both repos and dispatch workflows in GITHUB_REPOSITORY.

A line is taken only when all of these hold:
- its on-prem target is stabilized (lines still in RC take their own RCs);
- a merged main PR labelled `security-update` is picked onto it, or onto the OSS line it pins, after its latest on-prem
  RC or stable tag;
- no backport conflict PR is open, no fix is owed there or on its OSS line, and Take RC's convergence gate passes
  for the line's tip (an older line waits until each newer line promotes the fix);
- no Take RC, Backport, Promote or Retire run is unfinished.
A blocked line is skipped; once its oldest such pick waits longer than backport.CONFLICT_GRACE, the line is an alert.
"""

import argparse
import datetime as dt
import json
import os
import re
import sys

import backport as bp
import convgate
import oss
import relmgr as rm
import relstate as rs

TAKE_RC = "take-rc-build.yaml"
BUSY = (TAKE_RC, "backport.yaml", "promote.yaml", "retire.yaml")
DECLINED_RE = re.compile(r"^Declined:", re.M)


def lines(state):
    """(branch, tag of its latest on-prem build) for each line whose on-prem target is stabilized."""
    out = []
    for b in state["branches"]:
        t = b["targets"].get("on-prem")
        if not t or t["state"] != "stabilized":
            continue
        # An RC sorts above its own stable tag, whose GA commit holds the same code.
        tags = t["rcs"] + [x["tag"] for x in (t["promoted"], t["ga"]) if x]
        if tags:
            out.append((b["branch"], max(tags, key=rs._vkey)))
    return out


def picks(repo, since, branch):
    """{main sha: unix time it was picked} for each pick onto origin/branch after since. A decline is no pick."""
    out = {}
    log = rm.git(
        repo,
        "log",
        "--format=%H %ct",
        "-F",
        "--grep=(cherry picked from commit",
        f"{since}..origin/{branch}",
    )
    for row in log.splitlines():
        c, t = row.split()
        if DECLINED_RE.search(rm.message(repo, c)):
            continue
        for o in rm.picked_from(repo, c):
            out[o] = int(t)
    return out


def security_prs(slug):
    """{merge sha: PR ref} of the main PRs labelled security-update. A failed listing raises."""
    prs = json.loads(
        bp.gh(
            "pr",
            "list",
            "-R",
            slug,
            "--label",
            rm.SECURITY_UPDATE,
            "--state",
            "merged",
            "--base",
            "main",
            "--json",
            "number,mergeCommit",
            "--limit",
            "1000",
        )
    )
    return {
        p["mergeCommit"]["oid"]: f"{slug}#{p['number']}"
        for p in prs
        if p.get("mergeCommit")
    }


def pending(state, slug, oss_repo):
    """(branch, security PR refs, unix time of the oldest pick) for each line whose latest on-prem build lacks them."""
    sources = (
        (slug, ".", lambda rc: rc),
        (oss.OSS, oss_repo, lambda rc: oss.pin(".", rc)),
    )
    security = {s: security_prs(s) for s, _, _ in sources}
    out = []
    for branch, rc in lines(state):
        found = {}
        for s, repo, since in sources:
            for sha, t in picks(repo, since(rc), branch).items():
                if sha in security[s]:
                    found[security[s][sha]] = t
        if found:
            out.append((branch, sorted(found), min(found.values())))
    return out


def busy(slug):
    """Links to unfinished runs of the release workflows; a Retire dry run writes nothing, so it does not count."""
    out = []
    for wf in BUSY:
        runs = json.loads(
            bp.gh(
                "api",
                f"repos/{slug}/actions/workflows/{wf}/runs?per_page=100",
                "--jq",
                '[.workflow_runs[] | select(.status != "completed") | {html_url, display_title}]',
            )
        )
        out += [
            r["html_url"]
            for r in runs
            if not (wf == "retire.yaml" and "(dry run)" in r["display_title"])
        ]
    return out


def converges(state, branch, oss_repo):
    """Take RC's convergence gate for an on-prem RC of branch's tip, read at a local tag as Take RC does."""
    tag = "autorc-probe"
    rm.git(".", "tag", "-f", tag, f"origin/{branch}")
    try:
        code, out, _ = convgate.gate(
            ".", branch, "on-prem", state, tag, oss_repo=oss_repo
        )
    finally:
        rm.git(".", "tag", "-d", tag)
    print("\n".join(out))
    return code == 0


def blockers(state, slug, branch, oss_repo):
    """Why branch cannot take an on-prem RC now. A check that fails blocks too."""
    out = []
    try:
        refs, _ = bp.open_conflicts(
            [(slug, branch, None), (oss.OSS, branch, None)], "notice"
        )
        out += [f"open backport conflict PR {r}" for r in refs]
    except RuntimeError as e:
        out.append(f"cannot list open backport conflict PRs: {e}")
    rows, failed = bp.onprem_rc_blockers(
        [(slug, ".", {}), (oss.OSS, oss_repo, {})], branch
    )
    out += rows + [f"cannot list owed fixes: {f}" for f in failed]
    try:
        if not converges(state, branch, oss_repo):
            out.append("convergence gate: MISSING picks (see the run log)")
    except Exception as e:  # git, registry or GitHub: a block, never a pass
        out.append(f"convergence gate did not run: {type(e).__name__}: {e}")
    return out


def dispatch(slug, branch, prs):
    bp.gh(
        "workflow",
        "run",
        TAKE_RC,
        "-R",
        slug,
        "--ref",
        "main",
        "-f",
        f"line={branch}",
        "-f",
        "cloud=false",
        "-f",
        "on-prem=true",
        "-f",
        "environment=none",
        "-f",
        f"reason=Auto RC for security fixes {', '.join(prs)}",
    )


def run(state, slug, oss_repo, now, dry_run=False):
    """(summary lines, alert lines)."""
    rows = pending(state, slug, oss_repo)
    if not rows:
        return ["No security fix awaits an on-prem RC."], []
    if runs := busy(slug):
        # The next Backport push run checks again.
        return [f"Skipped: unfinished release runs {', '.join(runs)}"], []
    summary, alerts = [], []
    for branch, prs, oldest in rows:
        fixes = ", ".join(prs)
        if why := blockers(state, slug, branch, oss_repo):
            summary.append(f"{branch}: skipped, blocked ({fixes})")
            summary += [f"  {w}" for w in why]
            waited = now - dt.datetime.fromtimestamp(oldest, dt.UTC)
            if waited > bp.CONFLICT_GRACE:
                alerts.append(
                    f"{branch}: security fixes {fixes} wait for an on-prem RC, blocked: {'; '.join(why)}"
                )
            continue
        if not dry_run:
            dispatch(slug, branch, prs)
        summary.append(
            f"{branch}: {'would dispatch' if dry_run else 'dispatched'} an on-prem Take RC build ({fixes})"
        )
    return summary, alerts


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--state", required=True)
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args(argv)
    with open(rm.local_path(a.state)) as f:
        state = json.load(f)
    summary, alerts = run(
        state,
        os.environ["GITHUB_REPOSITORY"],
        os.environ["OSS_REPO"],
        dt.datetime.now(dt.UTC),
        a.dry_run,
    )
    print("\n".join(summary))
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a") as f:
            f.write("### Auto RC\n\n" + "".join(f"- {s}\n" for s in summary))
    if alerts:
        for line in alerts:
            print(f"::error::{line}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
