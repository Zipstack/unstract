#!/usr/bin/env python3
"""Fail when an image or a dependency would drop hybrid post-quantum TLS.

Two rules, checked over every file git tracks under the repository root:

1. A Dockerfile (or Containerfile) stage built `FROM python:<tag>` must use a
   tag on a Debian release in ALLOWED_DEBIAN_RELEASES (for example
   `3.12-slim-trixie`). Debian trixie ships OpenSSL 3.5, whose default TLS
   client offers the hybrid X25519MLKEM768 key exchange; bookworm ships
   OpenSSL 3.0, which does not. A tag with no release name, such as
   `3.12-slim`, floats to whatever release Docker Hub picks next, so it is
   refused too.
2. Packages that bundle their own TLS library must stay at or above the release
   that first offers the hybrid group (FLOORS). Every resolved version in a
   `uv.lock` is checked, and so is every direct requirement in a
   `pyproject.toml` or a `requirements*.txt` (images that `pip install` one
   have no lock file): its lower bound must be the floor or higher. A
   `name @ <url>` requirement has no version to compare, so it is refused too.

Known limits:
- Rule 1 checks images whose name (the last part of the path) is `python`,
  from any registry. An image that carries Python under another name (uv,
  distroless) is not checked.
- A requirements line that does not start with a package name, such as a
  bare URL or `-e git+https://...#egg=grpcio`, is not checked.
- Dockerfile heredocs (`RUN <<EOT ... EOT`) are not parsed: a body line that
  looks like an instruction is read as one. That can refuse a Dockerfile that
  is fine, or let a later `FROM` go unchecked by taking it for a stage that a
  body line named.

Standard library only, so CI runs it with any Python 3.11+.
Exit status: 0 when clean; 1 when anything is refused or a tracked file cannot
be read; 2 when the check could not run at all (git is missing or failed, or
there is no Dockerfile, uv.lock, pyproject.toml or requirements file to check).
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

# Append a codename here once its Debian release is the base of the official
# python images and ships OpenSSL 3.5 or later.
ALLOWED_DEBIAN_RELEASES = ("trixie",)

# Package name (PEP 503 normalised) -> (lowest allowed version, why).
FLOORS = {
    "psycopg2-binary": (
        "2.9.11",
        "first release whose bundled libpq/OpenSSL offers hybrid post-quantum TLS",
    ),
    "grpcio": (
        "1.83",
        "first release whose bundled BoringSSL offers hybrid post-quantum TLS",
    ),
}

DOCKERFILE_NAME = re.compile(r"(^|[.-])(docker|container)file($|[.-])", re.IGNORECASE)
# Names that match DOCKERFILE_NAME but are not Dockerfiles: ignore files, and
# docs, configs and requirements files that name one (`lint-dockerfile.yml`).
NOT_DOCKERFILE_SUFFIXES = (
    ".dockerignore",
    ".containerignore",
    ".md",
    ".txt",
    ".yml",
    ".yaml",
    ".json",
    ".toml",
    ".py",
    ".sh",
)
REQUIREMENTS_NAME = re.compile(r"^requirements.*\.txt$")
LOWER_BOUND_OPS = {">=", ">", "==", "===", "~="}


@dataclass(frozen=True)
class Finding:
    """One refused line, reported as a GitHub Actions error annotation."""

    path: str
    line: int
    message: str

    def annotation(self) -> str:
        """The `::error` workflow command for this finding."""
        path = _escape(self.path, property_value=True)
        return f"::error file={path},line={self.line}::{_escape(self.message)}"


def _escape(value: str, property_value: bool = False) -> str:
    """Escape a workflow-command message or property value."""
    value = value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    if property_value:
        value = value.replace(":", "%3A").replace(",", "%2C")
    return value


# --- versions ---------------------------------------------------------------

_RELEASE = re.compile(r"v?(\d+(?:\.\d+)*)")
_PRE = re.compile(r"(a|b|c|rc|alpha|beta|pre|preview|dev)\d*", re.IGNORECASE)


def _release(version: str) -> tuple[tuple[int, ...], bool] | None:
    """(release segment, is_prerelease), or None when it is not a version."""
    version = version.strip()
    match = _RELEASE.match(version)
    if not match:
        return None
    parts = tuple(int(p) for p in match.group(1).split("."))
    # A local label (`+cu118`) is not part of the version's ordering.
    suffix = version[match.end() :].split("+", 1)[0]
    return parts, bool(_PRE.search(suffix))


def at_least(version: str, floor: str) -> bool:
    """True when `version` is `floor` or a later release.

    A pre-release of the floor itself (1.83.0rc1) is below it, as in PEP 440.
    A string that does not parse as a version is not at least anything.
    """
    have, want = _release(version), _release(floor)
    if have is None or want is None:
        return False
    width = max(len(have[0]), len(want[0]))
    a = have[0] + (0,) * (width - len(have[0]))
    b = want[0] + (0,) * (width - len(want[0]))
    if a != b:
        return a > b
    return not have[1]


def normalise(name: str) -> str:
    """PEP 503 normalised project name."""
    return re.sub(r"[-_.]+", "-", name).lower()


# --- files ------------------------------------------------------------------


class CheckError(Exception):
    """The check could not run, so its silence would prove nothing."""


def tracked_files(root: Path) -> list[str]:
    """Paths git tracks under root, relative to it."""
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z"],
            check=False,
            capture_output=True,
        )
    except OSError as exc:
        raise CheckError(f"cannot run git: {exc}") from exc
    if result.returncode != 0:
        stderr = result.stderr.decode(errors="replace").strip()
        raise CheckError(f"git ls-files failed in {root}: {stderr}")
    return sorted(p for p in result.stdout.decode().split("\0") if p)


def is_dockerfile(path: str) -> bool:
    """True for Dockerfile or Containerfile, alone or joined by `.` or `-`.

    So `backend.Dockerfile`, `Dockerfile.dev`, `Dockerfile-dev` and
    `app.Containerfile` count. Their `.dockerignore` and `.containerignore`
    files do not, nor do names with a docs, config or script suffix, such as
    `lint-dockerfile.yml` or `requirements-dockerfile.txt`.
    """
    name = os.path.basename(path)
    if name.lower().endswith(NOT_DOCKERFILE_SUFFIXES):
        return False
    return bool(DOCKERFILE_NAME.search(name))


# --- rule 1: Dockerfile base images -----------------------------------------


def _logical_lines(text: str) -> Iterator[tuple[int, str]]:
    """Instructions with backslash continuations joined, comments dropped.

    Blank and comment lines are skipped everywhere, including inside a
    continued instruction, as Docker does. Docker and pip both drop the
    line-continuation backslash and the newline without adding a space, so a
    line split inside an image name still names that image; the pieces are
    joined the same way.
    """
    start, buf = 0, []
    for number, raw in enumerate(text.splitlines(), 1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if not buf:
            start = number
        piece = raw.rstrip()
        if piece.endswith("\\"):
            buf.append(piece[:-1])
            continue
        buf.append(piece)
        yield start, "".join(buf).strip()
        buf = []
    if buf:
        yield start, "".join(buf).strip()


_ARG_REF = re.compile(
    r"\$\{([A-Za-z_]\w*)(?:(:?[-+])([^}]*))?\}|\$([A-Za-z_]\w*)", re.ASCII
)


def _expand(match: re.Match[str], args: dict[str, str]) -> str | None:
    """One $VAR / ${VAR} / ${VAR:-word} / ${VAR:+word}; None if unknowable."""
    name = match.group(1) or match.group(4)
    op, word = match.group(2), match.group(3)
    value = args.get(name)
    if not op:
        return value
    # `:-` / `:+` treat an empty value as unset; `-` / `+` do not.
    is_set = value is not None and (value != "" or not op.startswith(":"))
    if op.endswith("-"):
        return value if is_set else word
    return word if is_set else ""


# Every character an image reference (registry, path, tag, digest) can hold.
_IMAGE_REF = re.compile(r"[A-Za-z0-9._/:@-]+")


def _substitute(image: str, args: dict[str, str]) -> str | None:
    """Expand ARG references from global ARG defaults.

    None when the result is not a plain image reference: an ARG with no
    default, a form this parser does not handle (`${A:?}`, `${A%x}`, a nested
    reference), quotes or escapes (which Docker strips and this does not), or
    an image that expands to nothing.
    """
    parts, end = [], 0
    for match in _ARG_REF.finditer(image):
        value = _expand(match, args)
        if value is None:
            return None
        parts += [image[end : match.start()], value]
        end = match.end()
    result = "".join(parts) + image[end:]
    return result if _IMAGE_REF.fullmatch(result) else None


def split_image(image: str) -> tuple[str, str | None]:
    """('registry/path/name', tag or None) with any @digest removed."""
    image = image.split("@", 1)[0]
    slash = image.rfind("/")
    colon = image.rfind(":")
    if colon > slash:
        return image[:colon], image[colon + 1 :]
    return image, None


def _base_image_problem(raw_image: str, image: str | None) -> str | None:
    """Why a non-stage FROM image is refused, or None when it is fine."""
    if image is None:
        return (
            f"cannot verify base image '{raw_image}': it does not expand to a "
            "plain image reference. Write it without quotes or escapes, give "
            "each ARG it uses a default before the first FROM, and use only "
            "$VAR, ${VAR}, ${VAR-x}, ${VAR:-x}, ${VAR+x} or ${VAR:+x} forms."
        )
    name, tag = split_image(image)
    if name.rsplit("/", 1)[-1].lower() != "python":
        return None
    tokens = (tag or "").lower().split("-")
    if any(release in tokens for release in ALLOWED_DEBIAN_RELEASES):
        return None
    allowed = ", ".join(f"-{r}" for r in ALLOWED_DEBIAN_RELEASES)
    return (
        f"base image '{image}' is not on an allowed Debian release: only "
        f"{allowed} tags are allowed. Use a tag such as python:3.12-slim-trixie: "
        "other releases may ship an OpenSSL without hybrid post-quantum TLS, "
        "and a tag with no release name does not say which one it is."
    )


def _arg_defaults(rest: str) -> dict[str, str]:
    """`ARG A=1 B` -> {"A": "1"}: only declarations that carry a default."""
    defaults = {}
    for decl in rest.split():
        name, eq, default = decl.partition("=")
        if eq:
            defaults[name] = default.strip("\"'")
    return defaults


def _from_problem(rest: str, args: dict[str, str], stages: set[str]) -> str | None:
    """Check one FROM instruction; records its stage name in `stages`."""
    words = [w for w in rest.split() if not w.startswith("--")]
    if not words:
        return None
    image = _substitute(words[0], args)
    problem = None
    # A stage name only counts from the next FROM on: `FROM python AS python`
    # still pulls the python image.
    if image is None or image.lower() not in stages | {"scratch"}:
        problem = _base_image_problem(words[0], image)
    if len(words) >= 3 and words[1].upper() == "AS":
        stages.add(words[2].lower())
    return problem


def check_dockerfile(path: str, text: str) -> list[Finding]:
    """Findings for every python base image not on an allowed Debian release.

    A FROM whose image cannot be fully expanded from the file's global ARG
    defaults is refused too, whatever image it names: the base it pulls
    cannot be known.
    """
    findings: list[Finding] = []
    global_args: dict[str, str] = {}
    stages: set[str] = set()
    seen_from = False
    for line, instruction in _logical_lines(text):
        # Docker splits the keyword off at any whitespace, a tab included.
        keyword, _, rest = instruction.replace("\t", " ").partition(" ")
        keyword = keyword.upper()
        if keyword == "ARG" and not seen_from:
            global_args.update(_arg_defaults(rest))
        elif keyword == "FROM":
            seen_from = True
            problem = _from_problem(rest, global_args, stages)
            if problem:
                findings.append(Finding(path, line, problem))
    return findings


# --- rule 2: dependency floors ----------------------------------------------


def _line_of(text: str, needle: str) -> int:
    index = text.find(needle)
    return text.count("\n", 0, index) + 1 if index >= 0 else 1


def check_uv_lock(path: str, text: str) -> list[Finding]:
    """Findings for every locked FLOORS package below its floor."""
    findings: list[Finding] = []
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        return [Finding(path, 1, f"cannot parse lock file: {exc}")]
    for package in data.get("package", []):
        name = normalise(str(package.get("name", "")))
        if name not in FLOORS:
            continue
        floor, why = FLOORS[name]
        version = str(package.get("version", ""))
        if not at_least(version, floor):
            needle = f'name = "{package.get("name")}"\nversion = "{version}"'
            findings.append(
                Finding(
                    path,
                    _line_of(text, needle),
                    f"{name} {version} is locked; it must be {floor} or later "
                    f"({why}). Relock with `uv lock --upgrade-package {name}`.",
                )
            )
    return findings


_REQ = re.compile(
    r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*(.*)$", re.DOTALL
)
_CLAUSE = re.compile(r"^\s*(~=|===|==|!=|<=|>=|<|>)\s*([^\s,]+)\s*$")


def requirement_floor_ok(spec: str, floor: str) -> bool:
    """True when a requirement's specifier excludes every version below floor."""
    spec = spec.split(";", 1)[0].strip().strip("()").strip()
    if not spec:
        return False
    for clause in spec.split(","):
        match = _CLAUSE.match(clause)
        if not match:
            continue  # a clause this check cannot read: it sets no floor
        op, version = match.groups()
        if op in LOWER_BOUND_OPS and at_least(version.rstrip(".*"), floor):
            return True
    return False


def _requirements(data: dict) -> Iterator[str]:
    project = data.get("project", {})
    yield from project.get("dependencies", [])
    for group in project.get("optional-dependencies", {}).values():
        yield from group
    for group in data.get("dependency-groups", {}).values():
        yield from (item for item in group if isinstance(item, str))
    uv = data.get("tool", {}).get("uv", {})
    uv_lists = ("dev-dependencies", "constraint-dependencies", "override-dependencies")
    for key in uv_lists:
        yield from uv.get(key, [])


def check_pyproject(path: str, text: str) -> list[Finding]:
    """Findings for every direct FLOORS requirement not held at or above its floor."""
    findings: list[Finding] = []
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        return [Finding(path, 1, f"cannot parse pyproject.toml: {exc}")]
    for requirement in _requirements(data):
        if isinstance(requirement, str):
            problem = _requirement_problem(requirement)
            if problem:
                findings.append(Finding(path, _line_of(text, requirement), problem))
    return findings


def check_requirements_txt(path: str, text: str) -> list[Finding]:
    """Findings for every FLOORS requirement in a pip requirements file.

    Option lines (`-r`, `-e`, `--index-url`, ...) do not parse as a requirement
    and are skipped, so a file pulled in with `-r` is checked only if it is
    tracked and named like one too.
    """
    findings: list[Finding] = []
    # Continued lines are joined first; a finding names the line it starts on.
    for number, line in _logical_lines(text):
        # Drop a trailing comment and per-requirement options such as --hash.
        requirement = re.split(r"\s#|\s--", " " + line)[0].strip()
        problem = _requirement_problem(requirement)
        if problem:
            findings.append(Finding(path, number, problem))
    return findings


def _requirement_problem(requirement: str) -> str | None:
    """Why a PEP 508 requirement does not hold a FLOORS package at or above its floor."""
    match = _REQ.match(requirement)
    if not match:
        return None
    name = normalise(match.group(1))
    if name not in FLOORS:
        return None
    floor, why = FLOORS[name]
    if match.group(2).strip().startswith("@"):
        return (
            f"requirement '{requirement}' is a direct URL, so the {name} version "
            f"cannot be checked against its floor {floor} ({why}). Declare it "
            f"as '{name}>={floor}' or a pin at or above it."
        )
    if requirement_floor_ok(match.group(2), floor):
        return None
    return (
        f"requirement '{requirement}' allows {name} below {floor} ({why}). "
        f"Declare it as '{name}>={floor}' or a pin at or above it."
    )


# --- driver -----------------------------------------------------------------


def check_tree(root: Path) -> tuple[list[Finding], int]:
    """Run every rule over the files git tracks under root.

    Returns the findings and how many files were checked.
    """
    findings: list[Finding] = []
    checked = 0
    for rel in tracked_files(root):
        name = os.path.basename(rel)
        if is_dockerfile(rel):
            checker = check_dockerfile
        elif name == "uv.lock":
            checker = check_uv_lock
        elif name == "pyproject.toml":
            checker = check_pyproject
        elif REQUIREMENTS_NAME.match(name):
            checker = check_requirements_txt
        else:
            continue
        try:
            # utf-8-sig: tolerate a byte-order mark.
            text = (root / rel).read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            if (root / rel).is_symlink():
                findings.append(Finding(rel, 1, "tracked symlink does not resolve"))
            continue  # otherwise tracked but deleted in the work tree
        except (OSError, UnicodeDecodeError) as exc:
            findings.append(Finding(rel, 1, f"cannot read file: {exc}"))
            continue
        checked += 1
        findings.extend(checker(rel, text))
    return findings, checked


def main(argv: list[str] | None = None) -> int:
    """Print findings as annotations; return the process exit status."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="repository root")
    args = parser.parse_args(argv)
    try:
        findings, checked = check_tree(args.root.resolve())
    except CheckError as exc:
        print(f"::error::{_escape(str(exc))}")
        return 2
    for finding in findings:
        print(finding.annotation())
    if findings:
        print(f"{len(findings)} problem(s) found.", file=sys.stderr)
        return 1
    if checked == 0:
        print(
            "::error::no Dockerfile, uv.lock, pyproject.toml or requirements file "
            "found to check"
        )
        return 2
    print(
        f"Checked {checked} file(s): Python base images and TLS-bundling "
        "dependency floors are all OK."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
