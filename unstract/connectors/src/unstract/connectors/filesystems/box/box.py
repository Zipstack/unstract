import json
import logging
import os
from datetime import UTC, datetime
from json import JSONDecodeError
from typing import Any

from boxfs import BoxFileSystem
from boxsdk import JWTAuth
from boxsdk.exception import BoxOAuthException

from unstract.connectors.exceptions import ConnectorError
from unstract.connectors.filesystems.unstract_file_system import UnstractFileSystem

logger = logging.getLogger(__name__)
logging.getLogger("boxsdk").setLevel(logging.ERROR)


class BoxFS(UnstractFileSystem):
    def __init__(self, settings: dict[str, Any]):
        super().__init__("Box connector")
        settings_dict = {}
        if "box_app_settings" in settings:
            try:
                settings_dict = json.loads(settings["box_app_settings"])
                if not isinstance(settings_dict, dict):
                    raise ConnectorError(
                        "Box app settings should be a valid JSON.",
                        safe_to_show=True,
                        treat_as_user_message=True,
                    )
            except JSONDecodeError as e:
                raise ConnectorError(
                    f"Error while decoding app settings into a JSON: {e}",
                    safe_to_show=True,
                )

        try:
            oauth = JWTAuth.from_settings_dictionary(settings_dict)
            root_id = 0
            self.box_fs = BoxFileSystem(
                oauth=oauth, root_id=root_id, use_listings_cache=False
            )
        except ValueError as e:
            raise ConnectorError(
                f"Error initialising from Box app settings: {e}",
                treat_as_user_message=True,
            )
        except KeyError as e:
            raise ConnectorError(
                f"Expected a key {e} in the Box app settings",
                safe_to_show=True,
                treat_as_user_message=True,
            )
        except BoxOAuthException as e:
            raise ConnectorError(
                f"Error initialising from Box app settings: {e.message}",
                treat_as_user_message=True,
            )

        # #  TODO: Remove this block once ServiceKeyAuth works, retaining it for testing
        # # Refer https://forum.box.com/t/free-developer-accounts-please-read/152/3
        # from boxsdk import Client, OAuth2
        # client_id = ""
        # client_secret = ""
        # access_token = ""
        # auth = OAuth2(
        #     client_id=client_id,
        #     client_secret=client_secret,
        #     access_token=access_token,
        # )
        # client = Client(auth)
        # self.box_fs = BoxFileSystem(
        #     client=client
        # )

    @staticmethod
    def get_id() -> str:
        return "box|4d94d237-ce4b-45d8-8f34-ddeefc37c0bf"

    @staticmethod
    def get_name() -> str:
        return "Box connector"

    @staticmethod
    def get_description() -> str:
        return "Fetch and store data to and from the Box content management system"

    @staticmethod
    def get_icon() -> str:
        return "/icons/connector-icons/Box.png"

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

    def get_fsspec_fs(self) -> BoxFileSystem:
        return self.box_fs

    def extract_metadata_file_hash(self, metadata: dict[str, Any]) -> str | None:
        """Extracts a unique file hash from metadata.

        Args:
            metadata (dict): Metadata dictionary obtained from fsspec.

        Returns:
            Optional[str]: The file hash in hexadecimal format or None if not found.
        """
        logger.error(f"[Box] File hash not found for the metadata: {metadata}")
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
        """Extract the last modified date from metadata.

        Args:
            metadata: File metadata dictionary from Box/fsspec.

        Returns:
            A timezone-aware datetime (UTC) or None if not available.
        """
        # Common Box/fsspec keys in order of specificity
        value = (
            metadata.get("modified_at")
            or metadata.get("content_modified_at")
            or metadata.get("modified")
            or metadata.get("last_modified")
            or metadata.get("updated_at")
            or metadata.get("updated")
            or metadata.get("client_modified")
            or metadata.get("server_modified")
            or metadata.get("mtime")
        )
        if value is None:
            return None
        try:
            if isinstance(value, datetime):
                dt = value if value.tzinfo else value.replace(tzinfo=UTC)
                return dt.astimezone(UTC)
            if isinstance(value, (int, float)):
                return datetime.fromtimestamp(value, tz=UTC)
            if isinstance(value, str):
                # Normalize 'Z' suffix to '+00:00' for fromisoformat compatibility
                v = value.strip().replace("Z", "+00:00")
                dt = datetime.fromisoformat(v)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=UTC)
                return dt.astimezone(UTC)
        except (ValueError, TypeError) as e:
            logger.debug(
                "[Box] Failed to parse modified date (keys=%s): %s",
                list(metadata.keys()),
                e,
            )
        return None

    def test_credentials(self) -> bool:
        """To test credentials for the Box connector."""
        is_dir = False
        try:
            is_dir = bool(self.get_fsspec_fs().isdir("/"))
        except Exception as e:
            raise ConnectorError(
                f"Error from Box while testing connection: {str(e)}"
            ) from e
        if not is_dir:
            raise ConnectorError(
                "Unable to connect to Box, please check the connection settings.",
                safe_to_show=True,
            )
        return True
