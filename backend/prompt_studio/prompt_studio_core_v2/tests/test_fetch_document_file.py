"""The document stream endpoint serves a project document's original bytes.

Storage is a real local ``PermanentFileStorage`` rooted in a temp dir, so the
streamed body, Content-Length and the not-found paths go through fsspec as in
production. MIME detection is pinned per test where the type matters, because
libmagic's verdict for a hand-built spreadsheet varies across its versions.
"""

from __future__ import annotations

import secrets
import shutil
import struct
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import quote

import pytest
from account_v2.models import Organization, User
from django.core import signals
from django.db import close_old_connections
from django.test import TestCase
from django.urls import reverse
from file_management.constants import FileInformationKey as FileKey
from permissions.roles import ResourceRole
from rest_framework.test import APIRequestFactory, force_authenticate
from utils.file_storage.helpers import prompt_studio_file_helper as helper_module
from utils.file_storage.helpers.prompt_studio_file_helper import (
    MIME_DETECTION_READ_LENGTH,
    PromptStudioFileHelper,
    is_mime_type_allowed,
)
from utils.user_context import UserContext

from prompt_studio.prompt_studio_core_v2.models import CustomTool
from prompt_studio.prompt_studio_core_v2.views import PromptStudioCoreView
from prompt_studio.prompt_studio_document_manager_v2.models import DocumentManager
from prompt_studio.tests.test_tool_access_scoping import _grant
from unstract.sdk1.file_storage.permanent import PermanentFileStorage
from unstract.sdk1.file_storage.provider import FileStorageProvider

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
XLS_MIME = "application/vnd.ms-excel"
# libmagic's spelling; the allow-lists carry it in lower case.
XLSM_MIME = "application/vnd.ms-excel.sheet.macroEnabled.12"

# The file_converter plugin's extended allow-list (lower case, as there).
EXTENDED_ALLOWED_MIME = FileKey.FILE_UPLOAD_ALLOWED_MIME + [
    XLS_MIME,
    XLSX_MIME,
    "application/vnd.ms-excel.sheet.macroenabled.12",
    "text/plain",
    "text/csv",
]

PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"

_HELPER = "utils.file_storage.helpers.prompt_studio_file_helper"

_OLE2_SECTOR = 4096
_FREESECT, _ENDOFCHAIN, _FATSECT, _NOSTREAM = (
    0xFFFFFFFF,
    0xFFFFFFFE,
    0xFFFFFFFD,
    0xFFFFFFFF,
)


def _ole2_entry(name: str, kind: int, child: int = _NOSTREAM, start: int = 0, size=0):
    raw = f"{name}\0".encode("utf-16-le") if name else b""
    return struct.pack(
        "<64sHBBIII16sIQQIQ",
        raw,
        len(raw),
        kind,
        1 if kind else 0,
        _NOSTREAM,
        _NOSTREAM,
        child,
        bytes(16),
        0,
        0,
        0,
        start,
        size,
    )


def _ole2_file(stream_name: str, directory_offset: int) -> bytes:
    """An OLE2 (v4) file with one stream and its directory at about this offset.

    An Excel 97 workbook is an OLE2 file holding a "Workbook" stream, and
    libmagic names the type from the directory, so a directory past the
    detection sample leaves it with a generic OLE2 type.
    """
    fat_sectors = 2
    padding = max(directory_offset // _OLE2_SECTOR - 1 - fat_sectors, 0)
    directory = fat_sectors + padding
    fat = [_FATSECT] * fat_sectors + [_FREESECT] * padding + [_ENDOFCHAIN] * 2
    fat += [_FREESECT] * (fat_sectors * _OLE2_SECTOR // 4 - len(fat))
    difat = list(range(fat_sectors)) + [_FREESECT] * (109 - fat_sectors)
    header = struct.pack(
        "<8s16sHHHHH6sIIIIIIIII109I",
        bytes.fromhex("D0CF11E0A1B11AE1"),
        bytes(16),
        0x3E,
        4,
        0xFFFE,
        12,
        6,
        bytes(6),
        1,
        fat_sectors,
        directory,
        0,
        _OLE2_SECTOR,
        _ENDOFCHAIN,
        0,
        _ENDOFCHAIN,
        0,
        *difat,
    )
    entries = _ole2_entry("Root Entry", 5, child=1, start=_ENDOFCHAIN)
    entries += _ole2_entry(stream_name, 2, start=directory + 1, size=_OLE2_SECTOR)
    entries += _ole2_entry("", 0) * (_OLE2_SECTOR // 128 - 2)
    return (
        header.ljust(_OLE2_SECTOR, b"\0")
        + struct.pack(f"<{len(fat)}I", *fat)
        + bytes(_OLE2_SECTOR * padding)
        + entries
        + bytes(_OLE2_SECTOR)
    )


def _converter_plugin() -> dict:
    service = MagicMock(name="FileConverterService")
    service.get_extented_file_information_key.return_value = EXTENDED_ALLOWED_MIME
    return {"service_class": MagicMock(return_value=service)}


@pytest.mark.django_db
class FetchDocumentFileTest(TestCase):
    def setUp(self) -> None:
        self.addCleanup(UserContext.set_organization_identifier, None)
        slug = f"org-{secrets.token_hex(3)}"
        self.org_id = slug
        org = Organization.objects.create(
            name=slug, display_name=slug, organization_id=slug
        )
        UserContext.set_organization_identifier(slug)
        self.user = User.objects.create_user(
            username=f"{slug}@example.com",
            email=f"{slug}@example.com",
            password=secrets.token_urlsafe(),
        )
        self.tool = CustomTool.objects.create(
            tool_name="stream-tool",
            description="document stream test",
            organization=org,
            created_by=self.user,
        )
        _grant(self.user, self.tool, ResourceRole.OWNER)
        self.other_tool = CustomTool.objects.create(
            tool_name="other-tool",
            description="sibling project",
            organization=org,
            created_by=self.user,
        )

        root = Path(tempfile.mkdtemp(prefix="ps-doc-stream-"))
        self.addCleanup(shutil.rmtree, root, True)
        self.project_dir = root / "remote" / "project"
        self.project_dir.mkdir(parents=True)
        self.legacy_dir = root / "legacy" / "project"
        self.legacy_dir.mkdir(parents=True)
        self.storage = PermanentFileStorage(provider=FileStorageProvider.LOCAL)

        for target, kwargs in (
            ("EnvHelper.get_storage", {"return_value": self.storage}),
            (
                "PromptStudioFileHelper.get_or_create_prompt_studio_subdirectory",
                {"return_value": str(self.project_dir)},
            ),
            (
                "FileManagerHelper.handle_sub_directory_for_tenants",
                {"return_value": str(self.legacy_dir)},
            ),
        ):
            patcher = patch(f"{_HELPER}.{target}", **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)

    # -- helpers -----------------------------------------------------------

    def _document(self, name: str, tool: CustomTool | None = None) -> DocumentManager:
        return DocumentManager.objects.create(
            document_name=name, tool=tool or self.tool, created_by=self.user
        )

    def _store(self, name: str, data: bytes, directory: Path | None = None) -> None:
        (directory or self.project_dir).joinpath(name).write_bytes(data)

    def _get(self, document_id, plugin: dict | None = None):
        view = PromptStudioCoreView.as_view({"get": "fetch_document_file"})
        query = {} if document_id is None else {"document_id": str(document_id)}
        request = APIRequestFactory().get("/", query)
        request.session = {"organization": self.org_id}
        force_authenticate(request, user=self.user)
        with patch(
            "prompt_studio.prompt_studio_core_v2.views.get_plugin",
            return_value=plugin,
        ):
            return view(request, pk=str(self.tool.tool_id))

    def _pin_mime(self, mime_type: str) -> MagicMock:
        patcher = patch.object(self.storage, "mime_type", return_value=mime_type)
        mocked = patcher.start()
        self.addCleanup(patcher.stop)
        return mocked

    @staticmethod
    def _body(response) -> bytes:
        # close() releases the file handle but also fires request_finished,
        # whose close_old_connections would drop the test's DB connection;
        # Django's test client detaches it the same way.
        try:
            return b"".join(response.streaming_content)
        finally:
            signals.request_finished.disconnect(close_old_connections)
            try:
                response.close()
            finally:
                signals.request_finished.connect(close_old_connections)

    def _assert_streamed(self, response, name: str, data: bytes, mime: str) -> None:
        assert response.status_code == 200, getattr(response, "data", None)
        assert response.streaming
        assert response["Content-Type"] == mime
        assert response["Content-Length"] == str(len(data))
        assert response["Content-Disposition"] == (
            f"inline; filename*=UTF-8''{quote(name, safe='')}"
        )
        assert response["X-Content-Type-Options"] == "nosniff"
        assert response["Cache-Control"] == "private, no-store"
        assert self._body(response) == data

    # -- route -------------------------------------------------------------

    def test_route(self):
        url = reverse(
            "tenant:prompt-studio-document-file", kwargs={"pk": str(self.tool.tool_id)}
        )
        assert url.endswith(f"prompt-studio/{self.tool.tool_id}/document/")

    # -- spreadsheets stream as-is -----------------------------------------

    def test_spreadsheets_stream_original_bytes(self):
        cases = (
            ("budget.xlsx", XLSX_MIME),
            ("legacy.xls", XLS_MIME),
            ("macros.xlsm", XLSM_MIME),
        )
        for name, mime in cases:
            with self.subTest(name=name):
                data = secrets.token_bytes(4096) + name.encode()
                self._store(name, data)
                document = self._document(name)
                with patch.object(self.storage, "mime_type", return_value=mime) as detect:
                    response = self._get(document.document_id, _converter_plugin())
                self._assert_streamed(response, name, data, mime)
                # Detection reads a bounded sample, never the whole file.
                assert detect.call_args.kwargs["read_length"] == (
                    MIME_DETECTION_READ_LENGTH
                )

    def test_never_serves_the_converted_pdf(self):
        # An upload with the file_converter plugin also stores
        # converted/<name>.pdf; this endpoint must ignore it and return the
        # original upload.
        original = b"PK\x03\x04original-spreadsheet"
        self._store("report.xlsx", original)
        (self.project_dir / "converted").mkdir()
        self._store("report.pdf", PDF_BYTES, self.project_dir / "converted")
        self._pin_mime(XLSX_MIME)
        response = self._get(
            self._document("report.xlsx").document_id, _converter_plugin()
        )
        self._assert_streamed(response, "report.xlsx", original, XLSX_MIME)

    def test_large_xls_with_directory_past_the_sample_streams(self):
        data = _ole2_file("Workbook", MIME_DETECTION_READ_LENGTH + _OLE2_SECTOR)
        assert len(data) > MIME_DETECTION_READ_LENGTH
        self._store("big.xls", data)
        response = self._get(self._document("big.xls").document_id, _converter_plugin())
        self._assert_streamed(response, "big.xls", data, XLS_MIME)

    def test_small_xls_detects_from_the_sample(self):
        data = _ole2_file("Workbook", 0)
        self._store("small.xls", data)
        with patch.object(
            self.storage, "mime_type", wraps=self.storage.mime_type
        ) as detect:
            response = self._get(
                self._document("small.xls").document_id, _converter_plugin()
            )
        self._assert_streamed(response, "small.xls", data, XLS_MIME)
        assert detect.call_count == 1

    def test_large_ole2_file_that_is_not_a_workbook_is_415(self):
        data = _ole2_file("Contents", MIME_DETECTION_READ_LENGTH + _OLE2_SECTOR)
        self._store("other.xls", data)
        response = self._get(self._document("other.xls").document_id, _converter_plugin())
        assert response.status_code == 415, response.data

    def test_small_generic_ole2_type_is_415_without_a_second_read(self):
        self._store("tiny.xls", b"\xd0\xcf\x11\xe0")
        detect = self._pin_mime("application/x-ole-storage")
        response = self._get(self._document("tiny.xls").document_id, _converter_plugin())
        assert response.status_code == 415, response.data
        assert detect.call_count == 1

    def test_pdf_streams_without_plugin_using_real_detection(self):
        self._store("contract.pdf", PDF_BYTES)
        response = self._get(self._document("contract.pdf").document_id)
        self._assert_streamed(response, "contract.pdf", PDF_BYTES, "application/pdf")

    def test_non_ascii_name_is_rfc5987_encoded(self):
        name = "Résumé (final) ✓.pdf"
        self._store(name, PDF_BYTES)
        response = self._get(self._document(name).document_id)
        self._assert_streamed(response, name, PDF_BYTES, "application/pdf")
        assert (
            "R%C3%A9sum%C3%A9%20%28final%29%20%E2%9C%93.pdf"
            in (response["Content-Disposition"])
        )

    def test_legacy_file_is_copied_and_streamed(self):
        self._store("old.pdf", PDF_BYTES, self.legacy_dir)
        response = self._get(self._document("old.pdf").document_id)
        self._assert_streamed(response, "old.pdf", PDF_BYTES, "application/pdf")
        assert (self.project_dir / "old.pdf").read_bytes() == PDF_BYTES

    # -- refusals ----------------------------------------------------------

    def test_disallowed_type_is_415(self):
        # Without the converter plugin only PDF is allowed.
        self._store("budget.xlsx", b"PK\x03\x04data")
        self._pin_mime(XLSX_MIME)
        response = self._get(self._document("budget.xlsx").document_id)
        assert response.status_code == 415, response.data

    def test_type_outside_extended_list_is_415(self):
        self._store("tool.exe", b"MZ\x90\x00")
        self._pin_mime("application/x-dosexec")
        response = self._get(self._document("tool.exe").document_id, _converter_plugin())
        assert response.status_code == 415, response.data

    def test_document_of_another_tool_is_404(self):
        self._store("theirs.pdf", PDF_BYTES)
        foreign = self._document("theirs.pdf", tool=self.other_tool)
        response = self._get(foreign.document_id)
        assert response.status_code == 404

    def test_unknown_document_id_is_404(self):
        response = self._get("00000000-0000-0000-0000-000000000000")
        assert response.status_code == 404

    def test_malformed_document_id_is_400(self):
        response = self._get("abc")
        assert response.status_code == 400, response.data

    def test_missing_document_id_is_400(self):
        response = self._get(None)
        assert response.status_code == 400

    def test_missing_file_is_404(self):
        response = self._get(self._document("gone.pdf").document_id)
        assert response.status_code == 404, response.data

    def test_name_with_directory_part_is_404(self):
        # Only the original upload is servable, never converted/ or extract/.
        (self.project_dir / "extract").mkdir()
        self._store("doc.txt", b"extracted text", self.project_dir / "extract")
        response = self._get(self._document("extract/doc.txt").document_id)
        assert response.status_code == 404, response.data


class TestIsMimeTypeAllowed:
    @pytest.mark.parametrize(
        "mime_type",
        [XLSM_MIME, XLSM_MIME.upper(), "APPLICATION/PDF", "application/pdf"],
    )
    def test_case_insensitive(self, mime_type: str) -> None:
        allowed = ["application/pdf", "application/vnd.ms-excel.sheet.macroenabled.12"]
        assert is_mime_type_allowed(mime_type, allowed)

    def test_rejects_unlisted(self) -> None:
        assert not is_mime_type_allowed("application/zip", ["application/pdf"])


def test_resolve_paths_onboarding_fallback_creates_userless_directory() -> None:
    fs = MagicMock(name="fs")
    fs.exists.return_value = False
    with (
        patch(
            f"{_HELPER}.FileManagerHelper.handle_sub_directory_for_tenants",
            return_value="/legacy/org/tool",
        ),
        patch.object(
            PromptStudioFileHelper,
            "get_or_create_prompt_studio_subdirectory",
            side_effect=["/remote/org//tool", "/remote/org/tool"],
        ) as subdir,
    ):
        path, legacy = helper_module.PromptStudioFileHelper._resolve_file_paths(
            fs_instance=fs, org_id="org", user_id="", tool_id="tool", file_name="a.pdf"
        )
    assert path == "/remote/org/tool/a.pdf"
    assert legacy == "/legacy/org/tool/a.pdf"
    assert subdir.call_args_list[-1].kwargs["is_create"] is True


@pytest.mark.parametrize("file_name", ["", ".", "..", "../x.pdf", "converted/a.pdf"])
def test_open_original_file_rejects_non_bare_names(file_name: str) -> None:
    with (
        patch(f"{_HELPER}.EnvHelper.get_storage") as get_storage,
        pytest.raises(FileNotFoundError),
    ):
        PromptStudioFileHelper.open_original_file(
            org_id="org",
            user_id="u",
            tool_id="t",
            file_name=file_name,
            allowed_content_types=["application/pdf"],
        )
    get_storage.assert_not_called()


def test_v0_preview_recognises_mixed_case_xlsm_as_excel() -> None:
    # Mixed-case xlsm MIME types use the Excel preview message.
    fs = MagicMock(name="fs")
    fs.mime_type.return_value = XLSM_MIME
    with (
        patch(f"{_HELPER}.EnvHelper.get_storage", return_value=fs),
        patch.object(
            PromptStudioFileHelper,
            "_resolve_file_paths",
            return_value=("/r/m.xlsm", "/l/m.xlsm"),
        ),
    ):
        contents = PromptStudioFileHelper.fetch_file_contents(
            org_id="org",
            user_id="u",
            tool_id="t",
            file_name="m.xlsm",
            allowed_content_types=EXTENDED_ALLOWED_MIME,
        )
    assert contents["mime_type"] == XLSM_MIME
    assert contents["data"].startswith("Preview not available for Excel files.")
