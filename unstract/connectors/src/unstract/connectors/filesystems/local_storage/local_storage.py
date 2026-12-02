import logging
import os
from datetime import UTC, datetime
from typing import Any

from fsspec.implementations.dirfs import DirFileSystem
from fsspec.implementations.local import LocalFileSystem

from unstract.connectors.exceptions import ConnectorError, PathOutsideRootError
from unstract.connectors.filesystems.unstract_file_system import UnstractFileSystem

logger = logging.getLogger(__name__)


def _is_within(root: str, path: str) -> bool:
    return os.path.commonpath([root, path]) == root


class RootedLocalFileSystem(DirFileSystem):
    """A `LocalFileSystem` that cannot address anything outside `root`.

    Relative paths resolve under the root, as with any `DirFileSystem`. An
    absolute path is accepted only when it already lies under the root, so
    callers that build full paths from the configured root keep working.
    After joining, the real path (symlinks resolved) must still be under the
    real root; anything else raises `PathOutsideRootError`.

    The check resolves the path when it is joined, not when the file is
    opened, so a symlink swapped in between is not caught. Doing that needs
    write access inside the root on the backend host, which is outside what
    this guards against: a caller-supplied path.

    A listing still shows a symlink that points out of the root, with its
    target's size and mtime. Reading, writing or deleting through it is
    refused; hiding it would mean filtering every listing call for a
    connector that is not registered today.
    """

    # fsspec caches instances by constructor arguments, but the root is
    # resolved against the cwd and current symlinks: resolve it every time.
    cachable = False

    def __init__(self, root: str) -> None:
        if not root:
            raise ConnectorError("A root path is required for local storage.")
        self.root = os.path.normpath(os.path.abspath(os.path.expanduser(root)))
        self._real_root = os.path.realpath(self.root)
        if self._real_root == os.sep:
            raise ConnectorError("Local storage cannot be rooted at the filesystem root.")
        super().__init__(path=self._real_root, fs=LocalFileSystem())

    def _join(self, path):  # type: ignore[no-untyped-def]
        if isinstance(path, os.PathLike):
            path = os.fspath(path)
        if not isinstance(path, str):
            return super()._join(path)
        if os.path.isabs(path):
            path = self._relative_to_root(path)
        try:
            joined = super()._join(path)
        except ValueError as error:  # fsspec's own `..` escape check
            raise PathOutsideRootError(str(error)) from error
        if not _is_within(self._real_root, os.path.realpath(joined)):
            raise PathOutsideRootError(
                f"Path {path!r} is outside the local storage root."
            )
        return joined

    def _relative_to_root(self, path: str) -> str:
        normalized = os.path.normpath(path)
        for root in (self._real_root, self.root):
            if _is_within(root, normalized):
                relative = os.path.relpath(normalized, root)
                return "" if relative == "." else relative
        raise PathOutsideRootError(f"Path {path!r} is outside the local storage root.")


class LocalStorageFS(UnstractFileSystem):
    def __init__(self, settings: dict | None = None):  # type:ignore
        super().__init__("LocalStorage")
        self.local = RootedLocalFileSystem(settings["path"])  # type:ignore
        # Absolute, so File Management's root default and confinement check
        # compare like with like even when the setting was relative.
        self.path = self.local.root

    @staticmethod
    def get_id() -> str:
        return "localstorage|ded5e7f0-f527-416d-8d4a-19f559bd6da5"

    @staticmethod
    def get_name() -> str:
        return "LocalStorage File Server"

    @staticmethod
    def get_description() -> str:
        return "Access data in your LocalStorage"

    @staticmethod
    def get_icon() -> str:
        # TO DO: Add an icon for local storage
        return "/icons/connector-icons/S3.png"

    @staticmethod
    def get_json_schema() -> str:
        f = open(f"{os.path.dirname(__file__)}/static/json_schema.json")
        schema = f.read()
        f.close()
        return schema

    @staticmethod
    def requires_oauth() -> bool:
        return False

    @staticmethod
    def python_social_auth_backend() -> str:
        return ""

    @staticmethod
    def can_write() -> bool:
        return True

    @staticmethod
    def can_read() -> bool:
        return True

    def get_fsspec_fs(self) -> Any:
        return self.local

    def extract_metadata_file_hash(self, metadata: dict[str, Any]) -> str | None:
        """Extracts a unique file hash from metadata.

        Args:
            metadata (dict): Metadata dictionary obtained from fsspec.

        Returns:
            Optional[str]: The file hash in hexadecimal format or None if not found.
        """
        logger.error(f"[LocalStorage] File hash not found for the metadata: {metadata}")
        return None

    def is_dir_by_metadata(self, metadata: dict[str, Any]) -> bool:
        """Check if the given path is a directory.

        Args:
            metadata (dict): Metadata dictionary obtained from fsspec or cloud API.

        Returns:
            bool: True if the path is a directory, False otherwise.
        """
        return metadata.get("type") == "directory"

    def extract_modified_date(self, metadata: dict[str, Any]) -> datetime | None:
        """Extract the last modified date from local filesystem metadata.

        Args:
            metadata: File metadata dictionary from fsspec

        Returns:
            datetime object or None if not available
        """
        # Try common keys across providers
        mtime = None
        for key in ("mtime", "modified", "last_modified", "LastModified"):
            if key in metadata:
                mtime = metadata[key]
                break
        if isinstance(mtime, datetime):
            dt = mtime if mtime.tzinfo else mtime.replace(tzinfo=UTC)
            return dt.astimezone(UTC)
        if isinstance(mtime, (int, float)):
            # Unix timestamp (seconds)
            return datetime.fromtimestamp(mtime, tz=UTC)
        if isinstance(mtime, str):
            s = mtime.strip()
            # Handle trailing 'Z'
            if s.endswith("Z"):
                s = s[:-1] + "+00:00"
            try:
                dt = datetime.fromisoformat(s)
            except ValueError:
                # Fall back: numeric string
                try:
                    return datetime.fromtimestamp(float(s), tz=UTC)
                except Exception:
                    logger.debug(
                        f"[LocalStorage] Unparseable modified date in metadata: {metadata}"
                    )
                    return None
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            return dt.astimezone(UTC)
        logger.debug(f"[LocalStorage] No modified date found in metadata: {metadata}")
        return None

    def test_credentials(self, *args, **kwargs) -> bool:  # type:ignore
        """To test credentials for LocalStorage."""
        is_dir = False
        try:
            is_dir = bool(self.get_fsspec_fs().isdir(""))
        except Exception as e:
            raise ConnectorError(
                f"Error while connecting to local storage: {str(e)}"
            ) from e
        if not is_dir:
            raise ConnectorError(
                "Unable to connect to local storage, "
                "please check the connection settings."
            )
        return True
