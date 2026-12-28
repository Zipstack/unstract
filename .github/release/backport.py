"""Backport: cherry-pick (-x) main fixes onto every release branch that accepts them.

Usage: backport.py --state state.json (--commits SHA|PR[,...] | --rescan) [--lines X.Y[,...]]

--rescan (every push to main): pick every main commit since each target's cut that its label owes there and no
trailer there names, on stabilizing and stabilized lines alike. --commits (dispatch): only these, onto every target
their label covers; --lines narrows which.

Run from a full clone whose `origin` pushes with the bot token, with GH_TOKEN set to the bot token and
RELEASE_BOT_APP_SLUG set to the release App's slug.
Each pick is its own PR from backport/X.Y/<sha7> titled with the main PR's title, so PR-title changelogs list it.
A clean pick is squash-merged in the same run without waiting for checks: the bot bypasses the release ruleset,
and the push run of Release branch CI is the backstop.
A conflict is committed with markers and left open labelled backport-conflict for a person to resolve or close;
the record job (backport_merge.py) records the merge, or the close as a decline.
Targets come only from relstate's backport_targets: --lines narrows them, never adds one.
"""

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import time
import traceback

import backport_merge as bm
import relmgr as rm
import relstate as rs

REPO = "."
MAIN = "origin/main"
BOT_ENV = {"GIT_COMMITTER_NAME": "releases-bot", "GIT_COMMITTER_EMAIL": rm.BOT_EMAIL}
# The daily State run fails on an owed fix on a supported line merged longer ago than this, and on a backport
# conflict PR open longer than CONFLICT_GRACE.
OWED_GRACE = datetime.timedelta(hours=2)
CONFLICT_GRACE = datetime.timedelta(hours=24)
EOF = "EOF_7c1e9b"  # a GITHUB_OUTPUT heredoc delimiter no alert line can equal


def run(*args, check=True, input=None, env=None, retry=True):
    env = {**os.environ, **BOT_ENV, **(env or {})}
    if args[0] == "gh":
        r = bm.run_gh(args[1:], env=env, retry=retry, input=input)
    else:
        r = subprocess.run(args, capture_output=True, text=True, input=input, env=env)
    if check and r.returncode:
        raise RuntimeError(
            f"{' '.join(args[:3])} (exit {r.returncode}): {r.stderr.strip()}"
        )
    return r


def fetch_branch(name, check=True):
    return run(
        "git",
        "fetch",
        "-q",
        "origin",
        f"+refs/heads/{name}:refs/remotes/origin/{name}",
        check=check,
    )


def soft(what, *args):
    """A best-effort command (a comment, a head delete): a failure is a ::warning::, never the run's."""
    r = run(*args, check=False)
    if r.returncode:
        print(f"::warning::{what} failed (exit {r.returncode}): {r.stderr.strip()}")
    return r


def gh(*args, token=None, retry=True):
    return run(
        "gh", *args, env={"GH_TOKEN": token} if token else None, retry=retry
    ).stdout.strip()


def conflict_prs(slug, base=None, token=None):
    """A failed listing raises: it never reads as no PRs."""
    prs = json.loads(
        gh(
            "pr",
            "list",
            "-R",
            slug,
            "--label",
            "backport-conflict",
            "--state",
            "open",
            "--json",
            "number,url,baseRefName,headRefName,createdAt",
            "--limit",
            "200",
            token=token,
        )
    )
    return [p for p in prs if base is None or p["baseRefName"] == base]


def open_conflicts(lines, annotate="warning"):
    """A warning is safe for an open conflict PR: the pick is tracked there, and Promote blocks on it."""
    refs, links = [], []
    for slug, branch, token in lines:
        for p in conflict_prs(slug, branch, token):
            ref = f"{slug}#{p['number']}"
            print(
                f"::{annotate}::Open backport conflict PR {ref} on {branch}: resolve and merge it, or close it to decline"
            )
            refs.append(ref)
            links.append(f"[{ref}]({p['url']}) on `{branch}`")
    return refs, (f"⚠ Open backport conflict PRs: {', '.join(links)}" if links else None)


def resolve(slug, item, prs=None):
    """Merge commit on main for a sha or PR number; a PR's JSON goes into prs, keyed by that sha."""
    item = item.removeprefix("#")  # the summary names PRs as #n
    if item.startswith("-"):
        return None  # never passed to git as an option
    if re.fullmatch(r"\d{1,6}", item):  # a PR number; SHAs are 7+ hex
        pr = json.loads(gh("api", f"repos/{slug}/pulls/{item}"))
        if not pr["merged"]:
            return None
        item = pr["merge_commit_sha"]
    else:
        pr = None
    sha = rm.resolve(REPO, item)
    if not (sha and rm.is_ancestor(REPO, sha, MAIN)):
        return None
    if pr and prs is not None:
        prs[sha] = pr
    return sha


def main_order(repo, shas):
    """Shas oldest first in main's history, duplicates dropped, whatever order the caller gave."""
    return rm.git(repo, "rev-list", "--reverse", "--no-walk=sorted", *shas).split()


def fix_class(slug, sha, token=None):
    """(class, PR ref, PR title) of the PR that merged sha; same rule as Lint PR."""
    out = gh("api", f"repos/{slug}/commits/{sha}/pulls", token=token)
    prs = json.loads(out)
    pr = prs[0] if prs else _subject_pr(slug, sha, token)
    return pr_class(pr, slug, token) if pr else (None, "no PR", None)


def pr_class(pr, slug, token=None):
    """A PR main_fix_class rejects is UNCLASSIFIABLE, keeping its #N; the error goes after its title."""
    try:
        return (
            rm.main_fix_class(
                pr["title"], _labels(pr), _oldest_line(_labels(pr), slug, token)
            ),
            f"#{pr['number']}",
            pr["title"],
        )
    except ValueError as e:
        return UNCLASSIFIABLE, f"#{pr['number']}", f"{pr['title']} ({e})"


def _subject_pr(slug, sha, token=None):
    """The merged PR a squash subject's trailing (#N) names, when GitHub's commit-to-PR index has no entry for sha."""
    commit = json.loads(gh("api", f"repos/{slug}/commits/{sha}", token=token))
    m = re.search(r"\(#(\d+)\)$", commit["commit"]["message"].split("\n", 1)[0])
    if not m:
        return None
    try:
        pr = json.loads(gh("api", f"repos/{slug}/pulls/{m[1]}", token=token))
    except RuntimeError:  # (#N) names an issue, or no longer exists
        return None
    # The subject is only a claim: trust it only for the PR that merged this exact commit.
    if not (pr["merged"] and pr["merge_commit_sha"] == sha):
        return None
    print(
        f"::notice::{sha[:7]}: no PR indexed for the commit; #{m[1]} from its subject merged it"
    )
    return pr


def _labels(pr):
    return [label["name"] for label in pr["labels"]]


_OLDEST = {}


def _oldest_line(labels, slug, token=None):
    """The oldest active line, which `security-update` stands for; read only for a PR carrying it. None when it
    cannot be read, so main_fix_class refuses the PR rather than dropping the fix.
    """
    if rm.SECURITY_UPDATE not in labels:
        return None
    if slug not in _OLDEST:
        try:
            _OLDEST[slug] = rm.active_lines(slug, lambda *a: gh(*a, token=token))[-1]
        except RuntimeError as e:
            print(f"::warning::could not list the active release lines: {e}")
            return None
    return _OLDEST[slug]


def pr_body(sha, src, branch, head, files=(), author=None):
    origin = f"Backport of {src} (`{sha}`) to `{branch}`"
    if not files:
        return f"{origin}. Clean pick; the bot squash-merges it in the same Backport run."
    return (
        (f"@{author}: this pick of your fix needs you.\n\n" if author else "")
        + f"{origin} conflicted. The conflicted tree is committed **with markers** in:\n\n"
        + "".join(f"- `{p}`\n" for p in files)
        + f"\nResolve on this branch (`{head}`): amend the pick commit or push a fix-up commit; the "
        f"first commit's `(cherry picked from commit {sha})` line carries into the squash. Conflict markers "
        "left in any file fail the PR check. Resolve, get one approval and merge, or close the PR to decline (the close comment is the reason)."
    )


def only_listed(targets, listed):
    """An empty listed keeps every target."""
    if not listed:
        return targets, []
    return [b for b in targets if b in listed], [b for b in listed if b not in targets]


def held_line(sha, cls, pr, branch, annotate="warning", slug=None, title=""):
    if cls == UNCLASSIFIABLE:  # a pick would fail: name the error instead
        return (
            f"::{annotate}::{sha[:7]} ({cls}, PR {slug or ''}{pr}, {title}) needed in {branch}: "
            "add a backport label or fix its PR title, or record a decline"
        )
    return f"::{annotate}::{sha[:7]} ({cls}, PR {slug or ''}{pr}) needed in {branch}, not yet picked: dispatch Backport with it"


STALE_DAYS = 5


def link_pr(ref):
    return rm.pr_link(int(ref[1:])) if re.fullmatch(r"#\d+", ref) else ref


def link_sha(sha):
    # Placeholder rows ("-------") have no commit to link.
    return rm.commit_link(sha) if re.fullmatch(r"[0-9a-f]{7,40}", sha) else f"`{sha[:7]}`"


def link_src(sha, pr, repo=None):
    if re.fullmatch(r"#\d+", pr):
        return rm.pr_link(int(pr[1:]), repo)
    return f"{rm.commit_link(sha, 7, repo)} ({pr})"


def link_branch(b):
    return rm.branch_link(b) if b != "-" else b


def dispatch_row(sha, pr, cls, b, res, rel):
    return f"| {link_sha(sha)} | {link_pr(pr)} | {cls} | {link_branch(b)} | {link_result(res)} | {rel} |"


def link_result(res):
    if m := re.fullmatch(r"merged (\w+) \(#(\d+)(, retried)?\)", res):
        return f"merged {rm.commit_link(m[1])} ({rm.pr_link(int(m[2]))}{m[3] or ''})"
    if m := re.fullmatch(r"pr \S+/pull/(\d+)", res):
        return f"pr {rm.pr_link(int(m[1]))}"
    return res


def latest_tag(repo, branch):
    """A stable tag ranks above the RC it was promoted from (same patch). A stable tag sits on Promote's GA commit,
    off the line, so a tag counts when its RC commit is on the line.
    """
    tags = [
        t
        for t in rs.line_tags(repo, branch.split("/", 1)[1])
        if rm.is_ancestor(repo, rm.rc_commit(repo, t, rs.PREFIX), f"origin/{branch}")
    ]
    if not tags:
        return None, None
    m = lambda t: rs.VER_RE.fullmatch(t)
    tag = max(tags, key=lambda t: (int(m(t)[3]), m(t)[4] is None, int(m(t)[4] or 0)))
    return tag, int(rm.git(repo, "rev-list", "--count", f"{tag}..origin/{branch}"))


def next_step(conflicts, tag, unbuilt):
    """The one thing to do next on a line; first match wins."""
    if conflicts:
        return f"resolve {rm.pr_link(conflicts[0])}"
    driver = "cloud " if rs.PREFIX else ""  # OSS lines are built by the cloud workflows
    if unbuilt:
        return f"{driver}Take RC"
    if tag and "-rc." in tag:
        return f"{driver}Promote"
    return "-"


def status_row(branch, state, tag, unbuilt, missing, conflicts):
    if tag is None:
        built = "none"
    else:
        built = f"{rm.tag_link(tag)} · " + (
            f"+{unbuilt} not built" if unbuilt else "all built"
        )
    pending = f"{len(conflicts)} conflict" if conflicts else "-"
    return (
        f"| {rm.branch_link(branch)} | {state} | {built} | {missing} | {pending} | "
        f"{next_step(conflicts, tag, unbuilt)} |"
    )


def this_run(rows):
    """Only what this run did: skipped and invalid rows are left out."""
    out = []
    for sha, pr, _, b, res, _ in rows:
        src = link_pr(pr) if pr.startswith("#") else rm.commit_link(sha)
        to = rm.branch_link(b)
        # finish_open adds ", retried" when it merges a pick PR an earlier run left open.
        if m := re.fullmatch(r"merged (\w+) \(#(\d+)(?:, retried)?\)", res):
            out.append(
                f"- {src} → {to}: merged as {rm.commit_link(m[1])} ({rm.pr_link(int(m[2]))})"
            )
        elif res.startswith("pr "):
            out.append(
                f"- {src} → {to}: conflict, {rm.pr_link(int(res.rsplit('/', 1)[1]))} to resolve"
            )
        elif res.startswith("failed"):
            out.append(f"- {src} → {to}: {res}")
    return out


def stale(days):
    return f"{days} day{'s' if days != 1 else ''}" + (" ⚠" if days >= STALE_DAYS else "")


def pending_block(conflicts):
    if not conflicts:
        return []
    out = [f"<details><summary>Pending ({len(conflicts)})</summary>", ""]
    out += [
        "**Conflict PRs** (resolve and merge, or close with `Declined: <reason>`):",
        "",
    ]
    out += [
        f"- {rm.pr_link(c)} on {rm.branch_link(b)} · open {stale(d)}"
        for c, b, d in conflicts
    ] + [""]
    return out + ["</details>"]


def _commit_arg(sha, pr):
    return pr if re.fullmatch(r"#\d+", pr) else sha[:12]


def push_summary(head, table, done, pending):
    if not done and not pending:
        return [f"{head} · nothing picked, nothing pending"]
    out = [
        f"### {head}",
        "",
        "| line | state | latest tag | missing | pending | next step |",
        "|---|---|---|---|---|---|",
        *table,
        "",
    ]
    out += (
        ["**This run**", "", *done, ""] if done else ["**This run:** nothing picked", ""]
    )
    return out + pending


UNCLASSIFIABLE = (
    "UNCLASSIFIABLE"  # no PR found, or a PR main_fix_class rejects: shown, never dropped
)


def held_filter(commits, classes, trailers, branch):
    """Pure core of held(); trailers may be abbreviated. A class is the label's line X.Y: owed on X.Y and newer."""
    return [
        (s, *classes[s])
        for s in commits
        if (classes[s][0] == UNCLASSIFIABLE or rm.owes(classes[s][0], branch))
        and not any(s.startswith(t) for t in trailers)
    ]


def classes_from_listing(prs, slug):
    out = {}
    for pr in prs:
        if not pr.get("mergeCommit"):
            continue
        out[pr["mergeCommit"]["oid"]] = pr_class(pr, slug)
    return out


def pr_classes(slug, since):
    """Labels are read now, so a label edited after the merge counts.
    A failed listing returns {}: held() then looks each commit up on its own.
    """
    # Known limit: search stops at 1000 results; the rest are looked up per commit.
    try:
        out = gh(
            "pr",
            "list",
            "-R",
            slug,
            "--state",
            "merged",
            "--base",
            "main",
            "--search",
            f"merged:>={since}",
            "--limit",
            "1000",
            "--json",
            "number,title,labels,mergeCommit",
        )
    except RuntimeError as e:  # safe: held() looks each commit up on its own
        print(f"::warning::PR listing failed, classing commit by commit: {e}")
        return {}
    return classes_from_listing(json.loads(out), slug)


def held(slug, repo, branch, cache=None, token=None):
    """Main commits since branch's cut owed to it (or UNCLASSIFIABLE), neither picked nor declined.
    cache is shared across calls, so a commit is looked up on its own at most once per run.
    """
    remote = f"origin/{branch}"
    base = rm.git(repo, "merge-base", MAIN, remote)
    # First parent, no merges: a merge-back's merge and the old release commits it brings in are not main's own. The
    # bot's direct commits (RC Helm bumps) are build-generated, as relmgr.classify_commit classes them.
    out = rm.git(
        repo,
        "log",
        "--reverse",
        "--first-parent",
        "--no-merges",
        "--format=%H %ae",
        f"{base}..origin/main",
    )
    commits = [
        sha
        for sha, email in (row.split(" ", 1) for row in out.splitlines())
        if email.lower() != rm.BOT_EMAIL.lower()
    ]
    classes = {} if cache is None else cache
    looked = 0
    for s in commits:
        if s in classes:
            continue
        looked += 1
        subject = lambda s=s: rm.git(repo, "log", "-1", "--format=%s", s)
        try:
            cls, pr, title = fix_class(slug, s, token=token)
            classes[s] = (
                (UNCLASSIFIABLE, pr, subject()) if pr == "no PR" else (cls, pr, title)
            )
        except ValueError as e:  # no usable PR data
            classes[s] = (UNCLASSIFIABLE, str(e), subject())
    print(
        f"held: {len(commits)} main commit(s) since the cut of {branch}, {looked} fix_class lookup(s)"
    )
    return held_filter(commits, classes, _trailers(repo, base, remote), branch)


def _trailers(repo, base, remote):
    """Main commits the line's pick trailers name. A decline carries the same trailer as a pick, so one grep covers both."""
    return {
        o
        for c in rm.git(
            repo,
            "log",
            "--format=%H",
            "-F",
            "--grep=(cherry picked from commit",
            f"{base}..{remote}",
        ).split()
        for o in rm.picked_from(repo, c)
    }


HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? ", re.M)


def changed_paths(repo, a, b, *opts):
    """Paths a..b changes, read NUL-separated: a diff header quotes some names and ends a spaced one with a tab."""
    out = rm.git(repo, "diff", "-z", "--name-only", "--no-renames", *opts, a, b)
    return [p for p in out.split("\0") if p]


def path_diff(repo, a, b, path, *opts):
    return rm.git(
        repo,
        "--literal-pathspecs",
        "diff",
        "--no-color",
        "--no-renames",
        *opts,
        a,
        b,
        "--",
        path,
    )


def _blamed(repo, sha):
    """Commits behind the lines sha changes or removes, blamed at its parent."""
    out = set()
    for path in changed_paths(repo, f"{sha}^", sha):
        for start, n in HUNK_RE.findall(path_diff(repo, f"{sha}^", sha, path, "-U0")):
            n = 1 if n == "" else int(n)
            if not n:
                continue  # a pure addition
            blame = rm.git(
                repo,
                "blame",
                "--porcelain",
                "-L",
                f"{start},+{n}",
                f"{sha}^",
                "--",
                path,
            )
            out |= set(re.findall(r"^([0-9a-f]{40}) \d+ \d+", blame, re.M))
    return out


def under_backported(repo, branch, classes):
    """Main fixes since branch's cut whose label names a newer line, not picked here, though code they change
    reached branch (before its cut, or by a pick): maybe owed here too.
    """
    remote = f"origin/{branch}"
    base = rm.git(repo, "merge-base", MAIN, remote)
    done = _trailers(repo, base, remote)
    rows = []
    for sha in rm.git(
        repo,
        "log",
        "--first-parent",
        "--no-merges",
        "--format=%H",
        f"{base}..origin/main",
    ).split():
        cls, pr, title = classes.get(sha, (None, None, None))
        if cls in (None, UNCLASSIFIABLE) or rm.owes(cls, branch) or sha in done:
            continue
        if any(
            c in done  # picked_from resolves short SHAs
            or rm.git(
                repo, "merge-base", "--is-ancestor", c, base, check=False
            ).returncode
            == 0
            for c in _blamed(repo, sha)
        ):
            rows.append((sha, cls, pr, title))
    return rows


def search_since(repo, base):
    """The date to pass GitHub's `merged:>=` for PRs merged after base: a day early, since GitHub reads the date
    as UTC and main's commits carry +0530. Callers keep only commits after base, so the margin costs nothing.
    """
    at = datetime.datetime.fromisoformat(rm.git(repo, "log", "-1", "--format=%cI", base))
    return (at - datetime.timedelta(days=1)).date().isoformat()


def backport_head(branch, sha):
    return f"backport/{branch.split('/', 1)[1]}/{sha[:7]}"


def backport_heads():
    """Pick heads on origin: an open pick or conflict PR, or another run's pick in flight."""
    out = rm.git(REPO, "ls-remote", "--heads", "origin", "refs/heads/backport/*")
    return {row.split("\t")[1].removeprefix("refs/heads/") for row in out.splitlines()}


def unsettled(held_by_branch, rows, heads):
    """Owed commits a run leaves in no known state.

    held() already leaves out picked, declined and proven non-fixes; what remains must be on a pick head, or answered
    by a row of this run (a failed row fails the run on its own).
    """
    answered = {(r[0], r[3]) for r in rows}
    return [
        (sha, pr, b, cls)
        for b, owed in held_by_branch.items()
        for sha, cls, pr, _ in owed
        if (sha, b) not in answered and backport_head(b, sha) not in heads
    ]


def unsettled_lines(left, ran):
    """ran: the commits this run has rows for; any other was already owed when it started."""
    out = []
    for sha, pr, b, cls in left:
        do = (
            "fix its PR title or labels and rerun Backport, or record a decline"
            if cls == UNCLASSIFIABLE
            else f"dispatch Backport with commits={sha[:12]} lines={rm.line(b)}, or record a decline"
        )
        why = (
            "was left undone"
            if sha in ran
            else "was needed before this run, not caused by it"
        )
        print(f"::error::{sha[:7]} ({cls}, PR {pr}) is needed in {b} and {why}: {do}")
        before = "" if sha in ran else "needed before this run, not caused by it; "
        out.append(f"- {link_src(sha, pr)} ({cls}) → {rm.branch_link(b)}: {before}{do}")
    return out


def owed_now(slug, targets):
    """held() for every target line after a dispatch, on fresh line tips."""
    scan, _ = rescan_targets(targets, [])
    for b in scan:
        fetch_branch(b)
    cache = _rescan_classes(slug, scan)
    return {b: held(slug, REPO, b, cache=cache) for b in scan}


def overdue(sha, now):
    """Merged past OWED_GRACE: younger, its own push's rescan may still be picking it."""
    return now - rm.ts(rm.git(REPO, "log", "-1", "--format=%cI", sha)) > OWED_GRACE


def state_check(state, others=(), slug=None, now=None):
    """Daily State run: 1 when a pick is overdue, a commit cannot be classed, or a conflict PR is stale."""
    slug = slug or os.environ["GITHUB_REPOSITORY"]
    now = now or datetime.datetime.now(datetime.UTC)
    lines = [
        r["branch"]
        for r in state["branches"]
        if r["state"] in ("stabilizing", "stabilized")
    ]
    errors, bad, stale = [], [], []
    prs = [
        (repo, p) for repo in dict.fromkeys([slug, *others]) for p in conflict_prs(repo)
    ]
    for repo, p in prs:
        if now - rm.ts(p["createdAt"]) > CONFLICT_GRACE:
            stale.append((repo, p))
            errors.append(
                f"{repo}#{p['number']} on {p['baseRefName']}: backport conflict PR open since {p['createdAt']}; "
                "resolve and merge it, or close it to decline"
            )
    in_pr = {p["headRefName"] for repo, p in prs if repo == slug}
    cache = _rescan_classes(slug, lines)
    for b in lines:
        for sha, cls, pr, title in held(slug, REPO, b, cache=cache):
            if cls == UNCLASSIFIABLE:
                bad.append((sha, pr, cls, b, ""))
                errors.append(
                    f"{sha[:7]} ({pr}, {title}) cannot be classed for {b}: fix its PR title or labels, or record a decline"
                )
            elif backport_head(b, sha) in in_pr:
                continue  # the conflict PR's own age decides
            elif overdue(sha, now):
                bad.append((sha, pr, cls, b, ""))
                errors.append(
                    f"{sha[:7]} ({cls}, PR {pr}) needed in {b} and not picked: "
                    f"dispatch Backport with commits={sha[:12]}, or record a decline"
                )
        try:  # information only, so a failure here must not hide the errors above
            rows = under_backported(REPO, b, cache)
        except RuntimeError as e:
            print(f"::warning::cannot check {b} for fixes labelled too narrowly: {e}")
            rows = []
        for sha, cls, pr, title in rows:
            print(
                f"::notice::{sha[:7]} ({pr}, {title}) is labelled patch/{cls}, but code it changes is also on "
                f"{b}: if {b} needs the fix, relabel the PR patch/{rm.line(b)}"
            )
    for e in errors:
        print(f"::error::{e}")
    if errors and os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(state_alert(slug, bad, stale))
    return 1 if errors else 0


def state_alert(slug, bad, stale):
    """GITHUB_OUTPUT lines for the State run's Slack alert: a fix needed, else a stale conflict PR, and what to do next."""
    if bad:
        return pick_alert(bad, len(stale))
    repo, p = stale[0]
    name = f"PR #{p['number']}" if repo == slug else f"{repo}#{p['number']}"
    failed = f"{name} conflicts on {p['baseRefName']} since {p['createdAt'][:10]}"
    if len(stale) > 1:
        failed += f" (+{len(stale) - 1} more)"
    return f"failed={failed}\nnext=merge or close it (skill: release)\n"


def warn_held(slug, repo, branch, annotate="warning", token=None):
    """Fixes owed on a stabilized branch, not yet picked; Promote blocks on them unless forced."""
    rows = held(slug, repo, branch, token=token)
    other = slug if token else None  # a token means another repo: name it
    for s, cls, pr, title in rows:
        print(held_line(s, cls, pr, branch, annotate, other, title))
    return held_note(rows, branch, other)


def onprem_rc_blockers(sources, branch):
    """(lines, failures) for an on-prem RC of a stabilized branch: each fix owed there and not yet picked, in any of
    sources [(slug, repo, gh kwargs)], blocks until picked or declined; so does a commit whose labels cannot tell, and a fix
    main later reverted (decline it).
    """
    out, failed = [], []
    line = rm.line(branch)
    for slug, repo, kw in sources:
        try:
            rows = held(slug, repo, branch, **kw)
        except RuntimeError as e:
            failed.append(f"{slug}: {e}")
            continue
        out += [
            (
                f"- {slug} {s[:7]} ({pr}) {title}: {UNCLASSIFIABLE}, so it may be owed here; fix its PR's labels, "
                f"or decline it on {branch}"
                if cls == UNCLASSIFIABLE
                else f"- {slug}{pr} {title}: pick it with `gh workflow run backport.yaml -R {slug} "
                f"-f commits={_commit_arg(s, pr)} -f lines={line}`, or decline it on {branch}"
            )
            for s, cls, pr, title in rows
        ]
    return out, failed


def held_note(rows, branch, slug=None):
    if not rows:
        return None
    # Backport refuses an unclassifiable commit, so it stays out of the suggested pick.
    pick = [r for r in rows if r[1] != UNCLASSIFIABLE]
    bad = [r for r in rows if r[1] == UNCLASSIFIABLE]
    note = f"⚠ Owed, not yet picked on {f'{slug} ' if slug else ''}{rm.branch_link(branch, slug)} (Promote blocks unless forced): "
    if pick:
        commits = ",".join(_commit_arg(s, pr) for s, _, pr, _ in pick)
        note += (
            ", ".join(f"{link_src(s, pr, slug)} {cls}" for s, cls, pr, _ in pick)
            + f". Pick with `gh workflow run backport.yaml{f' -R {slug}' if slug else ''} -f commits={commits} "
            f"-f lines={rm.line(branch)}`"
        )
    if bad:
        note += (" " if pick else "") + (
            f"{UNCLASSIFIABLE}, add a backport label or fix its PR title, or record a decline: "
            + ", ".join(f"{link_src(s, pr, slug)} {title}" for s, _, pr, title in bad)
        )
    return note


def _owed_cell(slug, branch, cache):
    """Owed main fixes on branch as Backport `commits`. A gh or git failure on one line must not fail the State run."""
    try:
        rows = held(slug, REPO, branch, cache=cache)
    # Safe as a warning: State's check step repeats the lookup and fails the run.
    except RuntimeError as e:
        print(f"::warning::{branch}: owed list unavailable: {e}")
        return "list unavailable (see the run log)"
    commits = " ".join(
        _commit_arg(s, pr) for s, cls, pr, _ in rows if cls != UNCLASSIFIABLE
    )
    left = sum(cls == UNCLASSIFIABLE for _, cls, *_ in rows)
    return (f"`{commits}`" if commits else "none") + (
        f" ({left} unclassifiable left out)" if left else ""
    )


def missed_picks(state, others=(), slug=None):
    """Release state: per supported (stabilizing or stabilized) line, main fixes Backport has not landed there and open
    conflict PRs on it here and in others, so a miss shows before QA tests the RC rather than at Promote's gate.
    """
    slug = slug or os.environ["GITHUB_REPOSITORY"]
    out = [
        "**Missed picks on supported lines**: main fixes since the line's cut, neither picked nor declined, and open "
        "backport conflict PRs. Paste the commits into Backport `commits`.",
        "",
    ]
    branches = [
        r["branch"]
        for r in state["branches"]
        if r["state"] in ("stabilizing", "stabilized")
    ]
    if not branches:
        return "\n".join(out + ["no supported line"])
    cut = lambda b: rm.git(
        REPO, "log", "-1", "--format=%cs", rm.git(REPO, "merge-base", MAIN, f"origin/{b}")
    )
    try:
        cache = pr_classes(slug, min(map(cut, branches)))
    except RuntimeError as e:  # held() then looks each commit up on its own
        print(f"::warning::cut date unavailable: {e}")
        cache = {}
    for branch in branches:
        try:
            prs = [
                rm.pr_link(p["number"], repo)
                for repo in dict.fromkeys([slug, *others])
                for p in conflict_prs(repo, branch)
            ]
            conflicts = ", ".join(prs) or "none"
        # Never reads as no PRs; State's check step lists them again and fails.
        except RuntimeError as e:
            print(f"::warning::{branch}: conflict PR listing failed: {e}")
            conflicts = "unavailable (see the run log)"
        out.append(
            f"- {rm.branch_link(branch)}: owed {_owed_cell(slug, branch, cache)}; conflict PRs {conflicts}"
        )
    return "\n".join(out)


def rescan_targets(targets, listed):
    """Every supported line; held() decides which fixes each is owed by their labels."""
    return only_listed([t["branch"] for t in targets["ga"]], listed)


def rescan_plan(held_by_branch):
    plan, unclassifiable = [], []
    for b, rows in held_by_branch.items():
        for sha, cls, pr, title in rows:
            if cls == UNCLASSIFIABLE:
                unclassifiable.append((sha, b, pr, title))
            else:
                plan.append((b, sha, cls, pr, title))
    return plan, unclassifiable


_PICKED = []  # every row pick_row made this run, so a later failure still alerts on it


def pick_row(slug, sha, b, cls, pr, title):
    """A failure never stalls the other branches."""
    try:
        rel = rm.relevance(
            REPO, sha, f"origin/{b}"
        )  # advisory only: never skips the pick
    except Exception as e:
        rel = f"unknown ({type(e).__name__}: {(str(e).splitlines() or [''])[0]})"
        rel = rel.replace("|", r"\|")
        print(f"::warning::{sha[:7]} relevance on {b}: {rel}")
    try:
        outcome, detail = pick(slug, sha, b, title, pr)
    except Exception as e:
        traceback.print_exc()
        run("git", "cherry-pick", "--abort", check=False)
        outcome, detail = "failed", f"{type(e).__name__}: {e}"
    print(f"{sha[:7]} {cls} {b}: {outcome} {detail}")
    row = (
        sha,
        pr,
        cls,
        b,
        f"{outcome}{':' if outcome in ('skipped', 'failed') else ''} {detail}",
        rel,
    )
    _PICKED.append(row)
    return row


def _rescan_classes(slug, scan):
    cuts = [rm.git(REPO, "merge-base", MAIN, f"origin/{b}") for b in scan]
    oldest = min(
        (rm.git(REPO, "log", "-1", "--format=%cI", c) for c in cuts), default=None
    )
    # A day's margin for clock and merge-time skew.
    since = (
        (datetime.datetime.fromisoformat(oldest) - datetime.timedelta(days=1)).date()
        if oldest
        else None
    )
    return pr_classes(slug, since.isoformat()) if since else {}


def _rescan_missing(scan, rows, held_by_branch):
    missing = {}
    for b in scan:
        results = [r[4] for r in rows if r[3] == b]
        picked = sum(res.startswith("merged") for res in results)
        pending = sum(
            res.startswith("pr ") or "pending" in res for res in results
        )  # conflict PR, or merge held
        missing[b] = len(held_by_branch[b]) - picked
        print(
            f"rescan {b}: {len(held_by_branch[b])} missing, {picked} picked, {pending} pending"
        )
    return missing


def rescan(slug, targets, listed):
    scan, others = rescan_targets(targets, listed)
    rows = []
    for b in others:
        print(f"::error::{b} is not a target: nothing picked there")
        rows.append(("-" * 7, "-", "-", b, "failed: not a target", "-"))
    classes = _rescan_classes(slug, scan)
    listed_n = len(classes)
    held_by_branch = {b: held(slug, REPO, b, cache=classes) for b in scan}
    print(f"rescan: {listed_n} PRs listed, {len(classes) - listed_n} fallback lookup(s)")
    plan, unclassifiable = rescan_plan(held_by_branch)
    # Fails every push until the commit is picked or declined: a skip here is never seen.
    for sha, b, pr, title in unclassifiable:
        print(f"::error::{sha[:7]} ({pr}, {title}) cannot be classed for {b}: not picked")
        rows.append((sha, pr, UNCLASSIFIABLE, b, "failed: unclassifiable", "-"))
    for b, sha, cls, pr, title in plan:
        rows.append(pick_row(slug, sha, b, cls, pr, title))
    return rows, _rescan_missing(scan, rows, held_by_branch), held_by_branch


PUSH_WAITS = (5, 20)  # seconds before the 2nd and 3rd push attempt
PICK_TIMEOUT = 30 * 60  # = the pick job's timeout-minutes in backport.yaml


def run_url():
    e = os.environ
    return (
        f"{e['GITHUB_SERVER_URL']}/{e['GITHUB_REPOSITORY']}/actions/runs/{e['GITHUB_RUN_ID']}"
        if e.get("GITHUB_RUN_ID")
        else None
    )


def push_head(slug, sha, branch, head, src, sleep=time.sleep):
    """A final rejection comments on the source PR (Actions only); a pick another run landed meanwhile is
    skipped, not failed.
    """
    first = None
    for wait in (*PUSH_WAITS, None):
        r = run("git", "push", "-q", "origin", f"HEAD:refs/heads/{head}", check=False)
        if r.returncode == 0:
            return None
        lines = (r.stderr.strip() or r.stdout.strip()).splitlines() or [
            f"exit {r.returncode}"
        ]
        # git prints "To <remote>" first; the "! [remote rejected] ..." or "error:" line names the cause
        first = first or next(
            (
                l.strip()
                for l in lines
                if l.lstrip().startswith(("!", "error:", "fatal:"))
            ),
            lines[0],
        )
        if wait is not None:
            sleep(wait)
    fetch_branch(branch, check=False)
    # The run that won the head landed it.
    if rm.is_converged(REPO, sha, f"origin/{branch}", main=MAIN):
        return (
            "skipped",
            f"already on branch (push of {head} rejected: another run landed the pick)",
        )
    url = run_url()
    # convgate.missing_message matches this first line on the source PR: keep the two in step.
    sentence = (
        f"Backport to {branch} failed: push of {head} rejected (run {url or 'outside Actions'}). "
        f"Rerun Backport for {sha[:7]} on {branch}."
    )
    print(f"::error::{sentence}")
    # Not de-duplicated: a push rejected on every run comments on every run (convgate reads only the newest).
    if url and re.fullmatch(r"#\d+", src):
        soft(
            f"comment on {src}",
            "gh",
            "pr",
            "comment",
            src[1:],
            "-R",
            slug,
            "--body",
            f"{sentence}\n\n`{first}`",
        )
    return "failed", f"push of {head} rejected {len(PUSH_WAITS) + 1} times: {first}"


# The block pick() adds to a conflict pick's message.
CONFLICTS_RE = re.compile(r"^Conflicts:\n\t", re.M)


def fix_labels(slug, src):
    """Lint PR classes a pick PR by its line label too. `security-update` is refused off main, so it is not copied."""
    if not re.fullmatch(r"#\d+", src):
        return []
    names = gh("api", f"repos/{slug}/pulls/{src[1:]}", "--jq", ".labels[].name").split(
        "\n"
    )
    return [x for x in names if rm.LINE_LABEL_RE.fullmatch(x)]


_AUTHORS = {}


def fix_author(slug, src):
    """(login, is_bot, merger) of the fix PR, else None; merger is "" when unmerged or a bot.

    Cached per run so the PR and the alert agree.
    """
    if not re.fullmatch(r"#\d+", src):
        return None
    if (slug, src) in _AUTHORS:
        return _AUTHORS[slug, src]
    try:
        out = gh(
            "api",
            f"repos/{slug}/pulls/{src[1:]}",
            "--jq",
            '[.user.login, .user.type, .merged_by.login // "", .merged_by.type // ""] | join(" ")',
        )
    except RuntimeError as e:
        print(f"::warning::author of {src}: {str(e).splitlines()[0]}")
        out = ""
    login, kind, merger, merger_kind = (out.split(" ") + [""] * 4)[:4]
    merger = merger if merger_kind == "User" else ""
    _AUTHORS[slug, src] = (login, kind == "Bot", merger) if login else None
    return _AUTHORS[slug, src]


def by_line(who, slack_ids):
    """' by ...' for a fix_author result; never mentions a bot.

    The author by Slack ID when mapped, else the merger when mapped, else the plain login.
    """
    if not who:
        return ""
    if not who[1] and slack_ids.get(who[0]):
        return f" by <@{slack_ids[who[0]]}>"
    if slack_ids.get(who[2]):
        return f" by @{who[0]}, merged by <@{slack_ids[who[2]]}>"
    return f" by @{who[0]}"


def commit_by(slug, title, author, slack_ids):
    """by_line for a main commit, via the (#N) its squash title ends in; else the plain author."""
    m = re.search(r"\(#(\d+)\)\s*$", title)
    who = fix_author(slug, f"#{m[1]}") if m else None
    # Slack reads <, > and & as markup; a GitHub login never has them, a commit author name may.
    plain = author.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return by_line(who, slack_ids) or (f" by @{plain}" if author else "")


def conflict_alert(slug, rows, slack_ids):
    """One Slack line per conflict PR this run opened.

    Mentions the fix's author by Slack ID when mapped, else whoever merged it when mapped; never a bot.
    """
    out = []
    for _, src, _, b, res, _ in rows:
        if not res.startswith("pr "):
            continue
        url = res[3:]
        by = by_line(fix_author(slug, src), slack_ids).removeprefix(" by ")
        text = f"⚠️ Backport: {src} conflicts on {b} · resolve <{url}|PR #{url.rsplit('/', 1)[1]}> (skill: release)"
        out.append(f"{text} · {by}" if by else text)
    return "\n".join(out)


def pick_alert(bad, more=0):
    """GITHUB_OUTPUT lines for the Slack alert: the first fix a run failed or left undone, and what to do next.

    bad: (sha, PR, class, branch, result) rows, result empty for a fix left undone; more: other problems to count.
    """
    sha, pr, cls, b, res = bad[0]
    failed = f"{pr if pr.startswith('#') else sha[:7]} " + (
        f"needed in {b}" if b != "-" else "failed"
    )
    if "not a target" in res:
        failed = f"{b} is not a target"
    if len(bad) - 1 + more:
        failed += f" (+{len(bad) - 1 + more} more)"
    # A dispatch fails these the same way again.
    if cls in (UNCLASSIFIABLE, "error") or b == "-":
        nxt = "fix its PR title or labels, or record a decline (skill: label-pr)"
    elif "older than" in res:
        nxt = f"relabel {pr} patch/{rm.line(b)} (skill: label-pr)"
    elif "not a target" in res:
        nxt = f"drop {rm.line(b)} from lines"
    else:
        nxt = f"dispatch Backport with commits={sha[:12]} lines={rm.line(b)}, or record a decline (skill: release)"
    return f"failed={failed}\nnext={nxt}\n"


def slack_ids():
    """RELEASE_SLACK_IDS: a JSON object of GitHub login to Slack user ID; unset on the public repo."""
    try:
        ids = json.loads(os.environ.get("RELEASE_SLACK_IDS") or "{}")
    except ValueError as e:
        print(
            f"::warning::RELEASE_SLACK_IDS is not JSON ({e}); Slack alerts name GitHub logins"
        )
        return {}
    if not isinstance(ids, dict):
        print(
            "::warning::RELEASE_SLACK_IDS is not a JSON object; Slack alerts name GitHub logins"
        )
        return {}
    return ids


def _closed_pr(slug, branch, head):
    prs = json.loads(
        gh(
            "pr",
            "list",
            "-R",
            slug,
            "--head",
            head,
            "--base",
            branch,
            "--state",
            "closed",
            "--json",
            "number,state",
        )
    )
    return next((p["number"] for p in prs if p["state"] == "CLOSED"), None)


def _no_open_pr(slug, branch, head):
    fetch_branch(head)
    age = time.time() - int(rm.git(REPO, "log", "-1", "--format=%ct", f"origin/{head}"))
    if age < PICK_TIMEOUT:
        return (
            "skipped",
            f"head {head} is {int(age // 60)} min old with no open PR: another run is picking it",
        )
    # A head with no commit past the base: reopening its PR only parks it as a conflict PR with nothing to merge.
    empty = rm.git(REPO, "rev-list", "--count", f"origin/{branch}..origin/{head}") == "0"
    # A closed PR whose head still holds a pick: its decline was not recorded, and deleting the head re-picks it.
    if not empty and (n := _closed_pr(slug, branch, head)):
        return (
            "failed",
            f"head {head} exists and its PR #{n} is closed, but no decline is recorded on {branch}: "
            f"re-run the Backport record job for #{n}, then rerun",
        )
    if empty:
        return "failed", f"head {head} exists with no open PR: delete it, then rerun"
    # No PR open or closed: a create whose failure outlasted the lookup. Deleting lets the next run pick it again.
    deleted = not soft(
        f"delete of {head}",
        "gh",
        "api",
        "-X",
        "DELETE",
        f"repos/{slug}/git/refs/heads/{head}",
    ).returncode
    return (
        "failed",
        f"head {head} had no PR: deleted it, so the next Backport run picks the fix again"
        if deleted
        else f"head {head} has no PR and its delete failed: delete it, then rerun",
    )


def finish_open(slug, branch, head):
    """Squash only an open bot PR whose single commit carries the head's pick trailer; any other PR fails or waits.
    Known limits: only the trailer is checked, not the content; age is the head tip's commit time.
    """
    pending = "skipped", f"conflict PR pending on `{head}`"
    prs = json.loads(
        gh(
            "pr",
            "list",
            "-R",
            slug,
            "--head",
            head,
            "--base",
            branch,
            "--state",
            "open",
            "--json",
            "number,headRefOid,labels,author",
        )
    )
    if not prs:  # a live run opens its PR after pushing the head
        return _no_open_pr(slug, branch, head)
    if len(prs) != 1:
        return pending
    pr, remote = prs[0], f"origin/{branch}"
    # The squash bypasses the release ruleset: only the bot's own PR may go through it.
    if why := bm.bot_refusal(pr):
        return "failed", f"{why}: not merged"
    if any(x["name"].startswith("backport-") for x in pr["labels"]):
        return pending
    fetch_branch(head)
    # A person's commit on the bot's unlabelled PR (say a fixup after a failed squash): no conflict PR lists it.
    if (n := rm.git(REPO, "rev-list", "--count", f"{remote}..{pr['headRefOid']}")) != "1":
        return (
            "failed",
            f"#{pr['number']} has {n} commits, not the one pick: not merged; "
            + (
                f"its head has no pick on {branch}: delete {head} (this closes #{pr['number']}), and the next "
                "Backport run treats the fix as not picked"
                if n == "0"
                else "label it backport-conflict, then merge it, or close it to decline"
            ),
        )
    msg = rm.message(REPO, pr["headRefOid"])
    if not rm.pick_trailer(head, msg):
        return (
            "failed",
            f"#{pr['number']}: its commit lacks the pick trailer {head} names: not merged",
        )
    if rm.conflict_markers(REPO, pr["headRefOid"]) or CONFLICTS_RE.search(msg):
        return "failed", (
            f"#{pr['number']} is a conflict pick without the backport-conflict label: label it "
            "backport-conflict, then resolve and merge it, or close it to decline"
        )
    try:
        if not bm.squash(slug, pr, squash_message(pr["headRefOid"])):
            return "failed", f"#{pr['number']} merge pending check"
    except RuntimeError as e:
        return "failed", f"#{pr['number']} merge retry: {str(e).splitlines()[0]}"
    return _land(slug, branch, head, pr["number"], retried=True)


def squash_message(sha):
    """The pick's message with a Co-authored-by trailer for its author, since the bot authors the squash.
    Known limit: blame still shows the bot. Rebase merges, which keep the author, are disabled on the repos and in the
    release ruleset, and the merge API takes no author.
    """
    msg = rm.message(REPO, sha)
    author = rm.git(REPO, "log", "-1", "--format=%an <%ae>", sha)
    if "[bot]" in author or f"Co-authored-by: {author}" in msg:
        return msg
    # GitHub reads co-authors from the final trailer block only, so join one that already names a co-author.
    msg = msg.rstrip()
    joined = re.search(r"(?mi)^Co-authored-by: ", msg.rsplit("\n\n", 1)[-1])
    sep = "\n" if joined else "\n\n"
    return f"{msg}{sep}Co-authored-by: {author}"


def _land(slug, branch, head, n, retried=False):
    """Refetch branch after the squash: later picks stack on it."""
    soft(
        f"delete of {head}",
        "gh",
        "api",
        "-X",
        "DELETE",
        f"repos/{slug}/git/refs/heads/{head}",
    )
    fetch_branch(branch)
    short = rm.git(REPO, "rev-parse", "--short=7", f"origin/{branch}")
    return "merged", f"{short} (#{n}{', retried' if retried else ''})"


def _open_pr(slug, branch, head, body, *opts, sleep=time.sleep):
    """A create GitHub failed transiently may have opened the PR: look before retrying. Still none after the retries:
    keep the head. Deleting it would close a PR the listing has not shown yet, and record() would take that close as a
    decline; the next run's _no_open_pr deletes the head once it is past PICK_TIMEOUT and has no PR.
    """
    for n in range(bm.GH_TRIES):
        try:
            return gh(
                "pr",
                "create",
                "-R",
                slug,
                "--base",
                branch,
                "--head",
                head,
                *opts,
                "--body",
                body,
                retry=False,
            )
        except RuntimeError as e:
            if not bm.transient(str(e)):
                raise
            if url := gh(
                "pr",
                "list",
                "-R",
                slug,
                "--head",
                head,
                "--base",
                branch,
                "--state",
                "open",
                "--json",
                "url",
                "--jq",
                ".[0].url // empty",
            ):
                return url
            if n == bm.GH_TRIES - 1:
                raise
            wait = bm.gh_wait(n, str(e))
            print(f"{str(e).splitlines()[0]}; PR create retried in {wait} s")
            sleep(wait)


def _land_clean(slug, sha, branch, title, src, head, labels):
    pick_sha = rm.git(REPO, "rev-parse", "HEAD")
    if failed := push_head(slug, sha, branch, head, src):
        return failed
    url = _open_pr(
        slug, branch, head, pr_body(sha, src, branch, head), "--title", title, *labels
    )
    n = int(url.rsplit("/", 1)[1])
    # False: a required check is pending; PR and head stay for the next run.
    if not bm.squash(
        slug, {"number": n, "headRefOid": pick_sha}, squash_message(pick_sha)
    ):
        return "failed", f"{url} opened, merge pending check"
    return _land(slug, branch, head, n)


def pick(slug, sha, branch, title, src):
    remote = f"origin/{branch}"
    # Fresh tip: an overlapping run may have merged this pick after this run fetched.
    fetch_branch(branch)
    if rm.is_converged(REPO, sha, remote, main=MAIN):
        return "skipped", "already on branch"
    head = backport_head(branch, sha)
    # Known limit: an ls-remote error reads as "no head"; the push then fails.
    ls = run("git", "ls-remote", "--exit-code", "--heads", "origin", head, check=False)
    if ls.returncode == 0:
        return finish_open(slug, branch, head)
    labels = [x for name in fix_labels(slug, src) for x in ("--label", name)]
    run("git", "checkout", "-q", "--detach", remote)
    r = run("git", "cherry-pick", "-x", sha, check=False)
    if r.returncode == 0:
        return _land_clean(slug, sha, branch, title, src, head, labels)
    # -z keeps paths with spaces or non-ASCII intact (rm.git's strip may trim a leading space; display only).
    files = [
        f
        for f in rm.git(REPO, "diff", "--name-only", "-z", "--diff-filter=U").split("\0")
        if f
    ]
    if not files:  # not a conflict a human can resolve on a PR
        empty = rm.git(
            REPO, "rev-parse", "-q", "--verify", "CHERRY_PICK_HEAD", check=False
        ).returncode == 0 and not rm.git(
            REPO, "status", "--porcelain", "--untracked-files=no"
        )
        run("git", "cherry-pick", "--abort", check=False)
        if empty:
            return "failed", (
                f"pick of {sha[:7]} onto {branch} is empty: the change is already there in another "
                f"form. Record a decline: an empty commit on {branch} with the lines `(cherry picked "
                f"from commit {sha})` and `Declined: already on {branch}`"
            )
        return "failed", (
            (r.stderr.strip() or r.stdout.strip()).splitlines()
            or [f"cherry-pick exit {r.returncode}"]
        )[0]
    with open(os.path.join(REPO, ".git", "MERGE_MSG")) as f:
        msg = "".join(line for line in f if not line.startswith("#")).strip()
    msg += "\n\nConflicts:\n" + "".join(f"\t{p}\n" for p in files)
    # -u: tracked and unmerged paths only; -A would also commit untracked files such as state.json.
    run("git", "add", "-u")
    run("git", "commit", "-q", "--no-verify", "-F", "-", input=msg)
    if failed := push_head(slug, sha, branch, head, src):
        return failed
    who = fix_author(slug, src)
    person = who[0] if who and not who[1] else None
    url = _open_pr(
        slug,
        branch,
        head,
        pr_body(sha, src, branch, head, files, person),
        "--label",
        "backport-conflict",
        *labels,
        "--title",
        title,
    )
    if person:
        n = url.rsplit("/", 1)[1]
        soft(
            "assign",
            "gh",
            "api",
            "-X",
            "POST",
            f"repos/{slug}/issues/{n}/assignees",
            "-f",
            f"assignees[]={person}",
        )
    return "pr", url


def push_title(slug, sha):
    # Known limit: a gh error past fix_class's retry ends the run before the summary.
    try:
        cls, pr, title = fix_class(slug, sha)
    except ValueError as e:  # the picks are done, only this line is left
        print(f"::warning::{sha[:7]}: fix class: {e}")
        cls, pr = UNCLASSIFIABLE, "-"
    if pr == "no PR":  # as rescan classes it: shown, never "not a fix"
        cls, title = UNCLASSIFIABLE, "no PR found, so it cannot be classed"
    if cls == UNCLASSIFIABLE and pr != "-":
        print(f"::warning::{sha[:7]}: fix class: {title}")
    return f"Backport · push {rm.commit_link(sha)} ({link_pr(pr)}, {cls or 'not a fix'})"


def listed_branches(value):
    """The --lines input as release branches: "0.186, release/0.188" gives both as release/X.Y.

    Commas or spaces separate the items; each item itself must be exact.
    """
    return [f"release/{rm.line(b)}" for b in re.split(r"[,\s]+", value) if b]


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--state", required=True)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--commits",
        help="main SHAs or merged PR numbers, comma- or space-separated, any order",
    )
    mode.add_argument(
        "--rescan", action="store_true", help="every target since its cut (push to main)"
    )
    p.add_argument(
        "--lines",
        default="",
        help="only these release lines, X.Y or release/X.Y, by commas or spaces (default every target)",
    )
    a = p.parse_args()
    slug = os.environ["GITHUB_REPOSITORY"]
    with open(rm.local_path(a.state)) as f:
        state = json.load(f)
    targets = state["backport_targets"]
    try:
        listed = listed_branches(a.lines)
    except ValueError as e:
        sys.exit(f"::error::lines: {e}")
    # Written however the run ends, before the summary work: a later run won't re-alert.
    try:
        if a.rescan:
            rows, missing, owed = rescan(slug, targets, listed)
        else:
            rows = dispatch(slug, targets, a.commits, listed)
    finally:
        if (alert := conflict_alert(slug, _PICKED, slack_ids())) and os.environ.get(
            "GITHUB_OUTPUT"
        ):
            with open(os.environ["GITHUB_OUTPUT"], "a") as f:
                f.write(f"conflicts<<{EOF}\n{alert}\n{EOF}\n")
    failed = sum(res.startswith("failed") for *_, res, _ in rows)
    # Every owed commit ends the run picked, declined, on a pick head, or not a fix; else the run is red.
    try:
        if not a.rescan:
            owed = owed_now(slug, targets)
        ran, now = {r[0] for r in rows}, datetime.datetime.now(datetime.UTC)
        left = [
            u
            for u in unsettled(owed, rows, backport_heads())
            if u[0] in ran or overdue(u[0], now)
        ]
        undone = unsettled_lines(left, ran)
    except RuntimeError as e:
        print(f"::error::cannot check what this run left undone: {e}")
        left, undone = [], ["- unchecked: see the run log"]

    now = datetime.datetime.now(datetime.UTC)
    days = lambda iso: (now - rm.ts(iso)).days
    conflicts = sorted(
        (p["number"], p["baseRefName"], days(p["createdAt"])) for p in conflict_prs(slug)
    )
    bad = [r[:5] for r in rows if r[4].startswith("failed")]
    bad += [(sha, pr, cls, b, "") for sha, pr, b, cls in left]
    if bad and os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(pick_alert(bad))
    pending = pending_block(conflicts)
    if a.rescan:
        head = push_title(
            slug, os.environ.get("GITHUB_SHA") or rm.git(REPO, "rev-parse", "origin/main")
        )
        states = {r["branch"]: r["state"] for r in state["branches"]}
        table = []
        for b in missing:
            tag, unbuilt = latest_tag(REPO, b)
            table.append(
                status_row(
                    b,
                    states.get(b, "-"),
                    tag,
                    unbuilt,
                    missing[b],
                    [n for n, base, _ in conflicts if base == b],
                )
            )
        out = push_summary(head, table, this_run(rows), pending)
    else:  # the person named these commits: every row answers them, skipped ones included
        out = [
            "### Backport · dispatch",
            "",
            "| commit | PR | class | branch | result | relevance |",
            "|---|---|---|---|---|---|",
        ]
        out += [dispatch_row(*r) for r in rows]
        out += [""] + pending
    if undone:
        out += [
            "",
            "**⛔ Left undone**: needed, and not picked, declined or on a pick PR",
            "",
            *undone,
        ]
    print("\n".join(out))
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write("\n".join(out) + "\n")
    return 1 if failed or undone else 0


def dispatch(slug, targets, commits, listed):
    # Commas or spaces: State's missed-picks list pastes as is.
    items = [c for c in re.split(r"[,\s]+", commits) if c]
    prs = {}
    shas = [resolve(slug, c, prs) for c in items]
    if not items or None in shas:
        bad = [c for c, s in zip(items, shas, strict=False) if s is None]
        sys.exit(f"::error::refused: not merged commits on main: {bad or 'none given'}")
    shas = main_order(REPO, shas)

    rows = []
    for sha in shas:
        rows += _dispatch_commit(slug, targets, sha, listed, prs.get(sha))
    return rows


def _dispatch_commit(slug, targets, sha, listed, named_pr=None):
    """named_pr: the PR the dispatch named, already fetched."""
    try:
        cls, pr, title = pr_class(named_pr, slug) if named_pr else fix_class(slug, sha)
    except ValueError as e:
        print(f"::error::{sha[:7]}: fix class: {e}")
        # A named commit nothing could pick fails the dispatch.
        return [(sha, "?", "error", "-", f"failed: {e}", "-")]
    if cls == UNCLASSIFIABLE:
        print(f"::error::{sha[:7]}: fix class: {title}")
        return [(sha, pr, "error", "-", f"failed: {title}", "-")]
    if pr == "no PR":
        print(f"::error::{sha[:7]}: no PR found, so it cannot be classed")
        return [(sha, pr, "error", "-", "failed: no PR found", "-")]
    if cls is None:
        route = f"label {pr} `patch/X.Y` (in place of any `main-only`) and rerun"
        return [(sha, pr, "none", "-", f"skipped: not a fix; {route}", "-")]
    branches = [t["branch"] for t in targets["ga"] if rm.owes(cls, t["branch"])]
    rows = []
    branches, others = only_listed(branches, listed)
    supported = {t["branch"] for t in targets["ga"]}
    for b in others:
        if b in supported and not rm.owes(cls, b):
            print(
                f"::error::{sha[:7]} (patch/{cls}, PR {pr}): {b} is older than its label; relabel the PR to pick it"
            )
            rows.append((sha, pr, cls, b, f"failed: older than patch/{cls}", "-"))
            continue
        print(f"::error::{sha[:7]} ({cls}, PR {pr}): {b} is not a target, not picked")
        rows.append((sha, pr, cls, b, "failed: not a target", "-"))
    if not branches and not others and not rows:
        rows.append((sha, pr, cls, "-", "skipped: no target branch", "-"))
    rows += [pick_row(slug, sha, b, cls, pr, title) for b in branches]
    return rows


if __name__ == "__main__":
    sys.exit(main())
