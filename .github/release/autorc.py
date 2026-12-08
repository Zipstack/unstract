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
- no Take RC of the line, and no Backport, Promote or Retire run, is unfinished.
A blocked line is skipped; once its oldest such pick waits longer than backport.CONFLICT_GRACE, the line is an alert.
A check that cannot run is an alert at once.
"""

import argparse
import datetime as dt
import json
import os
import subprocess
import sys

import backport as bp
import convgate
import oss
import relmgr as rm
import relstate as rs

TAKE_RC = "take-rc-build.yaml"
BUSY = (TAKE_RC, "backport.yaml", "promote.yaml", "retire.yaml")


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
    """{main sha: unix time it was picked} for each fix picked onto origin/branch after since and not declined
    since. The newest commit per original decides, as in rm.trailer_states.
    """
    out = {}
    for c in rm.git(repo, "rev-list", "--reverse", f"{since}..origin/{branch}").split():
        kind = rm.classify_commit(repo, c, main=bp.MAIN)
        if kind not in ("cherry-pick", "declined"):
            continue
        t = int(rm.git(repo, "log", "-1", "--format=%ct", c))
        for o in rm.picked_from(repo, rm.reverted_pick(repo, c, bp.MAIN) or c):
            if kind == "declined":
                out.pop(o, None)
            else:
                out[o] = t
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


def release_runs(slug, since):
    """{workflow: runs, newest first}: the latest 100 of each, enough to see the unfinished ones, and every Take RC
    run created since unix time since (UTC day), for taken_since.
    """

    def get(wf, query, *flags):
        rows = bp.gh(
            "api",
            *flags,
            f"repos/{slug}/actions/workflows/{wf}/runs?{query}",
            "--jq",
            ".workflow_runs[] | {status, conclusion, html_url, display_title, created_at}",
        )
        return [json.loads(r) for r in rows.splitlines() if r.strip()]

    out = {wf: get(wf, "per_page=100") for wf in BUSY}
    day = dt.datetime.fromtimestamp(since, dt.UTC).strftime("%Y-%m-%d")
    seen = {r["html_url"] for r in out[TAKE_RC]}
    out[
        TAKE_RC
    ] += [  # older than every run already listed, so the list stays newest first
        r
        for r in get(TAKE_RC, f"per_page=100&created=>={day}", "--paginate")
        if r["html_url"] not in seen
    ]
    return out


def busy(runs, branch):
    """Links to unfinished release runs that hold branch. Take RC serializes per line, so another line's run does
    not count; a Retire dry run writes nothing, so it does not count either.
    """
    return [
        r["html_url"]
        for wf, wf_runs in runs.items()
        for r in wf_runs
        if r["status"] != "completed"
        and not (wf == "retire.yaml" and "(dry run)" in r["display_title"])
        and not (
            wf == TAKE_RC and not r["display_title"].startswith(f"Take RC · {branch} · ")
        )
    ]


def taken_since(runs, branch, since):
    """The newest on-prem Take RC run of branch created after unix time since, or None."""
    for r in runs[TAKE_RC]:
        title = r["display_title"]
        if title.startswith(f"Take RC · {branch} · ") and "on-prem" in title:
            created = dt.datetime.fromisoformat(r["created_at"].replace("Z", "+00:00"))
            return r if created.timestamp() > since else None
    return None


def _git_in(stdin, *args):
    r = subprocess.run(["git", *args], input=stdin, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(
            f"git {' '.join(args)} (exit {r.returncode}): {r.stderr.strip()}"
        )
    return r.stdout.strip()


def _pinned(branch, pin):
    """The tip of branch, or a local commit on it with its OSS pin moved to pin, as Take RC's OSS pin step makes it."""
    ref = f"origin/{branch}"
    if oss.pin(".", ref) == pin:
        return ref
    text = oss.PIN_RE.sub(
        f'unstract-platform-version = "{pin}"',
        rm.git(".", "show", f"{ref}:pyproject.toml"),
    )
    blob = _git_in(text + "\n", "hash-object", "-w", "--stdin")
    tree = "\n".join(
        f"100644 blob {blob}\tpyproject.toml" if row.endswith("\tpyproject.toml") else row
        for row in rm.git(".", "ls-tree", ref).splitlines()
    )
    return rm.git(
        ".",
        "-c",
        "user.name=autorc",
        "-c",
        "user.email=autorc@localhost",
        "commit-tree",
        _git_in(tree + "\n", "mktree"),
        "-p",
        ref,
        "-m",
        f"probe: pin OSS {pin}",
    )


def converges(state, branch, oss_repo):
    """Take RC's convergence gate for an on-prem RC of branch, read as Take RC reads it after its OSS pin step: at
    local probe tags, with the pin moved to the OSS line tip's tag, or to the RC oss.rc would tag there. Nothing is
    pushed.
    """
    made = []
    try:
        sha = oss.tip(oss_repo, branch)
        if not sha:
            raise RuntimeError(f"OSS {branch} does not exist")
        if not (pin := oss.choose(oss.tags_on(oss_repo, sha, branch))):
            pin = rm.rc_version(oss_repo, f"refs/remotes/origin/{branch}", oss.PREFIX)
            rm.git(oss_repo, "tag", pin, sha)
            made.append((oss_repo, pin))
        rm.git(".", "tag", "-f", "autorc-probe", _pinned(branch, pin))
        made.append((".", "autorc-probe"))
        code, out, _ = convgate.gate(
            ".", branch, "on-prem", state, "autorc-probe", oss_repo=oss_repo
        )
    finally:
        for repo, tag in made:  # a failed cleanup must not hide the gate's result
            rm.git(repo, "tag", "-d", tag, check=False)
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


def held(runs, branch, oldest):
    """Why runs hold branch: an unfinished release run, or an on-prem Take RC since its oldest pick."""
    if unfinished := busy(runs, branch):
        return [f"unfinished release runs {', '.join(unfinished)}"]
    if last := taken_since(runs, branch, oldest):
        return [
            f"on-prem Take RC {last['html_url']} ({last['conclusion']}) ran after the fix"
        ]
    return []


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
    since = min(oldest for _, _, oldest in rows)
    runs = release_runs(slug, since)
    for branch, prs, oldest in rows:
        fixes = ", ".join(prs)
        why, errors = [], []
        try:
            why = held(runs, branch, oldest)
            if not why:
                why, errors = blockers(state, slug, branch, oss_repo)
                if not (
                    why or errors
                ):  # a run may have started, or even ended, while the checks ran
                    why = held(release_runs(slug, since), branch, oldest)
            if not (why or errors or dry_run):
                dispatch(slug, branch)
        except RuntimeError as e:
            errors.append(f"check or dispatch failed: {e}")
        if why or errors:
            summary.append(f"{branch}: skipped, blocked ({fixes})")
            summary.extend(f"  {w}" for w in why + errors)
            waited = now - dt.datetime.fromtimestamp(oldest, dt.UTC)
            if errors or waited > bp.CONFLICT_GRACE:
                alerts.append(
                    f"{branch}: security fixes {fixes} wait for an on-prem RC, blocked: {'; '.join(why + errors)}"
                )
            continue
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
        for line in alerts:
            print(f"::error::{line}")
        print("\n".join(summary))
        if path := os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(path, "a") as f:
                f.write("### Auto RC\n\n" + "".join(f"- {s}\n" for s in summary))
    return 1 if alerts else 0


if __name__ == "__main__":
    sys.exit(main())
