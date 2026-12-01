"""UN-4715: the LocalStorage connector is physically rooted at its `path`.

It used to hand back a bare `LocalFileSystem()`, so whatever path a caller
passed reached the backend's real filesystem. These run against a real
temporary directory, not mocks, so a check that only looks right on paper
still fails here.
"""

import os
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from unstract.connectors.exceptions import ConnectorError, PathOutsideRootError
from unstract.connectors.filesystems.local_storage.local_storage import (
    LocalStorageFS,
    RootedLocalFileSystem,
)


class TestRootedLocalFileSystem(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        base = os.path.realpath(self._tmp.name)
        self.root = os.path.join(base, "root")
        self.outside = os.path.join(base, "outside")
        os.makedirs(os.path.join(self.root, "docs"))
        os.makedirs(self.outside)
        with open(os.path.join(self.root, "docs", "a.txt"), "w") as f:
            f.write("inside")
        with open(os.path.join(self.outside, "secret.txt"), "w") as f:
            f.write("secret")
        self.fs = LocalStorageFS({"path": self.root}).get_fsspec_fs()

    def test_relative_path_resolves_under_root(self) -> None:
        with self.fs.open("docs/a.txt", "r") as f:
            self.assertEqual(f.read(), "inside")

    def test_absolute_path_under_root_is_accepted(self) -> None:
        with self.fs.open(os.path.join(self.root, "docs", "a.txt"), "r") as f:
            self.assertEqual(f.read(), "inside")

    def test_root_itself_lists(self) -> None:
        self.assertEqual(self.fs.ls("", detail=False), ["docs"])
        self.assertEqual(self.fs.ls(self.root, detail=False), ["docs"])

    def test_absolute_path_outside_root_is_refused(self) -> None:
        for path in ("/etc/passwd", os.path.join(self.outside, "secret.txt")):
            with self.subTest(path=path), self.assertRaises(PermissionError):
                self.fs.open(path, "rb")

    def test_dot_dot_escape_is_refused(self) -> None:
        with self.assertRaises(PathOutsideRootError):
            self.fs.open("docs/../../outside/secret.txt", "rb")

    def test_symlink_out_of_root_is_refused(self) -> None:
        os.symlink(self.outside, os.path.join(self.root, "link"))
        with self.assertRaises(PermissionError):
            self.fs.open("link/secret.txt", "rb")

    def test_write_outside_root_is_refused(self) -> None:
        with self.assertRaises(PermissionError):
            self.fs.open(os.path.join(self.outside, "planted.txt"), "wb")
        self.assertFalse(os.path.exists(os.path.join(self.outside, "planted.txt")))

    def test_sibling_with_root_as_prefix_is_refused(self) -> None:
        # `/x/root2` starts with the string `/x/root` but is not under it.
        sibling = self.root + "2"
        os.makedirs(sibling)
        with self.assertRaises(PermissionError):
            self.fs.ls(sibling)

    def test_credentials_check_uses_the_root(self) -> None:
        self.assertTrue(LocalStorageFS({"path": self.root}).test_credentials())

    def test_empty_or_filesystem_root_is_refused(self) -> None:
        for root in ("", "/"):
            with self.subTest(root=root), self.assertRaises(ConnectorError):
                RootedLocalFileSystem(root)

    def test_relative_setting_is_exposed_as_absolute_root(self) -> None:
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        os.chdir(os.path.dirname(self.root))
        connector = LocalStorageFS({"path": "root"})
        self.assertEqual(connector.path, self.root)
        self.assertEqual(
            connector.get_fsspec_fs().ls(connector.path, detail=False), ["docs"]
        )

    def test_relative_setting_resolves_against_the_current_cwd(self) -> None:
        # fsspec would otherwise hand back the instance resolved first.
        other = os.path.join(os.path.dirname(self.root), "elsewhere")
        os.makedirs(os.path.join(other, "root"))
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        os.chdir(os.path.dirname(self.root))
        first = LocalStorageFS({"path": "root"})
        os.chdir(other)
        second = LocalStorageFS({"path": "root"})
        self.assertEqual(first.path, self.root)
        self.assertEqual(second.path, os.path.join(other, "root"))

    def test_home_relative_root_is_expanded(self) -> None:
        home = os.path.dirname(self.root)
        with unittest.mock.patch.dict(os.environ, {"HOME": home}):
            self.assertEqual(LocalStorageFS({"path": "~/root"}).path, self.root)

    def test_path_like_arguments_are_accepted(self) -> None:
        self.assertTrue(self.fs.exists(Path(self.root, "docs", "a.txt")))


if __name__ == "__main__":
    unittest.main()
