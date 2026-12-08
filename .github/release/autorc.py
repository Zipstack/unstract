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
  for the line's tip;
- no on-prem Take RC of the line has run since that pick: one that failed waits for a person;
- no Take RC, Backport, Promote or Retire run is unfinished.
A blocked line is skipped; once its oldest such pick waits longer than backport.CONFLICT_GRACE, the line is an alert.
A check that cannot run is an alert at once.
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
    """([(branch, security PR refs, unix time of the oldest pick)] for each line whose latest on-prem build lacks them,
    [(branch, error)] for each line whose picks could not be listed).
    """
    sources = (
        (slug, ".", lambda rc: rc),
        (oss.OSS, oss_repo, lambda rc: oss.pin(".", rc)),
    )
    security = {s: security_prs(s) for s, _, _ in sources}
    out, failed = [], []
    for branch, rc in lines(state):
        found = {}
        try:
            for s, repo, since in sources:
                for sha, t in picks(repo, since(rc), branch).items():
                    if sha in security[s]:
                        found[security[s][sha]] = t
        except RuntimeError as e:
            failed.append((branch, e))
            continue
        if found:
            out.append((branch, sorted(found), min(found.values())))
    return out, failed


def release_runs(slug):
    """{workflow: its latest runs, newest first}."""
    return {
        wf: json.loads(
            bp.gh(
                "api",
                f"repos/{slug}/actions/workflows/{wf}/runs?per_page=100",
                "--jq",
                "[.workflow_runs[] | {status, conclusion, html_url, display_title, created_at}]",
            )
        )
        for wf in BUSY
    }


def busy(runs):
    """Links to unfinished release runs; a Retire dry run writes nothing, so it does not count."""
    return [
        r["html_url"]
        for wf, wf_runs in runs.items()
        for r in wf_runs
        if r["status"] != "completed"
        and not (wf == "retire.yaml" and "(dry run)" in r["display_title"])
    ]


def taken_since(runs, branch, since):
    """The newest on-prem Take RC run of branch created after unix time since, or None."""
    for r in runs[TAKE_RC]:
        title = r["display_title"]
        if title.startswith(f"Take RC · {branch} · ") and "on-prem" in title:
            created = dt.datetime.fromisoformat(r["created_at"].replace("Z", "+00:00"))
            return r if created.timestamp() > since else None
    return None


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
    """(why branch cannot take an on-prem RC now, checks that could not run)."""
    blocks, errors = [], []
    try:
        refs, _ = bp.open_conflicts(
            [(slug, branch, None), (oss.OSS, branch, None)], "notice"
        )
        blocks += [f"open backport conflict PR {r}" for r in refs]
    except RuntimeError as e:
        errors.append(f"cannot list open backport conflict PRs: {e}")
    rows, failed = bp.onprem_rc_blockers(
        [(slug, ".", {}), (oss.OSS, oss_repo, {})], branch
    )
    blocks += rows
    errors += [f"cannot list owed fixes: {f}" for f in failed]
    try:
        if not converges(state, branch, oss_repo):
            blocks.append("convergence gate: MISSING picks (see the run log)")
    except RuntimeError as e:
        errors.append(f"convergence gate did not run: {e}")
    return blocks, errors


def dispatch(slug, branch):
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
        retry=False,  # a dispatch may land although gh failed; the next run checks again
    )


def run(state, slug, oss_repo, now, summary, alerts, dry_run=False):
    """Append to summary and alerts as each line is decided, so a crash keeps what was done."""
    rows, failed = pending(state, slug, oss_repo)
    for branch, e in failed:
        summary.append(f"{branch}: skipped, cannot list its picks")
        alerts.append(f"{branch}: cannot list security fixes picked onto it: {e}")
    if not rows:
        if not failed:
            summary.append("No security fix awaits an on-prem RC.")
        return
    runs = release_runs(slug)
    for branch, prs, oldest in rows:
        fixes = ", ".join(prs)
        errors = []
        if unfinished := busy(runs):
            why = [f"unfinished release runs {', '.join(unfinished)}"]
        elif last := taken_since(runs, branch, oldest):
            why = [
                f"on-prem Take RC {last['html_url']} ({last['conclusion']}) ran after the fix"
            ]
        else:
            why, errors = blockers(state, slug, branch, oss_repo)
        if why or errors:
            summary.append(f"{branch}: skipped, blocked ({fixes})")
            summary.extend(f"  {w}" for w in why + errors)
            waited = now - dt.datetime.fromtimestamp(oldest, dt.UTC)
            if errors or waited > bp.CONFLICT_GRACE:
                alerts.append(
                    f"{branch}: security fixes {fixes} wait for an on-prem RC, blocked: {'; '.join(why + errors)}"
                )
            continue
        if unfinished := busy(
            release_runs(slug)
        ):  # one may have started while the checks ran
            summary.append(
                f"{branch}: skipped, unfinished release runs {', '.join(unfinished)}"
            )
            continue
        if not dry_run:
            dispatch(slug, branch)
        summary.append(
            f"{branch}: {'would dispatch' if dry_run else 'dispatched'} an on-prem Take RC build ({fixes})"
        )


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--state", required=True)
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args(argv)
    with open(rm.local_path(a.state)) as f:
        state = json.load(f)
    summary, alerts = [], []
    try:
        run(
            state,
            os.environ["GITHUB_REPOSITORY"],
            os.environ["OSS_REPO"],
            dt.datetime.now(dt.UTC),
            summary,
            alerts,
            a.dry_run,
        )
    finally:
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
