import base64
import functools
import logging
import mimetypes
import os
import posixpath
from pathlib import Path
from typing import Any

import magic
from connector_v2.models import ConnectorInstance
from deprecated import deprecated
from django.conf import settings
from django.http import StreamingHttpResponse
from fsspec import AbstractFileSystem
from fsspec.implementations.dirfs import DirFileSystem
from pydrive2.files import ApiRequestError

from file_management.exceptions import (
    ConnectorApiRequestError,
    ConnectorClassNotFound,
    FileDeletionFailed,
    FileListError,
    FileNotFound,
    InvalidFilePath,
    InvalidFileType,
    MissingConnectorParams,
    OrgIdNotValid,
    TenantDirCreationError,
)
from file_management.file_management_dto import FileInformation
from unstract.connectors.exceptions import PathOutsideRootError
from unstract.connectors.filesystems import connectors as fs_connectors
from unstract.connectors.filesystems.unstract_file_system import UnstractFileSystem

logger = logging.getLogger(__name__)


def _connector_root(
    file_system: UnstractFileSystem, fs: AbstractFileSystem
) -> str | None:
    """The connector-level root (e.g. a configured `path`), if it has one.

    `DirFileSystem.path` (used by a bucket-scoped MinioFS) is excluded: it's
    the wrapped bucket prefix, not a connector root, and every operation
    already resolves relative to it — applying it again would double-prefix
    the path (UN-3487).
    """
    try:
        return file_system.path or None
    except AttributeError:
        if hasattr(fs, "path") and fs.path and not isinstance(fs, DirFileSystem):
            return fs.path
    return None


def _default_root_path(
    file_system: UnstractFileSystem, fs: AbstractFileSystem, path: str
) -> str | None:
    """Some connectors restrict browsing to their own default root (e.g. a
    configured `path`) when the caller didn't ask for a specific one.
    """
    if not path or path == "/":
        return _connector_root(file_system, fs)
    return None


def _confine_path(
    file_system: UnstractFileSystem, fs: AbstractFileSystem, path: str
) -> str:
    """Return `path` unchanged if it cannot leave the connector's root.

    A `..` segment is refused outright. An absolute path must lie under the
    connector root when the connector has one. Symlinks are a property of
    a local disk, so resolving them is left to the connector's own
    filesystem (`RootedLocalFileSystem` for LocalStorage, UN-4715).
    """
    if not path:
        return path
    # Refused for object stores too, where `..` is a literal key part: a key
    # with a `..` segment is not something the UI produces, and one rule for
    # every connector is easier to keep correct than a per-connector one.
    if ".." in path.split("/"):
        raise InvalidFilePath()
    root = _connector_root(file_system, fs)
    # A relative root (Google Drive's "root") names a remote namespace, not a
    # directory an absolute path can be compared against.
    if root and root.startswith("/") and path.startswith("/"):
        normalized_root = posixpath.normpath(root)
        if posixpath.commonpath([normalized_root, posixpath.normpath(path)]) != (
            normalized_root
        ):
            raise InvalidFilePath()
    return path


def _refuse_root_escape(func):  # type: ignore[no-untyped-def]
    """Report a connector filesystem's own root refusal (e.g. a symlink out
    of a LocalStorage root) as the same 400 that `_confine_path` raises.
    """

    @functools.wraps(func)
    def wrapper(*args, **kwargs):  # type: ignore[no-untyped-def]
        try:
            return func(*args, **kwargs)
        except PathOutsideRootError as error:
            raise InvalidFilePath() from error

    return wrapper


class FileManagerHelper:
    @staticmethod
    def get_file_system(connector: ConnectorInstance) -> UnstractFileSystem:
        """Creates the `UnstractFileSystem` for the corresponding connector."""
        metadata = connector.connector_metadata
        if connector.connector_id in fs_connectors:
            connector = fs_connectors[connector.connector_id]["metadata"]["connector"]
            connector_class: UnstractFileSystem = connector(metadata)
            return connector_class
        else:
            logger.error(f"Class not Found for {connector.connector_id}")
            raise ConnectorClassNotFound

    @staticmethod
    def list_files(file_system: UnstractFileSystem, path: str) -> list[FileInformation]:
        fs = file_system.get_fsspec_fs()
        try:
            file_path = _default_root_path(file_system, fs, path) or path
        except Exception:
            logger.error(f"Missing path Atribute in {fs}")
            raise MissingConnectorParams()
        file_path = _confine_path(file_system, fs, file_path)

        try:
            return FileManagerHelper.get_files(fs, file_path)
        except PathOutsideRootError as e:
            raise InvalidFilePath() from e
        except Exception as e:
            msg = f"Error listing files. {e}"
            logger.error(msg)
            raise FileListError(msg)

    @staticmethod
    def get_files(fs: AbstractFileSystem, file_path: str) -> list[FileInformation]:
        """Iterate through the directories and make a list of
        FileInformation.
        """
        if not file_path.endswith("/"):
            file_path += "/"

        files = fs.ls(file_path, detail=True)
        file_list = []
        for file_info in files:
            file_name = file_info.get("name")
            if os.path.normpath(file_path) == os.path.normpath(file_name):
                continue

            # Google-native docs (Docs/Sheets/Slides) carry no fileSize, so pydrive2's
            # info() raises on int(None); fall back to 0 (display-only) to keep listing.
            if file_info.get("type") == "file" and file_info.get("size") is None:
                try:
                    file_info = fs.info(file_name)
                except Exception as exc:
                    logger.warning(
                        "fs.info() failed for %s; using ls() metadata: %s",
                        file_name,
                        exc,
                    )
                    file_info["size"] = 0

            file_content_type = file_info.get("ContentType")
            if not file_content_type:
                file_content_type, _ = mimetypes.guess_type(file_name)
            file_list.append(FileInformation(file_info, file_content_type))
        return file_list

    @staticmethod
    @_refuse_root_escape
    def download_file(
        file_system: UnstractFileSystem, file_path: str
    ) -> StreamingHttpResponse:
        fs = file_system.get_fsspec_fs()
        file_path = _confine_path(file_system, fs, file_path)
        file_info = fs.info(file_path)
        file_name = file_info.get("name")
        base_name = os.path.basename(file_name)

        file_content_type = file_info.get("ContentType")
        file_type = file_info.get("type")
        if file_type != "file":
            raise InvalidFileType
        try:
            if not file_content_type:
                file_content_type, _ = mimetypes.guess_type(file_path)
            if not file_content_type:
                file = fs.open(file_path, "rb", block_size=500)
                file_content_type = magic.from_buffer(file.read(), mime=True)
                file.close()

            file = fs.open(file_path, "rb")
            response = StreamingHttpResponse(file, content_type=file_content_type)
            response["Content-Disposition"] = f"attachment; filename={base_name}"
            return response
        except ApiRequestError as exception:
            logger.error(f"ApiRequestError from {file_info} {exception}")
            raise ConnectorApiRequestError

    @staticmethod
    @_refuse_root_escape
    def upload_file(
        file_system: UnstractFileSystem, path: str, file: Any, file_name: str
    ) -> None:
        fs = file_system.get_fsspec_fs()

        root = _default_root_path(file_system, fs, path)
        file_path = f"{root}/" if root else path

        file_path = file_path + "/" if not file_path.endswith("/") else file_path

        # adding filename with path
        file_path = _confine_path(file_system, fs, file_path + file_name)
        with fs.open(file_path, mode="wb") as remote_file:
            if isinstance(file, bytes):
                remote_file.write(file)
            else:
                remote_file.write(file.read())

    @staticmethod
    @deprecated(reason="Use remote FS APIs from SDK")
    @_refuse_root_escape
    def fetch_file_contents(
        file_system: UnstractFileSystem,
        file_path: str,
        allowed_content_types: list[str],
    ) -> Any:
        fs = file_system.get_fsspec_fs()
        file_path = _confine_path(file_system, fs, file_path)

        try:
            file_info = fs.info(file_path)
        except FileNotFoundError:
            raise FileNotFound

        file_content_type = file_info.get("ContentType")
        file_type = file_info.get("type")

        if file_type != "file":
            raise InvalidFileType

        try:
            if not file_content_type:
                file_content_type, _ = mimetypes.guess_type(file_path)
            if not file_content_type:
                file = fs.open(file_path, "rb", block_size=500)
                file_content_type = magic.from_buffer(file.read(), mime=True)
                file.close()

        except ApiRequestError as exception:
            logger.error(f"ApiRequestError from {file_info} {exception}")
            raise ConnectorApiRequestError

        data = ""

        # Handle allowed file types
        if file_content_type == "application/pdf":
            with fs.open(file_path, "rb") as file:
                data = base64.b64encode(file.read())

        elif file_content_type == "text/plain":
            with fs.open(file_path, "r") as file:
                logger.info(f"Reading text file: {file_path}")
                data = file.read()

        # Check if the file type is in the allowed list
        elif file_content_type not in allowed_content_types:
            raise InvalidFileType(f"File type '{file_content_type}' is not allowed.")

        else:
            logger.warning(f"File type '{file_content_type}' is not handled.")

        return {"data": data, "mime_type": file_content_type}

    @staticmethod
    def _delete_file(fs, file_path):
        try:
            fs.rm(file_path)
        except PathOutsideRootError:
            raise
        except FileNotFoundError:
            logger.info(f"File not found: {file_path}")
        except Exception as e:
            logger.info(f"Unable to delete file {e}")
            raise FileDeletionFailed(f"Unable to delete file {e}")

    @staticmethod
    def _get_base_path(file_system: UnstractFileSystem, path: str):
        fs = file_system.get_fsspec_fs()
        base_path = getattr(
            file_system if hasattr(file_system, "path") else fs, "path", path
        )
        base_path = base_path.rstrip("/") + "/"
        return base_path

    @staticmethod
    @_refuse_root_escape
    def delete_related_files(
        file_system: UnstractFileSystem,
        path: str,
        file_name: str,
        directories: list[str],
    ) -> bool:
        fs = file_system.get_fsspec_fs()
        base_path = FileManagerHelper._get_base_path(file_system, path)
        base_file_name, _ = os.path.splitext(file_name)
        pattern = f"{base_file_name}.*"
        for glob_path in FileManagerHelper._glob_paths(base_path, directories, pattern):
            _confine_path(file_system, fs, glob_path)
        file_paths = FileManagerHelper._find_files(fs, base_path, directories, pattern)
        for file_path in file_paths:
            FileManagerHelper._delete_file(fs, file_path)
        return True

    @staticmethod
    def _glob_paths(base_path: str, directories: list[str], pattern: str) -> list[str]:
        return [f"{Path(base_path) / directory}/{pattern}" for directory in directories]

    @staticmethod
    def _find_files(fs, base_path: str, directories: list[str], pattern: str):
        file_paths = []
        for glob_path in FileManagerHelper._glob_paths(base_path, directories, pattern):
            for file in fs.glob(glob_path):
                file_paths.append(file)
        return file_paths

    @staticmethod
    def handle_sub_directory_for_tenants(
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
        if not org_id:
            raise OrgIdNotValid()
        base_path = Path(settings.PROMPT_STUDIO_FILE_PATH)
        file_path: Path = base_path / org_id / user_id / tool_id
        extract_file_path: Path = Path(file_path, "extract")
        summarize_file_path: Path = Path(file_path, "summarize")
        if is_create:
            try:
                os.makedirs(file_path, exist_ok=True)
                os.makedirs(extract_file_path, exist_ok=True)
                os.makedirs(summarize_file_path, exist_ok=True)
            except OSError as e:
                logger.error(f"Error while creating {file_path}: {e}")
                raise TenantDirCreationError
        return str(file_path)
