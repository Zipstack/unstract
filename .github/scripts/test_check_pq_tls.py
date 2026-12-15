import contextlib
import io
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import check_pq_tls as c


class Versions(unittest.TestCase):
    def test_at_least(self):
        self.assertTrue(c.at_least("2.9.11", "2.9.11"))
        self.assertTrue(c.at_least("2.9.13", "2.9.11"))
        self.assertTrue(c.at_least("3.0", "2.9.11"))
        self.assertTrue(c.at_least("1.83.0", "1.83"))
        self.assertTrue(c.at_least("1.83.0.post1", "1.83"))
        self.assertTrue(c.at_least("1.83.0+cu118", "1.83"))
        self.assertFalse(c.at_least("1.83.0rc1+cu118", "1.83"))
        self.assertFalse(c.at_least("2.9.10", "2.9.11"))
        self.assertFalse(c.at_least("2.9", "2.9.11"))
        self.assertFalse(c.at_least("1.82.99", "1.83"))
        self.assertFalse(c.at_least("1.83.0rc1", "1.83"))
        self.assertFalse(c.at_least("not-a-version", "1.83"))


class Dockerfiles(unittest.TestCase):
    def check(self, text):
        return c.check_dockerfile("Dockerfile", text)

    def test_trixie_passes(self):
        for image in (
            "python:3.12-slim-trixie",
            "python:3.12.16-slim-trixie",
            "python:3.13-trixie",
            "docker.io/library/python:3.12-slim-trixie@sha256:" + "a" * 64,
            "--platform=linux/amd64 python:3.12-slim-trixie",
        ):
            with self.subTest(image=image):
                self.assertEqual(self.check(f"FROM {image} AS base\n"), [])

    def test_other_releases_fail(self):
        for image in (
            "python:3.12.9-slim",
            "python:3.12-slim",
            "python:3.12-slim-bookworm",
            "python:3.12-alpine",
            "python",
            "registry.example.com:5000/mirror/python:3.12-slim",
            "registry.example.com:5000/python",
            "python:3.12-slim@sha256:" + "a" * 64,
        ):
            with self.subTest(image=image):
                findings = self.check(f"# base\n\nFROM {image}\nRUN true\n")
                self.assertEqual(len(findings), 1)
                self.assertEqual(findings[0].line, 3)
                self.assertIn("only -trixie tags are allowed", findings[0].message)

    def test_tab_after_the_keyword(self):
        self.assertEqual(len(self.check("FROM\tpython:3.12-slim\n")), 1)
        self.assertEqual(self.check("ARG\tT=3.12-slim-trixie\nFROM\tpython:${T}\n"), [])

    def test_quoted_image_message_names_the_quotes(self):
        findings = self.check('FROM "python:3.12-slim"\n')
        self.assertIn("without quotes or escapes", findings[0].message)

    def test_trixie_must_be_a_tag_token(self):
        self.assertEqual(len(self.check("FROM python:3.12-slim-nottrixie\n")), 1)

    def test_stages_scratch_and_non_python_images_are_ignored(self):
        text = (
            "FROM python:3.12-slim-trixie AS base\n"
            "FROM base AS production\n"
            "FROM BASE AS other\n"
            "FROM nginx:1.30-alpine\n"
            "FROM oven/bun:1-alpine\n"
            "FROM scratch\n"
            "FROM ghcr.io/example/python-tools:1.0\n"
        )
        self.assertEqual(self.check(text), [])

    def test_global_arg_defaults_are_expanded(self):
        good = "ARG PY=3.12\nFROM python:${PY}-slim-trixie\n"
        bad = "ARG IMAGE=python:3.12-slim\nFROM $IMAGE\n"
        self.assertEqual(self.check(good), [])
        self.assertEqual(
            self.check("ARG IMAGE=python:3.12-slim-trixie\nFROM $IMAGE\n"), []
        )
        findings = self.check(bad)
        self.assertEqual(len(findings), 1)
        self.assertIn("not on an allowed Debian release", findings[0].message)

    def test_unexpandable_forms_are_refused(self):
        for text in (
            "ARG B\nFROM ${B:?set it}\n",
            "ARG B=python:3.12-slim-trixie\nFROM ${B%x}\n",
            "ARG T=3.12-slim-trixie-bookworm\nFROM python:${T%-trixie-bookworm}\n",
            "ARG U\nFROM python:${T:-3.12-slim-trixie-${U}}\n",
            "ARG U\nFROM python:${T:-3.12-slim-trixie-$U}\n",
            "FROM ${B:+python:3.12-slim}\n",
            "ARG T=3.12-slim\nFROM python:${T:-${U}-trixie-x}\n",
            'FROM "python:3.12-slim"\n',
            "FROM 'python:3.12-slim'\n",
            'ARG T=3.12-slim\nFROM "python:${T}"\n',
            "FROM pyth\\on:3.12-slim\n",
        ):
            with self.subTest(text=text):
                findings = self.check(text)
                self.assertEqual(len(findings), 1)
                self.assertIn("cannot verify", findings[0].message)

    def test_byte_order_mark_does_not_hide_the_first_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Dockerfile").write_bytes(b"\xef\xbb\xbfFROM python:3.12-slim\n")
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            subprocess.run(["git", "-C", str(root), "add", "."], check=True)
            findings, _ = c.check_tree(root)
            self.assertEqual([f.line for f in findings], [1])

    def test_only_args_before_the_first_from_feed_from(self):
        # Docker expands FROM from global ARGs; one declared inside a stage doesn't.
        text = (
            "ARG TAG=3.12-slim-trixie\nFROM python:${TAG}\n"
            "ARG TAG=3.12-slim\nFROM python:${TAG}\n"
        )
        self.assertEqual(self.check(text), [])

    def test_arg_default_forms(self):
        ok = "FROM python:3.12-slim-trixie\n"
        for text in (
            "ARG T\nFROM python:${T:-3.12-slim-trixie}\n",
            "ARG T=\nFROM python:${T:-3.12-slim-trixie}\n",
            "ARG T=3.12-slim-trixie\nFROM python:${T:-3.12-slim}\n",
            "ARG T=3.12-slim-trixie\nFROM python:${T-3.12-slim}\n",
            "FROM python:${T-3.12-slim-trixie}\n",
            "ARG T=x\nFROM python:3.12-slim${T:+-trixie}\n",
            "ARG T=\nFROM python:3.12-slim-trixie${T:+-x}\n",
            "ARG T=\nFROM python:3.12-slim-${T+trixie}\n",
            ok,
        ):
            with self.subTest(text=text):
                self.assertEqual(self.check(text), [])
        for text in (
            "ARG T=\nFROM python:${T-3.12-slim-trixie}\n",
            "ARG T=3.12-slim\nFROM python:${T:-3.12-slim-trixie}\n",
            "ARG T=\nFROM python:3.12-slim${T:+-trixie}\n",
            "FROM python:3.12-slim${T+-trixie}\n",
        ):
            with self.subTest(text=text):
                self.assertEqual(len(self.check(text)), 1)

    def test_arg_without_default_cannot_be_verified(self):
        findings = self.check("ARG BASE\nFROM ${BASE}\n")
        self.assertEqual(len(findings), 1)
        self.assertIn("cannot verify", findings[0].message)

    def test_a_stage_named_python_is_a_stage(self):
        text = "FROM python:3.12-slim-trixie AS python\nFROM python\n"
        self.assertEqual(self.check(text), [])
        # ...but only from the next FROM on: this one still pulls python.
        self.assertEqual(len(self.check("FROM python AS python\n")), 1)
        # Stage names match case-insensitively, as Docker does.
        text = "FROM python:3.12-slim-trixie AS python\nFROM PYTHON\n"
        self.assertEqual(self.check(text), [])
        text = "FROM python:3.12-slim-trixie as python\nFROM python\n"
        self.assertEqual(self.check(text), [])

    def test_comment_inside_a_continued_instruction(self):
        findings = self.check("FROM \\\n# the base\n  python:3.12-slim\n")
        self.assertEqual([f.line for f in findings], [1])
        text = "FROM \\\n# the base\n  python:3.12-slim-trixie\n"
        self.assertEqual(self.check(text), [])

    def test_blank_line_inside_a_continued_instruction(self):
        findings = self.check("FROM \\\n\n  python:3.12-slim\nRUN true\n")
        self.assertEqual([f.line for f in findings], [1])

    def test_continued_from_line(self):
        findings = self.check("FROM \\\n  python:3.12-slim \\\n  AS base\n")
        self.assertEqual([f.line for f in findings], [1])

    def test_continuation_joins_without_a_space(self):
        # Docker reads this image as python:3.12-slim-bookworm.
        findings = self.check("FROM pyth\\\non:3.12-slim-bookworm\n")
        self.assertEqual([f.line for f in findings], [1])
        self.assertIn("python:3.12-slim-bookworm", findings[0].message)
        self.assertEqual(self.check("FROM python:3.12-slim-\\\ntrixie\n"), [])
        # Same at end of file, and an indented instruction still counts.
        findings = self.check("FROM pyth\\\non:3.12-slim-bookworm \\\n")
        self.assertIn("python:3.12-slim-bookworm", findings[0].message)
        self.assertEqual(len(self.check("  FROM python:3.12-slim\n")), 1)

    def test_continuation_at_end_of_file(self):
        findings = self.check("FROM \\\n  python:3.12-slim \\\n")
        self.assertEqual([f.line for f in findings], [1])

    def test_quoted_arg_default_is_unquoted(self):
        for quote in ('"', "'"):
            with self.subTest(quote=quote):
                text = f"ARG T={quote}3.12-slim-trixie{quote}\nFROM python:${{T}}\n"
                self.assertEqual(self.check(text), [])

    def test_dockerfile_names(self):
        for path in (
            "Dockerfile",
            "tools/x/Dockerfile",
            "docker/backend.Dockerfile",
            "Dockerfile.dev",
            "Dockerfile-dev",
            "dev-Dockerfile",
            "Containerfile",
            "app.Containerfile",
            "Containerfile.prod",
        ):
            self.assertTrue(c.is_dockerfile(path), path)
        for path in (
            "docker/backend.Dockerfile.dockerignore",
            "app.Containerfile.containerignore",
            "dockerfile_utils.py",
            "Dockerfiles",
            "mycontainerfile",
            "README.md",
            ".github/workflows/lint-dockerfile.yml",
            "dockerfile-lint.json",
            "docs/Dockerfile-guide.md",
            "requirements-dockerfile.txt",
        ):
            self.assertFalse(c.is_dockerfile(path), path)


LOCK = """version = 1
revision = 1

[[package]]
name = "grpcio"
version = "{grpc}"
source = {{ registry = "https://pypi.org/simple" }}

[[package]]
name = "psycopg2-binary"
version = "{pg}"
source = {{ registry = "https://pypi.org/simple" }}

[[package]]
name = "requests"
version = "2.0.0"
source = {{ registry = "https://pypi.org/simple" }}
"""


class Locks(unittest.TestCase):
    def test_at_floor_passes(self):
        self.assertEqual(
            c.check_uv_lock("uv.lock", LOCK.format(grpc="1.83.0", pg="2.9.11")), []
        )

    def test_below_floor_fails_with_line(self):
        findings = c.check_uv_lock("uv.lock", LOCK.format(grpc="1.78.0", pg="2.9.9"))
        self.assertEqual([f.line for f in findings], [5, 10])
        self.assertIn("grpcio 1.78.0", findings[0].message)
        self.assertIn("psycopg2-binary 2.9.9", findings[1].message)

    def test_unparseable_lock_is_reported(self):
        self.assertEqual(len(c.check_uv_lock("uv.lock", "[[package]\n")), 1)


class Pyprojects(unittest.TestCase):
    def check(self, deps, extra=""):
        text = (
            "[project]\nname = 'x'\ndependencies = [\n"
            + "".join(f'  "{d}",\n' for d in deps)
            + "]\n"
            + extra
        )
        return c.check_pyproject("pyproject.toml", text)

    def test_floors_met(self):
        for dep in (
            "psycopg2-binary==2.9.13",
            "psycopg2-binary===2.9.13",
            "psycopg2-binary>=2.9.11",
            "psycopg2-binary>=2.9.11,<3",
            "psycopg2_binary~=2.9.11",
            "grpcio>=1.83.0",
            "grpcio[protobuf]>=1.83 ; python_version >= '3.11'",
            "requests>=1",
            "grpcio>1.83",
        ):
            with self.subTest(dep=dep):
                self.assertEqual(self.check([dep]), [])

    def test_floors_missed(self):
        for dep in (
            "psycopg2-binary==2.9.9",
            "psycopg2_binary==2.9.9",
            "Grpcio>=1.60",
            "grpcio>1.82",
            "psycopg2-binary~=2.9",
            "psycopg2-binary",
            "psycopg2-binary<3",
            "psycopg2-binary==2.9.*",
            "grpcio>=1.60.0",
            "grpcio!=1.83.0",
            "grpcio @ https://example.com/grpcio.whl",
        ):
            with self.subTest(dep=dep):
                findings = self.check([dep])
                self.assertEqual(len(findings), 1)
                self.assertEqual(findings[0].line, 4)

    def test_direct_url_says_it_cannot_be_checked(self):
        for dep in (
            "grpcio @ https://example.com/grpcio-1.83.0.whl",
            "psycopg2-binary@ file:///wheels/psycopg2_binary-2.9.13.whl",
            "grpcio@https://example.com/grpcio-1.83.0.whl",
        ):
            with self.subTest(dep=dep):
                (finding,) = self.check([dep])
                self.assertIn("is a direct URL", finding.message)
                self.assertNotIn("allows", finding.message)
        (finding,) = self.check(["grpcio>=1.60"])
        self.assertNotIn("direct URL", finding.message)

    def test_groups_and_uv_tables_are_checked(self):
        extra = (
            "[project.optional-dependencies]\npg = ['psycopg2-binary==2.9.9']\n"
            "[dependency-groups]\ndev = ['grpcio>=1.0', {include-group = 'pg'}]\n"
            "[tool.uv]\noverride-dependencies = ['grpcio==1.70']\n"
        )
        self.assertEqual(len(self.check([], extra)), 3)

    def test_uv_dev_and_constraint_lists_are_checked(self):
        extra = (
            "[tool.uv]\ndev-dependencies = ['grpcio>=1.0']\n"
            "constraint-dependencies = ['psycopg2-binary<3']\n"
        )
        findings = self.check([], extra)
        self.assertEqual([f.line for f in findings], [6, 7])

    def test_unparseable_pyproject_is_reported(self):
        findings = c.check_pyproject("pyproject.toml", "[project\n")
        self.assertEqual(len(findings), 1)
        self.assertIn("cannot parse", findings[0].message)


class RequirementsTxt(unittest.TestCase):
    def check(self, text):
        return c.check_requirements_txt("requirements.txt", text)

    def test_floors_met_and_options_skipped(self):
        text = (
            "# tools\n"
            "-e file:/unstract/sdk1[aws]\n"
            "-r other.txt\n"
            "--index-url https://example.invalid/simple\n"
            "httpx<0.29\n"
            "psycopg2-binary>=2.9.11  # PQ floor\n"
            "psycopg2_binary==2.9.13 \\\n"
            "    --hash=sha256:def\n"
            "grpcio==1.83.0 --hash=sha256:abc \\\n"
            "    --hash=sha256:abc\n"
            "\n"
        )
        self.assertEqual(self.check(text), [])

    def test_continued_requirement_is_joined(self):
        self.assertEqual(self.check("grpcio>=1.60, \\\n    >=1.83\n"), [])
        findings = self.check("-e file:/x\ngrpcio>=1.60, \\\n    <2\n")
        self.assertEqual([f.line for f in findings], [2])

    def test_floors_missed(self):
        text = "-e file:/x\npsycopg2-binary<2.9.10\ngrpcio  # no bound\n"
        findings = self.check(text)
        self.assertEqual([f.line for f in findings], [2, 3])
        self.assertIn("allows psycopg2-binary below 2.9.11", findings[0].message)

    def test_file_names(self):
        for name, matches in (
            ("requirements.txt", True),
            ("requirements-dev.txt", True),
            ("requirements.in", False),
            ("requirements.txt.orig", False),
            ("dev-requirements.txt", False),
        ):
            with self.subTest(name=name):
                self.assertEqual(bool(c.REQUIREMENTS_NAME.match(name)), matches)


class Annotations(unittest.TestCase):
    def test_message_and_path_are_escaped(self):
        finding = c.Finding("a,b:c.Dockerfile", 3, "100%: bad,\nnext\rline")
        self.assertEqual(
            finding.annotation(),
            "::error file=a%2Cb%3Ac.Dockerfile,line=3::100%25: bad,%0Anext%0Dline",
        )


class Tree(unittest.TestCase):
    def test_not_a_git_tree_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "Dockerfile").write_text("FROM python:3.12-slim\n")
            with self.assertRaises(c.CheckError):
                c.check_tree(Path(tmp))
            self.assertEqual(c.main(["--root", tmp]), 2)

    def test_git_missing_is_an_error(self):
        with mock.patch.object(c.subprocess, "run", side_effect=OSError("no git")):
            with self.assertRaisesRegex(c.CheckError, "cannot run git"):
                c.tracked_files(Path("."))

    def test_dangling_symlink_is_a_finding(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pyproject.toml").write_text("[project]\nname='x'\n")
            (root / "Dockerfile").symlink_to("missing")
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            subprocess.run(["git", "-C", str(root), "add", "."], check=True)
            findings, checked = c.check_tree(root)
            self.assertEqual([f.path for f in findings], ["Dockerfile"])
            self.assertIn("does not resolve", findings[0].message)
            self.assertEqual(checked, 1)

    def test_nothing_to_check_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "README.md").write_text("x\n")
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            subprocess.run(["git", "-C", str(root), "add", "."], check=True)
            self.assertEqual(c.check_tree(root), ([], 0))
            self.assertEqual(c.main(["--root", str(root)]), 2)

    def test_unreadable_file_is_a_finding(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Dockerfile").write_bytes(b"FROM \xff\n")
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            subprocess.run(["git", "-C", str(root), "add", "."], check=True)
            findings, _ = c.check_tree(root)
            self.assertEqual(len(findings), 1)
            self.assertIn("cannot read", findings[0].message)

    def test_check_tree_and_main(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docker").mkdir()
            (root / "docker" / "app.Dockerfile").write_text(
                "FROM python:3.12-slim-trixie\n"
            )
            (root / "uv.lock").write_text(LOCK.format(grpc="1.83.0", pg="2.9.13"))
            (root / "pyproject.toml").write_text(
                "[project]\nname='x'\ndependencies=['grpcio>=1.83']\n"
            )
            (root / "tool").mkdir()
            (root / "tool" / "requirements.txt").write_text("-e file:/sdk\n")
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            subprocess.run(["git", "-C", str(root), "add", "."], check=True)
            self.assertEqual(c.check_tree(root), ([], 4))
            self.assertEqual(c.main(["--root", str(root)]), 0)

            (root / "docker" / "app.Dockerfile").write_text("FROM python:3.12.9-slim\n")
            (root / "untracked.Dockerfile").write_text("FROM python:3.11\n")
            (root / "uv.lock").unlink()  # tracked but deleted: skipped
            (root / "tool" / "requirements.txt").write_text("psycopg2-binary<2.9.10\n")
            findings, checked = c.check_tree(root)
            self.assertEqual(
                [f.path for f in findings],
                ["docker/app.Dockerfile", "tool/requirements.txt"],
            )
            self.assertEqual(checked, 3)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(c.main(["--root", str(root)]), 1)
            self.assertIn("::error file=docker/app.Dockerfile,line=1::", out.getvalue())


if __name__ == "__main__":
    unittest.main()
