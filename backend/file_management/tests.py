"""UN-3487: `file/`, `file/download` and `file/upload` are scoped to the
caller, not just the org.

Before this fix, `FileManagementViewSet` resolved a connector by a raw
`ConnectorInstance.objects.get(pk=id)` — any authenticated org member who
knew (or guessed) another user's connector id could browse, download from,
or upload to it, sharing settings aside. These drive the real views through
DRF's request factory, so a gate that exists only in the queryset — and
never reaches the route — is still caught.
"""

import os
import tempfile
import unittest
from unittest.mock import MagicMock, mock_open, patch

from connector_v2.models import ConnectorInstance
from django.test import TestCase
from permissions.roles import ResourceRole
from permissions.tests.base import CoOwnerOrgTestMixin
from rest_framework import status
from rest_framework.response import Response
from rest_framework.test import APIRequestFactory, force_authenticate

from file_management.exceptions import InvalidFilePath, InvalidFileType
from file_management.file_management_helper import FileManagerHelper
from file_management.views import FileManagementViewSet
from unstract.connectors.filesystems.local_storage.local_storage import LocalStorageFS
from unstract.connectors.filesystems.minio.minio import MinioFS


class FileManagementAccessScopeTest(CoOwnerOrgTestMixin, TestCase):
    def setUp(self) -> None:
        self._seed_org()
        self.connector = ConnectorInstance.objects.create(
            connector_name="team-a-s3",
            connector_id="minio|c799f6e3-2b57-434e-aaac-b5daa415da19",
            connector_metadata={"bucket": "team-a-data"},
            organization=self.org,
            created_by=self.owner,
        )
        # `created_by` is audit-only — access runs through the membership
        # table, same as every other shareable resource in this codebase.
        self.connector.memberships.create(user=self.owner, role=ResourceRole.OWNER)
        self.connector.memberships.create(user=self.viewer, role=ResourceRole.VIEWER)
        self.factory = APIRequestFactory()

    def _list(self, actor) -> Response:
        view = FileManagementViewSet.as_view({"get": "list"})
        request = self.factory.get(
            "/file", {"connector_id": str(self.connector.pk), "path": "/"}
        )
        force_authenticate(request, user=actor)
        with (
            patch(
                "file_management.views.FileManagerHelper.get_file_system",
                return_value=None,
            ),
            patch("file_management.views.FileManagerHelper.list_files", return_value=[]),
        ):
            return view(request)

    def test_owner_can_list_their_own_connector(self) -> None:
        self.assertEqual(self._list(self.owner).status_code, status.HTTP_200_OK)

    def test_org_admin_can_list_any_connector(self) -> None:
        self.assertEqual(self._list(self.admin).status_code, status.HTTP_200_OK)

    def test_shared_viewer_can_list_the_connector(self) -> None:
        self.assertEqual(self._list(self.viewer).status_code, status.HTTP_200_OK)

    def test_outsider_org_member_cannot_list_an_unshared_connector(self) -> None:
        # In scope (org member), but the connector was never shared with them.
        self.assertEqual(self._list(self.outsider).status_code, status.HTTP_404_NOT_FOUND)

    def test_non_org_member_cannot_list_the_connector(self) -> None:
        self.assertEqual(self._list(self.stranger).status_code, status.HTTP_404_NOT_FOUND)


class BucketScopedRootPathTest(unittest.TestCase):
    """Regression for a Greptile finding on this PR: a bucket-scoped
    connector's own `DirFileSystem.path` is its wrapped bucket prefix, not a
    connector-level default root. Treating it as one double-prefixes every
    root-level operation (`<bucket>/<bucket>/...`) instead of resolving
    within the bucket.
    """

    def _minio_fs(self) -> MinioFS:
        return MinioFS({"bucket": "team-a-data", "key": "k", "secret": "s"})

    def test_list_files_at_root_is_not_double_prefixed(self) -> None:
        minio_fs = self._minio_fs()
        with patch.object(minio_fs.s3, "ls", return_value=[]) as mock_ls:
            FileManagerHelper.list_files(minio_fs, "/")
        mock_ls.assert_called_once_with("team-a-data/", detail=True)

    def test_upload_file_at_root_is_not_double_prefixed(self) -> None:
        minio_fs = self._minio_fs()
        with patch.object(minio_fs.s3, "open", mock_open()) as mock_open_call:
            FileManagerHelper.upload_file(minio_fs, "/", b"data", "report.pdf")
        (called_path,), kwargs = mock_open_call.call_args
        self.assertEqual(kwargs, {"mode": "wb"})
        self.assertNotIn("team-a-data/team-a-data", called_path)
        self.assertTrue(called_path.startswith("team-a-data/"))
        self.assertTrue(called_path.endswith("report.pdf"))


class PathConfinementTest(unittest.TestCase):
    """UN-4715 / GHSA-hrwg-2h6w-m3rw: no File Management operation can
    address a path outside the connector's root.

    LocalStorage is not registered today, so the routes cannot reach it;
    these call the helpers with a hypothetically activated connector over a
    real temporary directory — the reporter's absolute and `../` requests.
    """

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = os.path.realpath(tmp.name)
        self.root = os.path.join(base, "root")
        self.outside = os.path.join(base, "outside")
        os.makedirs(self.root)
        os.makedirs(self.outside)
        with open(os.path.join(self.root, "inside.txt"), "w") as f:
            f.write("inside")
        with open(os.path.join(self.outside, "secret.txt"), "w") as f:
            f.write("secret")
        self.local = LocalStorageFS({"path": self.root})

    def test_download_outside_root_is_refused(self) -> None:
        for path in (
            "/etc/passwd",
            os.path.join(self.outside, "secret.txt"),
            os.path.join(self.root, "..", "outside", "secret.txt"),
            "../outside/secret.txt",
        ):
            with self.subTest(path=path), self.assertRaises(InvalidFilePath):
                FileManagerHelper.download_file(self.local, path)

    def test_download_inside_root_still_works(self) -> None:
        response = FileManagerHelper.download_file(
            self.local, os.path.join(self.root, "inside.txt")
        )
        self.assertEqual(b"".join(response.streaming_content), b"inside")

    def test_list_outside_root_is_refused(self) -> None:
        for path in ("/etc", self.outside, f"{self.root}/../outside"):
            with self.subTest(path=path), self.assertRaises(InvalidFilePath):
                FileManagerHelper.list_files(self.local, path)

    def test_list_root_still_works(self) -> None:
        names = [f.name for f in FileManagerHelper.list_files(self.local, "/")]
        self.assertEqual(names, ["inside.txt"])

    def test_upload_outside_root_is_refused(self) -> None:
        for path, name in ((self.outside, "planted.txt"), ("", "../planted.txt")):
            with self.subTest(path=path, name=name), self.assertRaises(InvalidFilePath):
                FileManagerHelper.upload_file(self.local, path, b"x", name)
        self.assertFalse(os.path.exists(os.path.join(self.outside, "planted.txt")))

    def test_fetch_contents_outside_root_is_refused(self) -> None:
        with self.assertRaises(InvalidFilePath):
            FileManagerHelper.fetch_file_contents(
                self.local, os.path.join(self.outside, "secret.txt"), []
            )

    def test_dot_dot_is_refused_for_any_connector(self) -> None:
        # A bucket-scoped connector has no connector root to compare with,
        # but a `..` segment is still refused before reaching its filesystem.
        minio_fs = MinioFS({"bucket": "team-a-data", "key": "k", "secret": "s"})
        with (
            patch.object(minio_fs.s3, "info") as mock_info,
            self.assertRaises(InvalidFilePath),
        ):
            FileManagerHelper.download_file(minio_fs, "a/../../other-bucket/x")
        mock_info.assert_not_called()

    def test_symlink_out_of_root_is_a_400(self) -> None:
        # Relative and `..`-free, so only the connector's own realpath check
        # can see the escape; it must still surface as the same 400.
        os.symlink(self.outside, os.path.join(self.root, "link"))
        with self.assertRaises(InvalidFilePath):
            FileManagerHelper.download_file(self.local, "link/secret.txt")
        with self.assertRaises(InvalidFilePath):
            FileManagerHelper.list_files(self.local, "link")

    def test_relative_connector_root_is_not_compared(self) -> None:
        # Google Drive's root is the literal "root": comparing an absolute
        # path with it raised ValueError (a 500) instead of reaching the fs.
        file_system = MagicMock(path="root")
        file_system.get_fsspec_fs.return_value.info.return_value = {
            "name": "/My Drive",
            "type": "directory",
        }
        with self.assertRaises(InvalidFileType):
            FileManagerHelper.download_file(file_system, "/My Drive")

    def test_delete_related_with_dot_dot_is_refused(self) -> None:
        # MinIO: no connector-side `..` check, so only the helper can stop it.
        minio_fs = MinioFS({"bucket": "team-a-data", "key": "k", "secret": "s"})
        with (
            patch.object(minio_fs.s3, "glob") as mock_glob,
            self.assertRaises(InvalidFilePath),
        ):
            FileManagerHelper.delete_related_files(
                minio_fs, "/", "../other/report.pdf", ["extract"]
            )
        mock_glob.assert_not_called()

    def test_delete_of_a_symlink_out_of_root_is_a_400(self) -> None:
        os.makedirs(os.path.join(self.root, "extract"))
        os.symlink(
            os.path.join(self.outside, "secret.txt"),
            os.path.join(self.root, "extract", "report.txt"),
        )
        with self.assertRaises(InvalidFilePath):
            FileManagerHelper.delete_related_files(
                self.local, "/", "report.pdf", ["extract"]
            )
        self.assertTrue(os.path.exists(os.path.join(self.outside, "secret.txt")))
