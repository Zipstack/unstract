import base64
import glob
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

from file_management.exceptions import InvalidFileType, UnsupportedFileType
from file_management.file_management_helper import FileManagerHelper

from unstract.core.utilities import UnstractUtils
from unstract.sdk1.file_storage import FileStorage
from unstract.sdk1.file_storage.constants import StorageType
from unstract.sdk1.file_storage.env_helper import EnvHelper
from unstract.sdk1.file_storage.permanent import PermanentFileStorage
from utils.file_storage.constants import FileStorageConstants, FileStorageKeys
from utils.file_storage.helpers.streaming_writer import write_streaming

logger = logging.getLogger(__name__)


# libmagic's default byte limit (MAGIC_PARAM_BYTES_MAX, 7 MiB in file 5.45).
# A shorter sample can misdetect a zip-based format: 2 KiB of an xlsx is
# ``application/zip``. This many bytes is enough for every allowed type
# except OLE2 (.xls), whose directory can sit past it; see
# _OLE2_CONTAINER_TYPES.
MIME_DETECTION_READ_LENGTH = 7 * 1024 * 1024

# What libmagic reports for an OLE2 file whose directory it could not read.
# A large .xls can keep its directory at the end, past the sample, so these
# are detected again on the whole file. They are not allowed as they are,
# since they would admit any OLE2 file.
_OLE2_CONTAINER_TYPES = frozenset({"application/x-ole-storage", "application/cdfv2"})


def is_mime_type_allowed(mime_type: str, allowed_content_types: list[str]) -> bool:
    """Case-insensitive MIME allow-list check.

    MIME types are case-insensitive (RFC 2045), and libmagic may report some in
    mixed case (``application/vnd.ms-excel.sheet.macroEnabled.12``) while the
    allow-lists spell them in lower case.
    """
    allowed = {content_type.lower() for content_type in allowed_content_types}
    return mime_type.lower() in allowed


@dataclass(frozen=True)
class StoredFile:
    """A located prompt studio file, ready to be streamed."""

    fs: PermanentFileStorage
    path: str
    mime_type: str
    size: int

    def open(self) -> BinaryIO:
        """Open the file for a streamed binary read; the caller closes it."""
        return self.fs.fs.open(self.path, mode="rb")


class PromptStudioFileHelper:
    @staticmethod
    def get_or_create_prompt_studio_subdirectory(
        org_id: str, user_id: str, tool_id: str, is_create: bool
    ) -> str:
        """Resolves a directory path meant for a user running prompt studio.

        Args:
            org_id (str): Organization ID
            user_id (str): User ID
            tool_id (str): ID of the prompt studio tool
            is_create (bool): Flag to create the directory

        Returns:
            str: The absolute path to the directory meant for prompt studio
        """
        base_path = UnstractUtils.get_env(
            env_key=FileStorageConstants.REMOTE_PROMPT_STUDIO_FILE_PATH
        )
        file_path = str(Path(base_path) / org_id / user_id / tool_id)
        extract_file_path = str(Path(file_path) / "extract")
        summarize_file_path = str(Path(file_path) / "summarize")
        converted_file_path = str(Path(file_path) / "converted")
        if is_create:
            fs_instance = EnvHelper.get_storage(
                storage_type=StorageType.PERMANENT,
                env_name=FileStorageKeys.PERMANENT_REMOTE_STORAGE,
            )
            fs_instance.mkdir(file_path, create_parents=True)
            fs_instance.mkdir(extract_file_path, create_parents=True)
            fs_instance.mkdir(summarize_file_path, create_parents=True)
            fs_instance.mkdir(converted_file_path, create_parents=True)
        return str(file_path)

    @staticmethod
    def upload_for_ide(
        org_id: str, user_id: str, tool_id: str, file_data: Any, file_name: str
    ) -> None:
        """Uploads the file to a remote storage

        Args:
            org_id (str): Organization ID
            user_id (str): User ID
            tool_id (str): ID of the prompt studio tool
            file_data (Any) : File data
            file_name (str) : Name of the file to be uploaded
        """
        fs_instance = EnvHelper.get_storage(
            storage_type=StorageType.PERMANENT,
            env_name=FileStorageKeys.PERMANENT_REMOTE_STORAGE,
        )
        file_system_path = (
            PromptStudioFileHelper.get_or_create_prompt_studio_subdirectory(
                org_id=org_id,
                is_create=True,
                user_id=user_id,
                tool_id=str(tool_id),
            )
        )

        file_path = str(Path(file_system_path) / file_name)
        write_streaming(fs_instance, file_path, file_data)

    @staticmethod
    def upload_converted_for_ide(
        org_id: str, user_id: str, tool_id: str, file_data: Any, file_name: str
    ) -> None:
        """Stores converted PDF in the converted/ subdirectory for preview.

        Args:
            org_id (str): Organization ID
            user_id (str): User ID
            tool_id (str): ID of the prompt studio tool
            file_data (Any): File data (bytes or file-like object)
            file_name (str): Name of the converted file
        """
        fs_instance = EnvHelper.get_storage(
            storage_type=StorageType.PERMANENT,
            env_name=FileStorageKeys.PERMANENT_REMOTE_STORAGE,
        )
        file_system_path = (
            PromptStudioFileHelper.get_or_create_prompt_studio_subdirectory(
                org_id=org_id,
                is_create=True,
                user_id=user_id,
                tool_id=str(tool_id),
            )
        )
        converted_path = str(Path(file_system_path) / "converted" / file_name)
        write_streaming(fs_instance, converted_path, file_data)

    @staticmethod
    def _resolve_file_paths(
        fs_instance: PermanentFileStorage,
        org_id: str,
        user_id: str,
        tool_id: str,
        file_name: str,
    ) -> tuple[str, str]:
        """Resolve a prompt studio file's remote path and its legacy path.

        Returns:
            tuple[str, str]: (path in permanent remote storage, legacy local
            path used for the lazy copy-on-read)
        """
        # Fetching legacy file path for lazy copy
        # This has to be removed once the usage of FS APIs
        # are standadized.
        legacy_file_system_path = FileManagerHelper.handle_sub_directory_for_tenants(
            org_id=org_id,
            user_id=user_id,
            tool_id=tool_id,
            is_create=False,
        )

        file_system_path = (
            PromptStudioFileHelper.get_or_create_prompt_studio_subdirectory(
                org_id=org_id,
                is_create=False,
                user_id=user_id,
                tool_id=str(tool_id),
            )
        )
        # TODO : Handle this with proper fix
        # Temporary Hack for frictionless onboarding as the user id will be empty
        if not user_id and not fs_instance.exists(file_system_path):
            file_system_path = (
                PromptStudioFileHelper.get_or_create_prompt_studio_subdirectory(
                    org_id=org_id,
                    is_create=True,
                    user_id="",
                    tool_id=str(tool_id),
                )
            )
        file_path = str(Path(file_system_path) / file_name)
        legacy_file_path = str(Path(legacy_file_system_path) / file_name)
        return file_path, legacy_file_path

    @staticmethod
    def open_original_file(
        org_id: str,
        user_id: str,
        tool_id: str,
        file_name: str,
        allowed_content_types: list[str],
    ) -> StoredFile:
        """Locate a prompt studio document's original upload for streaming.

        Only the original file in the project directory is reachable: a name
        with a directory part (``converted/``, ``extract/``, ``../``) is
        treated as missing.

        Raises:
            FileNotFoundError: The name is not a bare file name, or the file
                is in neither the remote nor the legacy location.
            UnsupportedFileType: The file's detected MIME type is not allowed.
        """
        if file_name in ("", ".", "..") or Path(file_name).name != file_name:
            raise FileNotFoundError(file_name)
        fs_instance = EnvHelper.get_storage(
            storage_type=StorageType.PERMANENT,
            env_name=FileStorageKeys.PERMANENT_REMOTE_STORAGE,
        )
        # get_storage is typed as the base FileStorage, whose mime_type has no
        # legacy_storage_path.
        if not isinstance(fs_instance, PermanentFileStorage):
            raise TypeError("Prompt Studio documents need permanent storage.")
        file_path, legacy_file_path = PromptStudioFileHelper._resolve_file_paths(
            fs_instance=fs_instance,
            org_id=org_id,
            user_id=user_id,
            tool_id=tool_id,
            file_name=file_name,
        )
        # Reading through the legacy path also lazily copies a legacy file to
        # remote storage, so the path is servable once this returns.
        mime_type = fs_instance.mime_type(
            path=file_path,
            read_length=MIME_DETECTION_READ_LENGTH,
            legacy_storage_path=legacy_file_path,
        )
        size = fs_instance.size(file_path)
        if size > MIME_DETECTION_READ_LENGTH and mime_type.lower() in (
            _OLE2_CONTAINER_TYPES
        ):
            mime_type = fs_instance.mime_type(path=file_path)
        if not is_mime_type_allowed(mime_type, allowed_content_types):
            raise UnsupportedFileType(f"File type '{mime_type}' is not allowed.")
        return StoredFile(fs=fs_instance, path=file_path, mime_type=mime_type, size=size)

    @staticmethod
    def fetch_file_contents(
        org_id: str,
        user_id: str,
        tool_id: str,
        file_name: str,
        allowed_content_types: list[str],
    ) -> dict[str, Any]:
        """Method to fetch file contents from the remote location.
        The path is constructed in runtime based on the args
        """
        fs_instance = EnvHelper.get_storage(
            storage_type=StorageType.PERMANENT,
            env_name=FileStorageKeys.PERMANENT_REMOTE_STORAGE,
        )
        file_path, legacy_file_path = PromptStudioFileHelper._resolve_file_paths(
            fs_instance=fs_instance,
            org_id=org_id,
            user_id=user_id,
            tool_id=tool_id,
            file_name=file_name,
        )
        file_content_type = fs_instance.mime_type(
            path=file_path, legacy_storage_path=legacy_file_path
        )
        if file_content_type == "application/pdf":
            # Read contents of PDF file into a string
            text_content_bytes: bytes = fs_instance.read(
                path=file_path,
                mode="rb",
                legacy_storage_path=legacy_file_path,
                encoding="utf-8",
            )
            encoded_string = base64.b64encode(bytes(text_content_bytes))
            return {"data": encoded_string, "mime_type": file_content_type}

        elif file_content_type in ("text/plain", "text/csv"):
            text_content_string: str = fs_instance.read(
                path=file_path,
                mode="r",
                legacy_storage_path=legacy_file_path,
                encoding="utf-8",
            )
        # MIME types are case-insensitive; libmagic may spell xlsm
        # "...macroEnabled.12".
        elif file_content_type.lower() in (
            "application/vnd.ms-excel",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "application/vnd.ms-excel.sheet.macroenabled.12",
        ):
            text_content_string = (
                "Preview not available for Excel files. "
                "Please index the document and view content in the Raw View tab."
            )
        # Check if the file type is in the allowed list
        elif not is_mime_type_allowed(file_content_type, allowed_content_types):
            raise InvalidFileType(f"File type '{file_content_type}' is not allowed.")

        else:
            logger.warning(f"File type '{file_content_type}' is not handled.")

        return {"data": text_content_string, "mime_type": file_content_type}

    @staticmethod
    def delete_for_ide(org_id: str, user_id: str, tool_id: str, file_name: str) -> bool:
        """Method to delete file in remote while the corresponsing prompt
        studio project is deleted or the file is removed from the file manager.
        This method handles deleted for related files as well.
        """
        fs_instance = EnvHelper.get_storage(
            storage_type=StorageType.PERMANENT,
            env_name=FileStorageKeys.PERMANENT_REMOTE_STORAGE,
        )
        file_system_path = (
            PromptStudioFileHelper.get_or_create_prompt_studio_subdirectory(
                org_id=org_id,
                is_create=False,
                user_id=user_id,
                tool_id=str(tool_id),
            )
        )
        # Delete the source file. Guarded rather than unconditional: callers
        # run this *before* deleting the DocumentManager row so that a failed
        # file delete leaves a row worth retrying. A failure in the other
        # direction — file gone, row delete failed — then retries against a
        # path that is no longer there, and a bare rm() raises FileNotFoundError
        # on the usual fsspec backends. That turned the retry into a permanent
        # 400 and left the row undeletable through the endpoint.
        # rm_exact, not rm: these paths carry the uploaded document's name, and
        # rm expands it as a glob on GCS/S3 — "Report [Final].pdf" would miss
        # itself and delete "Report F.pdf" (another document) instead.
        source_file = str(Path(file_system_path) / file_name)
        if fs_instance.exists(source_file):
            fs_instance.rm_exact(source_file)
        # Delete all related files for cascade delete
        directories = ["extract/", "extract/metadata/", "summarize/", "converted/"]
        base_file_name, _ = os.path.splitext(file_name)
        # Delete related files
        file_paths = PromptStudioFileHelper._find_files(
            fs=fs_instance,
            base_file_name=base_file_name,
            base_path=file_system_path,
            directories=directories,
        )
        for file_path in file_paths:
            fs_instance.rm_exact(file_path)
        return True

    @staticmethod
    def _find_files(
        fs: FileStorage, base_file_name: str, base_path: str, directories: list[str]
    ) -> list[str]:
        """This method is used to file files with the specific pattern
        determined using the list of directories passed and the base path.
        This is used to delete related(extract, metadata etc.) files generated
        for a specific prompt studio project.
        """
        file_paths = []
        # Escape the document's name so only the extension is a wildcard.
        pattern = f"{glob.escape(base_file_name)}.*"
        for directory in directories:
            directory_path = str(Path(base_path) / directory)
            for file in fs.glob(f"{directory_path}/{pattern}"):
                file_paths.append(file)
        return file_paths
