"""Pure-git checks for the release-branch strategy.

Every function reads a local repo; nothing is stored.
"""

import ast
import datetime as dt
import os
import re
import subprocess
import tempfile

BOT_EMAIL = "releases@unstract.com"
_FORMAT_BODY = "--format=%B"
PICK_RE = re.compile(r"\(cherry picked from commit ([0-9a-f]{7,40})\)")
# At any line start; also after "* ", as a COMMIT_MESSAGES squash lists each subject that way.
RBO_RE = re.compile(r"^(?:\* )?Release-branch-only: (\S+)", re.M)
# Known limit: one ticket only, so `A-1 B-2 [FIX] x` fails.
PR_TITLE_RE = re.compile(
    r"^(?:(?P<ticket>[A-Z][A-Z0-9]*-\d+) )?\[(?P<type>FIX|HOT-FIX|FEAT|GATED-FEAT|DOCS|DEPS|MISC|DEV|WIP)\] \S"
)
# Greedy, so a revert of a revert nests.
REVERT_RE = re.compile(r'^Revert "(.+)"')
REVERTS_RE = re.compile(r"^This reverts commit ([0-9a-f]{7,40})", re.M)
DECLINED_RE = re.compile(r"^Declined: (.+)$", re.M)
# Match with fullmatch.
BACKPORT_HEAD_RE = re.compile(r"backport/(\d+\.\d+)/([0-9a-f]{7})")
LINE_RE = re.compile(r"[0-9]+\.[0-9]+")


def line(value):
    """A release-line input as X.Y: "0.186" and "release/0.186" both give "0.186".

    No stripping: Take RC's concurrency group is keyed on the raw input, so a padded value must not pass.
    """
    v = value.removeprefix("release/")
    if not LINE_RE.fullmatch(v):
        raise ValueError(f"not a release line X.Y (e.g. 0.186): {value!r}")
    return v


def vtag(value):
    """A version-tag input with its leading v: "0.186.0-rc.2" and "v0.186.0-rc.2" both give "v0.186.0-rc.2"."""
    v = value.strip()
    return v if v.startswith("v") else f"v{v}"


def _web(repo=None):
    server, slug = (
        os.environ.get("GITHUB_SERVER_URL"),
        repo or os.environ.get("GITHUB_REPOSITORY"),
    )
    return f"{server}/{slug}" if server and slug else None


def pr_link(n, repo=None):
    # A repo other than this run's is named in the text, so the reader sees which repo's PR it is.
    web, text = _web(repo), f"{repo or ''}#{n}"
    return f"[{text}]({web}/pull/{n})" if web else text


def commit_link(sha, n=7, repo=None):
    web = _web(repo)
    return f"[`{sha[: int(n)]}`]({web}/commit/{sha})" if web else f"`{sha[: int(n)]}`"


def tag_link(tag, repo=None):
    # The release page: it shows the tag message (an RC's Slack thread) and later the published notes.
    web = _web(repo)
    return f"[`{tag}`]({web}/releases/tag/{tag})" if web else f"`{tag}`"


def branch_link(branch, repo=None):
    web = _web(repo)
    return f"[`{branch}`]({web}/tree/{branch})" if web else f"`{branch}`"


def ref_link(ref, repo=None):
    """The full ref stays the text: a local head and origin's copy of a branch are different reads."""
    web = _web(repo)
    if web and ref.startswith("refs/tags/"):
        return f"[`{ref}`]({web}/releases/tag/{ref.removeprefix('refs/tags/')})"
    if web and (m := re.fullmatch(r"refs/(?:heads|remotes/origin)/(.+)", ref)):
        return f"[`{ref}`]({web}/tree/{m[1]})"
    return f"`{ref}`"


def image_link(target, tag):
    text = f"`{target}:{tag}`"
    var = "RELSTATE_AR_" + target.upper().replace("-", "_")
    repo = os.environ.get(var + "_RC") or os.environ.get(var, "")
    m = re.fullmatch(r"projects/([^/]+)/locations/([^/]+)/repositories/([^/]+)", repo)
    return (
        f"[{text}](https://console.cloud.google.com/artifacts/docker/{m[1]}/{m[2]}/{m[3]})"
        if m
        else text
    )


_FULL = set()  # repos confirmed non-shallow; failures are not cached


class Refused(RuntimeError, ValueError):
    """An argument refused by a guard: a RuntimeError for the CLI handlers, a ValueError for argparse `type=`."""


def option_free(value):
    """value, refused when git or a subprocess would read it as an option."""
    if value.startswith("-"):
        raise Refused(f"{value!r} starts with '-'")
    return value


def local_path(path):
    if path == os.environ.get("GITHUB_STEP_SUMMARY"):
        return path
    real = os.path.realpath(option_free(path))
    roots = {
        os.path.realpath(r)
        for r in (
            os.getcwd(),
            os.environ.get("GITHUB_WORKSPACE"),
            os.environ.get("RUNNER_TEMP"),
            tempfile.gettempdir(),
        )
        if r
    }
    if not any(os.path.commonpath([real, r]) == r for r in roots):
        raise Refused(f"{path} is outside the workspace and temp dirs")
    return path


def _require_full_history(repo):
    if repo in _FULL:
        return
    r = subprocess.run(
        ["git", "-C", repo, "rev-parse", "--is-shallow-repository"],
        capture_output=True,
        text=True,
    )
    if (
        r.stdout.strip() == "true"
    ):  # truncated history reads as "not an ancestor" and allocates taken names
        raise RuntimeError(
            f"{repo} is a shallow clone: relmgr needs full history and tags (fetch-depth: 0)"
        )
    if r.returncode == 0 and r.stdout.strip() == "false":
        _FULL.add(repo)


def git(repo, *args, check=True):
    repo = local_path(repo)
    _require_full_history(repo)
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True)
    if check and r.returncode:
        raise RuntimeError(
            f"git {' '.join(args)} (exit {r.returncode}): {r.stderr.strip()}"
        )
    return r.stdout.strip() if check else r


def resolve(repo, rev):
    r = git(repo, "rev-parse", "-q", "--verify", f"{rev}^{{commit}}", check=False)
    return r.stdout.strip() if r.returncode == 0 else None


def message(repo, sha):
    return git(repo, "log", "-1", _FORMAT_BODY, sha)


def subject_pr(repo, sha, check=True):
    r = git(repo, "log", "-1", "--format=%s", sha, check=check)
    m = re.search(r"\(#(\d+)\)$", r if check else r.stdout.strip())
    return int(m[1]) if m else None


def same_sha(a, b):
    return a.startswith(b) or b.startswith(a)


def ts(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def is_ancestor(repo, a, b):
    r = git(repo, "merge-base", "--is-ancestor", a, b, check=False)
    if r.returncode not in (0, 1):  # 1 = "no"; anything else is an error, never a "no"
        raise RuntimeError(f"git merge-base --is-ancestor {a} {b}: {r.stderr.strip()}")
    return r.returncode == 0


def on_main(repo, sha, main="main"):
    full = resolve(repo, sha)
    return full is not None and is_ancestor(repo, full, main)


def _is_empty(repo, sha):
    return git(repo, "rev-parse", f"{sha}^{{tree}}") == git(
        repo, "rev-parse", f"{sha}^^{{tree}}"
    )


def picked_from(repo, sha):
    """Resolved to full shas so a hand-written short sha and the bot's full one key the same."""
    return [resolve(repo, o) or o for o in PICK_RE.findall(message(repo, sha))]


def branch_range(repo, branch, main):
    base = git(repo, "merge-base", main, branch)
    out = git(repo, "rev-list", "--reverse", f"{base}..{branch}")
    return out.split() if out else []


def range_messages(repo, branch, main):
    return git(
        repo, "log", _FORMAT_BODY, f"{git(repo, 'merge-base', main, branch)}..{branch}"
    )


def reverted_pick(repo, sha, main="main"):
    m = REVERTS_RE.search(message(repo, sha))
    if not m or git(repo, "cat-file", "-e", f"{m[1]}^{{commit}}", check=False).returncode:
        return None
    t = git(repo, "rev-parse", f"{m[1]}^{{commit}}")
    on_branch = is_ancestor(repo, t, sha) and not is_ancestor(repo, t, main)
    return (
        t if on_branch and classify_commit(repo, t, main=main) == "cherry-pick" else None
    )


def classify_commit(repo, sha, bot_email=BOT_EMAIL, main="main"):
    body = message(repo, sha)
    if PICK_RE.search(body):
        if not all(on_main(repo, o, main) for o in PICK_RE.findall(body)):
            return "invalid"
        return "declined" if _is_empty(repo, sha) else "cherry-pick"
    if reverted_pick(repo, sha, main):
        return "declined"
    # Checked before the author: a bot-made pin bump still needs a report.
    if RBO_RE.search(body):
        return "release-branch-only"
    # Trust assumption: the author email is client-set; the review every release-branch PR gets is the backstop.
    if git(repo, "log", "-1", "--format=%ae", sha).lower() == bot_email.lower():
        return "build-generated"
    return "invalid"


def pr_commits(repo, base, head_ref, head="HEAD"):
    """A backport/* PR lands as one squash, so only its first commit is judged (needs squash-only merges on
    release/*).
    """
    out = git(repo, "rev-list", "--reverse", f"{base}..{head}")
    commits = out.split() if out else []
    if not commits or not is_backport(head_ref):
        return commits
    return [commits[0]]


def is_backport(head_ref):
    return bool(BACKPORT_HEAD_RE.fullmatch(head_ref))


def pick_trailer(head_ref, msg):
    found = PICK_RE.findall(msg)
    m = BACKPORT_HEAD_RE.fullmatch(head_ref)
    return found[0] if m and len(found) == 1 and found[0].startswith(m[2]) else None


def conflict_markers(repo, rev="HEAD"):
    r = git(repo, "grep", "-l", "-E", "^(<<<<<<<|>>>>>>>)( |$)", rev, "--", check=False)
    if r.returncode not in (0, 1):  # 1 = no match
        raise RuntimeError(f"git grep (exit {r.returncode}): {r.stderr.strip()}")
    return [m.split(":", 1)[1] for m in r.stdout.splitlines()]


def _ci_scope(repo, branch, event, before, head_ref, main):
    if event == "pull_request":
        if is_backport(head_ref) and (marked := conflict_markers(repo)):
            raise ValueError(
                f"conflict markers in {', '.join(marked)}: resolve before merging"
            )
        return pr_commits(repo, branch, head_ref), f"PR into {branch}"
    if (
        set(before) - {"0"}
        and git(repo, "cat-file", "-e", f"{before}^{{commit}}", check=False).returncode
        == 0
    ):
        # Pushed commits only, so a revert can clear an earlier invalid commit.
        out = git(repo, "rev-list", "--reverse", f"{before}..HEAD")
        return (out.split() if out else []), f"push to {branch}"
    return branch_range(repo, branch, main), branch


def ci_commits(
    repo, branch, event, before="", head_ref="", labelled=False, main="origin/main"
):
    """Labelled passes a PR's invalid commits as release-branch-only: the squash at merge writes the line. A push
    scans the whole branch when before is all zeros (branch creation) or gone (a force push).
    """
    commits, where = _ci_scope(repo, branch, event, before, head_ref, main)
    labelled = labelled and event == "pull_request"
    backport_pr = event == "pull_request" and is_backport(head_ref)
    rows = []
    for c in commits:
        kind = classify_commit(repo, c, main=main)
        # The squash keeps the first commit's trailers: it must name the head's fix only.
        if backport_pr and not pick_trailer(head_ref, message(repo, c)):
            kind = "invalid"
        # Known limit: the label passes every invalid commit without checking that the squash will carry a
        # Release-branch-only line.
        rows.append(
            (c, "release-branch-only (label)" if labelled and kind == "invalid" else kind)
        )
    return rows, where


# `backport/X.Y` names the oldest release line that needs the fix; it is owed there and on every newer line.
# `patch/X.Y` is the same label under the name developers are told to use.
LINE_LABEL_RE = re.compile(r"(?:backport|patch)/(\d+\.\d+)")
LINE_LABEL_PREFIXES = ("backport", "patch")
# Stands for backport/<oldest active line>, so the fix reaches every supported line.
SECURITY_UPDATE = "security-update"
RETIRED_LABELS = ("backport/rc", "backport/ga")
MAIN_ONLY = "main-only"
# Title types that must say where the change goes; any other type without a label stays on main.
LABEL_REQUIRED_TYPES = ("FIX", "HOT-FIX", "MISC")


def _ticks(names):
    return ", ".join(f"`{n}`" for n in names)


def _vkey(x_y):
    return tuple(map(int, x_y.split(".")))


def owes(label_line, branch):
    """A fix labelled backport/<label_line> is owed to release/X.Y when X.Y is that line or newer."""
    return bool(label_line) and _vkey(label_line) <= _vkey(line(branch))


def line_sources(labels, oldest=None):
    """{X.Y: the labels naming it}, oldest line first. oldest: the oldest active line, which `security-update`
    names; without it that label names no line.
    """
    out = {}
    for l in labels:
        m = LINE_LABEL_RE.fullmatch(l)
        x_y = m[1] if m else oldest if l == SECURITY_UPDATE else None
        if x_y:
            out.setdefault(x_y, []).append(l)
    return {k: out[k] for k in sorted(out, key=_vkey)}


def line_labels(labels, oldest=None):
    return list(line_sources(labels, oldest))


def _menu(active):
    return ", ".join(f"`patch/{a}`" for a in active)


def _active(active):
    return f" (active: {_menu(active)})" if active else ""


def active_lines(slug, gh):
    """X.Y of every release/X.Y branch, newest first. gh(*args) -> stdout. Raises when it cannot tell, since an
    empty answer would refuse every label.
    """
    out = gh(
        "api",
        "--paginate",
        f"repos/{slug}/git/matching-refs/heads/release/",
        "--jq",
        ".[].ref",
    )
    names = [r.removeprefix("refs/heads/release/") for r in out.split()]
    found = [n for n in names if LINE_RE.fullmatch(n)]
    if not found:
        raise RuntimeError(f"no release/X.Y branch found in {slug}")
    return sorted(found, key=_vkey, reverse=True)


def line_label(slug, x_y, gh, retired=None):
    """Create backport/X.Y and patch/X.Y in slug, and make sure security-update exists; with retired (a reason) only
    re-describe the line's two labels: deleting a label strips it from every old PR. gh(*args) -> stdout, raising
    RuntimeError. Fails loudly with the command to run by hand.
    """
    names = [f"{p}/{x_y}" for p in LINE_LABEL_PREFIXES]
    if retired:
        desc = f"Retired line release/{x_y} ({retired}); kept so old PRs keep their label"
        return "; ".join(_label(slug, n, desc, gh, retired) for n in names)
    descs = (
        f"Advanced: same as patch/{x_y}, copied to release/{x_y} and every newer active line",
        f"Fix for release/{x_y}: also copied to every newer active line",
    )
    # Cut makes it: it already writes labels, and a security-update needs a release line to stand for.
    security = (
        SECURITY_UPDATE,
        "Copy to every active release line; only on an explicit ask, not for every security fix",
    )
    return "; ".join(
        _label(slug, n, d, gh) for n, d in (*zip(names, descs, strict=True), security)
    )


def _label(slug, name, desc, gh, retired=None):
    desc = desc[:100]  # GitHub's limit
    url = f"repos/{slug}/labels/{name.replace('/', '%2F')}"
    try:
        # PATCH first: an existing label (a re-cut minor, one made by hand) gets the right description back.
        # gh puts a 422's error code on stdout, which callers' errors do not carry, so POST only after a 404.
        try:
            gh("api", "-X", "PATCH", url, "-f", f"description={desc}")
        except RuntimeError as e:
            if "(HTTP 404)" not in str(e):
                raise
            if retired:
                return f"no label `{name}` in {slug} to mark retired"
            gh(
                "api",
                f"repos/{slug}/labels",
                "-f",
                f"name={name}",
                "-f",
                "color=0e8a16",
                "-f",
                f"description={desc}",
            )
            return f"label `{name}` created in {slug}"
    except RuntimeError as e:
        verb = "edit" if retired else "create"
        raise RuntimeError(
            f"cannot {verb} label `{name}` in {slug} ({e}). The release bot's token may lack the Issues or Pull "
            f"requests write permission. By hand: gh label {verb} '{name}' -R {slug} --description '{desc}'"
        ) from e
    return f"label `{name}` {'marked retired' if retired else 'updated'} in {slug}"


def pr_fix_class(title, labels=(), active=None, oldest=None):
    """The oldest line X.Y a PR's `patch/X.Y`, `backport/X.Y` or `security-update` label names; None without one.
    active: the release lines a new label may name (Lint PR on a PR into main); None checks the form only, so a merged
    PR keeps its line after the line retires, and a pick or conflict PR into a release line, which carries its source
    PR's labels, may keep a retired one: there it is inert. main_fix_class refuses retired labels itself.
    oldest: the oldest active line, which `security-update` stands for; taken from active when not given.
    """
    if oldest is None and active:
        oldest = min(active, key=_vkey)
    retired = [l for l in labels if l in RETIRED_LABELS]
    if retired and active is not None:
        raise ValueError(
            f"{_ticks(retired)} is no longer used: label the oldest release line that needs the fix, as "
            f"`patch/X.Y`{_active(active)}"
        )
    # Near misses (backport/x, backport-0.187, Patch/0.188, fix/<x>, typos) so a typo cannot drop the fix.
    bad = [
        l
        for l in labels
        if not LINE_LABEL_RE.fullmatch(l)
        and l not in RETIRED_LABELS
        and l != SECURITY_UPDATE
        and re.match(
            r"\s*(backports?\s*(/|[\W_]+\s*(rc|ga|\d)(?![a-z]))|patch(es)?\s*(/|[\W_]+\s*\d)"
            r"|security[\W_]*updates?\s*$|fix(\w{0,3}[\W_]*class(?![a-z])|\s*/))",
            l,
            re.I,
        )
    ]
    if bad:
        raise ValueError(
            f"unknown label(s) {_ticks(bad)}: use `patch/X.Y`{_active(active)}, `{SECURITY_UPDATE}` or `{MAIN_ONLY}`"
        )
    sources = line_sources(labels, oldest)
    named = [l for l in labels if LINE_LABEL_RE.fullmatch(l)]
    # Once the oldest line retires, security-update names the next one, and a line label beside it becomes a second line.
    if active is not None and SECURITY_UPDATE in labels and named:
        raise ValueError(
            f"`{SECURITY_UPDATE}` already reaches every active line: remove {_ticks(named)}"
        )
    if len(sources) > 1:
        raise ValueError(
            f"more than one backport label ({_ticks(l for ls in sources.values() for l in ls)}): keep only the "
            "oldest line that needs the fix"
        )
    if active is not None:
        gone = [ls[0] for f, ls in sources.items() if f not in active]
        if gone:
            raise ValueError(
                f"`{gone[0]}` names no active release line: use one of {_menu(active)}, or `{MAIN_ONLY}`"
            )
    # The changelogs read the title, so no label excuses it.
    if not PR_TITLE_RE.match(_unrevert(title)):
        raise ValueError(f"no recognised '[TYPE]' or 'TICKET [TYPE]' prefix: {title!r}")
    if MAIN_ONLY in labels and sources:
        raise ValueError(
            f"conflicting labels {_ticks([MAIN_ONLY, *next(iter(sources.values()))])}: keep one"
        )
    return next(iter(sources), None)


def _unrevert(title):
    # strip: GitHub keeps a leading space.
    inner = title.strip()
    while r := REVERT_RE.match(inner):
        inner = r.group(1).strip()
    return inner


def main_fix_class(title, labels=(), oldest=None):
    """pr_fix_class for a PR merged into main, which must say whether it is backported. oldest: as pr_fix_class's,
    needed when the PR carries `security-update`.
    """
    if retired := [l for l in labels if l in RETIRED_LABELS]:
        raise ValueError(
            f"{_ticks(retired)} is no longer used: label the oldest release line that needs the fix, as `patch/X.Y`"
        )
    if SECURITY_UPDATE in labels and oldest is None:
        raise ValueError(
            f"`{SECURITY_UPDATE}` needs the active release lines, which could not be read"
        )
    cls = pr_fix_class(title, labels, oldest=oldest)
    if refusal := release_only_refusal("main", labels, title):
        raise ValueError(refusal)
    return cls


def release_only_refusal(base, labels, title=None):
    """Label errors that depend on the base. Lint PR on every branch calls this by name, old workflow copies included.
    title: a PR into main whose type is not in LABEL_REQUIRED_TYPES may go without a label (it stays on main); None
    requires one.
    """
    if "release-branch-only" in labels and not base.startswith("release/"):
        return (
            "label `release-branch-only` is for PRs into a release/X.Y branch; remove it here "
            "(a main change reaches release branches through Backport)"
        )
    for only_main in (MAIN_ONLY, SECURITY_UPDATE):
        if only_main in labels and base.startswith("release/"):
            return f"label `{only_main}` is for PRs into main; remove it here"
    if base.startswith("release/") or (
        MAIN_ONLY in labels
        or SECURITY_UPDATE in labels
        or line_labels(labels)
        or set(labels) & set(RETIRED_LABELS)
    ):
        return None
    m = title is not None and PR_TITLE_RE.match(_unrevert(title))
    if m and m["type"] not in LABEL_REQUIRED_TYPES:
        return None
    return (
        f"no backport label: add `patch/X.Y` (the oldest release line that needs the fix), `{SECURITY_UPDATE}` "
        f"or `{MAIN_ONLY}`"
    )


def rbo_key(title, pr):
    """A `#<pr>` key matches no other line's, so the convergence report always lists that change for a human."""
    m = PR_TITLE_RE.match(title.strip())
    return m["ticket"] if m and m["ticket"] else f"#{pr}"


# A version names one commit.


def _line(branch):
    m = re.fullmatch(
        r"(?:refs/heads/|(?:refs/remotes/)?[^/]+/)?release/(\d+)\.(\d+)", branch
    )
    if not m:
        raise ValueError(f"not a release branch: {branch}")
    return m.group(1), m.group(2)


def _tags(repo, x, y, prefix=""):
    """Tags without prefix (`ee-` on OSS lines) are another series and never counted."""
    stable, rc = set(), {}
    for t in git(repo, "tag", "-l", f"{prefix}v{x}.{y}.*").split():
        m = re.fullmatch(rf"{re.escape(prefix)}v{x}\.{y}\.(\d+)(?:-rc\.(\d+))?", t)
        if m and m.group(2):
            rc.setdefault(int(m.group(1)), []).append(int(m.group(2)))
        elif m:
            stable.add(int(m.group(1)))
    return stable, rc


def next_patch(repo, branch, prefix=""):
    x, y = _line(branch)
    stable, _ = _tags(repo, x, y, prefix)
    return f"{x}.{y}.{max(stable) + 1 if stable else 0}"


def rc_version(repo, branch, prefix="", taken=()):
    """A commit gets one RC tag. taken: tags already pushed to a registry; never reallocated, except for a tip that
    is already the bot's bump for that tag (resumed). Needs all tags fetched.
    """
    x, y = _line(branch)
    for t in git(repo, "tag", "--points-at", branch).split():
        if re.fullmatch(rf"{re.escape(prefix)}v{x}\.{y}\.\d+-rc\.\d+", t):
            return t
    ver = next_patch(repo, branch, prefix)
    _, rc = _tags(repo, x, y, prefix)
    tagged = max(rc.get(int(ver.rsplit(".", 1)[1]), [0]))
    pushed = [
        int(m[1])
        for t in taken
        if (m := re.fullmatch(rf"{re.escape(prefix)}v{re.escape(ver)}-rc\.(\d+)", t))
    ]
    top = max([tagged, *pushed])
    for n in range(tagged + 1, top + 1):
        if already_bumped(repo, branch, f"{prefix}v{ver}-rc.{n}"):
            return f"{prefix}v{ver}-rc.{n}"
    return f"{prefix}v{ver}-rc.{top + 1}"


CHART = "charts/unstract-platform/Chart.yaml"


def already_bumped(repo, branch, tag):
    """Is the tip the bot's bump for tag? Left behind when a run pushed the bump but not the tag."""
    ver = tag.removeprefix("v")
    chart = git(repo, "show", f"{branch}:{CHART}", check=False)
    if chart.returncode == 0:
        # Older bumps set the chart version without the v; their tags must still resolve.
        ok = {tag, ver}
        found = re.search(r"^version: (.*)$", chart.stdout, re.M)
        if not found or found[1] not in ok:
            return False
        want = {f"release: chart {v}" for v in ok}
    else:
        want = {f"release: {ver}"}
    email, subject = git(repo, "log", "-1", "--format=%ae%n%s", branch).split("\n", 1)
    return email.lower() == BOT_EMAIL.lower() and subject in want


VALUES = "charts/unstract-platform/values.yaml"
# The lines Promote's GA commit may change, by file: the chart version, appVersion and the image tag anchor.
GA_KEYS = {
    CHART: ("version: ", "appVersion: "),
    VALUES: ("UNSTRACT_APPS_VERSION: &UNSTRACT_APPS_VERSION ",),
}


def ga_bump_stray(repo, base, sha, stable):
    """What base..sha changes beyond the GA bump (each GA_KEYS line changed exactly once, to stable); empty when none."""
    want = {
        "version: ": {
            stable,
            stable.removeprefix("v"),
        },  # GA commits made before the v came back
        "appVersion: ": {f'"{stable}"'},
        "UNSTRACT_APPS_VERSION: &UNSTRACT_APPS_VERSION ": {stable},
    }
    stray = [
        f"{s}: {p}"
        for s, p in (
            ln.split("\t", 1)
            for ln in git(
                repo, "diff", "--name-status", "--no-renames", base, sha
            ).splitlines()
        )
        if s != "M" or p not in GA_KEYS
    ]
    if git(repo, "diff", "--summary", base, sha):  # a mode change, create or delete
        stray.append("mode, create or delete")
    path, hunk, count = None, False, {}
    diff = git(
        repo, "diff", "--no-ext-diff", "--no-color", "--no-renames", "-U0", base, sha
    )
    for ln in diff.splitlines():
        if ln.startswith("diff --git "):
            path, hunk = ln.rsplit(" b/", 1)[1], False
        elif ln.startswith("@@"):
            hunk = True
        elif hunk and ln[:1] in ("+", "-") and path in GA_KEYS:
            key = next((k for k in GA_KEYS[path] if ln[1:].startswith(k)), None)
            if key is None or (ln[0] == "+" and ln[1 + len(key) :] not in want[key]):
                stray.append(f"{path}: {ln}")
            else:
                count[path, key, ln[0]] = count.get((path, key, ln[0]), 0) + 1
    for path, key in ((p, k) for p, keys in GA_KEYS.items() for k in keys):
        if not count.get((path, key, "+")) == count.get((path, key, "-")) == 1:
            stray.append(
                f"{path}: {key.strip()} changed {count.get((path, key, '+'), 0)} times"
            )
    return stray


def is_ga_bump(repo, sha, base, stable):
    """Is sha Promote's GA commit for stable on base: the bot's one commit on it, changing only the GA_KEYS lines?"""
    parents = git(repo, "rev-list", "--parents", "-n1", sha).split()[1:]
    return (
        parents == [resolve(repo, base)]
        and already_bumped(repo, sha, stable)
        and not ga_bump_stray(repo, base, sha, stable)
    )


def rc_commit(repo, rev, prefix=""):
    """The commit whose RC tag stands for rev: rev itself, or its parent when rev is a tagged GA commit."""
    sha = git(repo, "rev-parse", f"{rev}^{{commit}}")
    parents = git(repo, "rev-list", "--parents", "-n1", sha).split()[1:]
    for t in git(repo, "tag", "--points-at", sha).split():
        if (
            len(parents) == 1
            and re.fullmatch(rf"{re.escape(prefix)}v\d+\.\d+\.\d+", t)
            and is_ga_bump(repo, sha, parents[0], t)
        ):
            return parents[0]
    return sha


def promote_version(repo, rc_tag):
    """Z follows commit order, so it can differ from the RC's Z. An RC older than an already-stable commit is
    refused as a downgrade.
    """
    m = re.fullmatch(r"((?:[a-z]+-)?)v(\d+)\.(\d+)\.(\d+)-rc\.\d+", rc_tag)
    if not m:
        raise ValueError(f"not an RC tag: {rc_tag}")
    p, x, y = m.group(1), m.group(2), m.group(3)
    commit = git(repo, "rev-parse", f"{rc_tag}^{{commit}}")
    stable, _ = _tags(repo, x, y, p)
    for z in sorted(stable):
        shipped = git(repo, "rev-parse", f"refs/tags/{p}v{x}.{y}.{z}^{{commit}}")
        if commit in (shipped, rc_commit(repo, shipped, p)):
            return f"{p}v{x}.{y}.{z}"
        if is_ancestor(repo, commit, shipped):
            raise ValueError(
                f"{rc_tag} is older than {p}v{x}.{y}.{z}: promoting it would be a downgrade"
            )
    return f"{p}v{x}.{y}.{max(stable) + 1 if stable else 0}"


def is_converged(repo, c_main, branch, main="main"):
    full = git(repo, "rev-parse", f"{c_main}^{{commit}}")
    if is_ancestor(repo, full, branch):
        return True
    return any(
        same_sha(o, full) for o in PICK_RE.findall(range_messages(repo, branch, main))
    )


def trailer_walk(repo, commits, main="main"):
    """(commit, kind, original) for each original a pick or decline among commits names; a revert of a pick names
    the pick's originals.
    """
    for c in commits:
        kind = classify_commit(repo, c, main=main)
        if kind in ("cherry-pick", "declined"):
            for o in picked_from(repo, reverted_pick(repo, c, main) or c):
                yield c, kind, o


def trailer_states(repo, branch, main="main"):
    """The newest commit per original wins: a pick after a decline ships the fix again (a reopened PR merged), a
    revert of a pick declines it.
    """
    state = {}
    for _, kind, o in trailer_walk(repo, branch_range(repo, branch, main), main):
        state[o] = kind
    return state


def declined_originals(repo, branch, main="main"):
    return {
        o for o, kind in trailer_states(repo, branch, main).items() if kind == "declined"
    }


def decline_records(repo, branch, main="main"):
    rec = {}
    for c, kind, o in trailer_walk(repo, branch_range(repo, branch, main), main):
        rec[o] = (c, _decline_reason(repo, c, main)) if kind == "declined" else None
    return {o: r for o, r in rec.items() if r}


def _decline_reason(repo, c, main):
    body = message(repo, c)
    reasons = DECLINED_RE.findall(body)
    if reasons and not reverted_pick(repo, c, main):
        return reasons[-1].strip()
    return body.splitlines()[0]


def shipped_prs(repo, tags, main="main", lookup=None, line=None):
    """`line`'s own picks of a shipped original are dropped too, by `lookup(pick)` (a clean pick keeps the original's
    subject) and the pick's own `(#n)` (a conflict pick lands as the PR's squash).
    """
    originals = {
        o
        for t in tags
        for o, kind in trailer_states(repo, t, main).items()
        if kind == "cherry-pick"
    }
    prs = set()
    for o in originals:
        n = subject_pr(repo, o)
        if n is None and lookup:
            n = lookup(o)
        if n is None:
            raise RuntimeError(
                f"no PR number for {o[:12]} (picked into {', '.join(tags)})"
            )
        prs.add(n)
    if line:
        prs |= _line_pick_prs(repo, line, originals, main, lookup)
    return prs


def _line_pick_prs(repo, line, originals, main, lookup):
    prs = set()
    for c in branch_range(repo, line, main):
        if classify_commit(repo, c, main=main) == "cherry-pick" and any(
            same_sha(o, d) for o in originals for d in picked_from(repo, c)
        ):
            prs |= {
                n
                for n in (subject_pr(repo, c), lookup(c) if lookup else None)
                if n is not None
            }
    return prs


def convergence_report(repo, older, newer, main="main", newer_branch=None):
    """Blocks iff any MISSING; RBO-ABSENT is report-only. Pass newer as a branch while in RC, or as its latest stable
    tag once GA with the branch as newer_branch (it need only carry a decline).
    """
    out = []
    # Newest trailer wins on both sides (see trailer_states).
    declined = declined_originals(repo, newer_branch or newer, main)
    newer_picks = {
        o
        for o, kind in trailer_states(repo, newer, main).items()
        if kind == "cherry-pick"
    }
    older_declined = declined_originals(repo, older, main)
    newer_rbo = set(RBO_RE.findall(range_messages(repo, newer, main)))
    for c in branch_range(repo, older, main):
        kind = classify_commit(repo, c, main=main)
        status = _older_status(
            repo, c, kind, newer, older_declined, newer_picks, declined, newer_rbo
        )
        if status:
            out.append((c, status))
    return out


def _older_status(repo, c, kind, newer, older_declined, newer_picks, declined, newer_rbo):
    if kind == "invalid":
        return "MISSING" if picked_from(repo, c) else "UNCLASSIFIABLE"
    if kind == "cherry-pick":
        return _pick_status(repo, c, newer, older_declined, newer_picks, declined)
    if kind == "release-branch-only":
        body = message(repo, c)
        if not set(RBO_RE.findall(body)) & newer_rbo:
            return "RBO-ABSENT"
    # declined on `older`: older does not carry the fix, so newer owes nothing.
    return None


def _same(o, names):
    return any(same_sha(o, d) for d in names)


def _pick_status(repo, c, newer, older_declined, newer_picks, declined):
    # Backed out of older: newer owes nothing.
    if all(_same(o, older_declined) for o in picked_from(repo, c)):
        return None
    ok = all(
        is_ancestor(repo, git(repo, "rev-parse", f"{o}^{{commit}}"), newer)
        or _same(o, newer_picks)
        or _same(o, declined)
        for o in picked_from(repo, c)
    )
    return "CONVERGED" if ok else "MISSING"


def relevance(repo, fix_sha, branch):
    """Advisory only: are the line versions a main fix edits on branch? Pure additions read as unknown."""
    introducers = _introducers(repo, fix_sha)
    if not introducers:
        return "unknown"
    # Known limit: scans the branch log once per call.
    picked = {
        o
        for c in git(
            repo, "log", "--format=%H", "-F", "--grep=(cherry picked from commit", branch
        ).split()
        if not _is_empty(repo, c)
        for o in picked_from(repo, c)
    }  # a decline carries nothing
    hits = [
        is_ancestor(repo, c, branch) or any(c.startswith(p) for p in picked)
        for c in introducers
    ]
    if all(hits):
        return "relevant"
    if not any(hits):
        return "not-relevant"
    return "partial"


def _minus_path(line):
    p = line[4:].rstrip("\t")  # git tab-suffixes paths with spaces
    if p.startswith('"'):  # C-quoted (", \, control chars): unquote to the raw bytes
        p = ast.literal_eval("b" + p).decode()
    return None if p == "/dev/null" else p[2:]


def _introducers(repo, fix_sha):
    parent, introducers, path, header = f"{fix_sha}^", set(), None, False
    diff = git(
        repo,
        "-c",
        "core.quotePath=false",
        "diff",
        "-U0",
        "--no-renames",
        "--src-prefix=a/",
        "--dst-prefix=b/",
        parent,
        fix_sha,
    )
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            path, header = None, True
        # Only in the file header: `--- x` in a hunk is content.
        elif header and line.startswith("--- "):
            path = _minus_path(line)
        elif line.startswith("@@"):
            header = False
        m = re.match(r"@@ -(\d+)(?:,(\d+))? ", line)
        if m and path and m.group(2) != "0":
            start, n = int(m.group(1)), int(m.group(2) or 1)
            blame = git(
                repo, "blame", "--porcelain", "-L", f"{start},+{n}", parent, "--", path
            )
            introducers |= set(re.findall(r"^([0-9a-f]{40}) \d+ \d+", blame, re.M))
    return introducers


if __name__ == "__main__":  # for workflow inputs: relmgr.py line|vtag VALUE
    import sys

    try:
        print({"line": line, "vtag": vtag}[sys.argv[1]](sys.argv[2]))
    except ValueError as e:
        sys.exit(f"::error::{e}")
