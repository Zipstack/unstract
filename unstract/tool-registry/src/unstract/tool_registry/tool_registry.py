import logging
import os
from typing import Any

from unstract.sdk1.exceptions import FileStorageError
from unstract.sdk1.file_storage import EnvHelper, FileStorage, StorageType
from unstract.tool_registry.constants import PropKey, ToolJsonField, ToolKey
from unstract.tool_registry.dto import Tool
from unstract.tool_registry.helper import ToolRegistryHelper
from unstract.tool_registry.schema_validator import JsonSchemaValidator

logger = logging.getLogger(__name__)


class ToolRegistry:
    REGISTRY_FILE = "registry.yaml"
    PRIVATE_TOOL_CONFIG_FILE = "private_tools.json"
    PUBLIC_TOOL_CONFIG_FILE = "public_tools.json"

    def __init__(
        self,
        private_tools: str = PRIVATE_TOOL_CONFIG_FILE,
        public_tools: str = PUBLIC_TOOL_CONFIG_FILE,
        registry_file: str = REGISTRY_FILE,
    ) -> None:
        """ToolRegistry class for managing activated tools listed in the Tools
        Registry.

        The ToolRegistry class provides methods to interact with various tools
        that are listed in the registry.yaml file. It serves as a central hub
        for accessing and utilizing these tools within an application.

        Methods:
            - remove_tool_by_uid(tool_id): Remove a Tool from registry.
            - list_tools_urls(): List all tools URLs available in the registry.
            - get_available_tools(): List all tools available in the registry.
            - get_tool_spec_by_tool_id(): Get json schema/ Spec of a tool.
            - get_tool_properties_by_tool_id(): Get properties of a tool.
            - get_tool_icon__by_tool_id(): Get icon of a tool.
        """
        directory = os.getenv("TOOL_REGISTRY_CONFIG_PATH")
        if not directory:
            raise ValueError(
                "Env 'TOOL_REGISTRY_CONFIG_PATH' is not set, please add the tool "
                "registry JSONs and YAML to a directory and set the env."
            )

        self.fs = self._get_storage_credentials()

        self.helper = ToolRegistryHelper(
            registry=os.path.join(directory, registry_file),
            private_tools_file=os.path.join(directory, private_tools),
            public_tools_file=os.path.join(directory, public_tools),
            fs=self.fs,
        )

    def _get_storage_credentials(self) -> FileStorage:
        try:
            fs = EnvHelper.get_storage(
                StorageType.PERMANENT, "TOOL_REGISTRY_STORAGE_CREDENTIALS"
            )
            return fs
        except KeyError as e:
            logger.error(f"Required credentials is missing in the env: {str(e)}")
            raise e
        except FileStorageError as e:
            logger.error(
                "Error while initialising storage: %s",
                e,
                stack_info=True,
                exc_info=True,
            )
            raise e

    def remove_tool_by_uid(self, tool_id: str) -> None:
        """remove_tool_by_uid.

        Args:
            tool_id (str): tool unique id
        """
        try:
            tools: dict[str, Any] = self.helper.get_all_tools_from_disk()
            tool_data: dict[str, Any] = tools.pop(tool_id, {})
            if not tool_data:
                logger.warning(f"Tool '{tool_id}' not found in the JSON file.")
                return
            image_url: str = tool_data.get("image_url", "")

            self.helper.remove_tool_from_registry(image_url=image_url)
            logger.info(f"Tool '{tool_id}' removed from registry successfully.")
            self.helper.save_tools(data=tools)
            logger.info(f"Tool '{tool_id}' removed from tools file successfully.")
        except Exception as e:
            logger.exception(f"An error occurred: {str(e)}")

    def list_tools_urls(self) -> list[str]:
        """List all the tools available in the registry."""
        tools: list[str] = self.helper.get_all_registry_tools()
        return tools

    def fetch_all_tools(self, filter: list[str] = []) -> list[Tool]:
        """Get all tools from json with optional filter.

        Args:
            filter (list[str], optional): filter. Defaults to [].

        Returns:
            list[dict[str, Any]]: Tools
        """
        tools_list: list[Tool] = []
        tools = self.helper.get_all_tools_from_disk()
        for tool_uid, data in tools.items():
            properties = data.get(ToolJsonField.PROPERTIES)
            spec = data.get(ToolJsonField.SPEC)
            if not properties and not spec:
                continue
            tool_data = Tool.from_dict(tool_uid, data)
            tools_list.append(tool_data)
        return tools_list

    def get_tool_by_uid(self, uid: str) -> Tool | None:
        """Get tools from json.

        Args:
            uid (str): Tool Uid.

        Returns:
            list[dict[str, Any]]: Tools
        """
        tools = self.helper.get_all_tools_from_disk()
        data = tools.get(uid)
        if not data:
            return None
        properties = data.get(ToolJsonField.PROPERTIES)
        spec = data.get(ToolJsonField.SPEC)
        if not properties and not spec:
            return None
        tool_data = Tool.from_dict(uid, data)
        return tool_data

    def fetch_tools_descriptions(self) -> list[dict[str, Any]]:
        """Get all available tools with specific fields.

        Result will be in a format with the fields
        - name
        - description
        - function_name
        - icon

        Returns:
            list[dict[str, Any]]: _description_
        """
        tools_list = []
        tools = self.helper.get_all_tools_from_disk()
        for tool, configuration in tools.items():
            data: dict[str, Any] | None = configuration.get("properties")
            icon = configuration.get("icon", "")
            if not data:
                continue
            tool_data = {
                ToolKey.NAME: data.get(PropKey.DISPLAY_NAME),
                ToolKey.DESCRIPTION: data.get(PropKey.DESCRIPTION),
                ToolKey.ICON: icon,
                ToolKey.FUNCTION_NAME: data.get(PropKey.FUNCTION_NAME),
            }
            tools_list.append(tool_data)
        return tools_list

    def get_tool_spec_by_tool_id(self, tool_id: str) -> dict[str, Any]:
        """Get Tool Spec.

        Args:
            tool_id (str): _description_

        Returns:
            dict[str, Any]: _description_
        """
        tools = self.helper.get_all_tools_from_disk()
        spec: dict[str, Any] = tools.get(tool_id, {}).get("spec", {})
        return spec

    def get_tool_properties_by_tool_id(self, tool_id: str) -> dict[str, Any]:
        """Get tool properties.

        Args:
            tool_id (str): _description_

        Returns:
            dict[str, Any]: _description_
        """
        tools = self.helper.get_all_tools_from_disk()
        properties: dict[str, Any] = tools.get(tool_id, {}).get("properties", {})
        return properties

    def get_tool_icon_by_tool_id(self, tool_id: str) -> dict[str, Any]:
        """Get tool icon using tool uid.

        Args:
            tool_id (str): _description_

        Returns:
            dict[str, Any]: _description_
        """
        tools = self.helper.get_all_tools_from_disk()
        icon: dict[str, Any] = tools.get(tool_id, {}).get("icon", {})
        return icon

    def validate_schema_with_data(
        self, schema: dict[str, Any], data: dict[str, Any]
    ) -> None:
        """Validate input data with JsonSchema.

        Returns:
            dict[str, Any]: _description_
        """
        validator = JsonSchemaValidator(schema=schema)
        validator.validate_data(data=data)
