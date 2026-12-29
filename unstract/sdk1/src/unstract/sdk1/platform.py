import json
import logging
from typing import Any, Self

import requests
from requests import RequestException, Response
from requests.exceptions import ConnectionError, HTTPError
from unstract.sdk1.constants import (
    AdapterKeys,
    Common,
    LogLevel,
    MimeType,
    PlatformModelIds,
    PromptStudioKeys,
    PublicAdapterKeys,
    RequestHeader,
    ToolEnv,
)
from unstract.sdk1.exceptions import SdkError
from unstract.sdk1.tool.base import BaseTool
from unstract.sdk1.tool.stream import StreamMixin
from unstract.sdk1.utils.common import Utils
from unstract.sdk1.utils.retry_utils import retry_platform_service_call

logger = logging.getLogger(__name__)


class PlatformHelper:
    """Helper to interact with platform service.

    Notes:
        - PLATFORM_SERVICE_API_KEY environment variable is required.
    """

    def __init__(
        self: Self,
        tool: BaseTool,
        platform_host: str,
        platform_port: str,
        request_id: str | None = None,
    ) -> None:
        """Constructor for helper to connect to platform service.

        Args:
            tool (AbstractTool): Instance of AbstractTool
            platform_host (str): Host of platform service
            platform_port (str): Port of platform service
            request_id (str | None, optional): Request ID for the service.
                Defaults to None.
        """
        self.tool = tool
        self.base_url = PlatformHelper.get_platform_base_url(platform_host, platform_port)
        self.bearer_token = tool.get_env_or_die(ToolEnv.PLATFORM_API_KEY)
        self.request_id = request_id

    @classmethod
    def get_platform_base_url(
        cls: type[Self],
        platform_host: str,
        platform_port: str,
    ) -> str:
        """Make base url from host and port.

        Args:
            platform_host (str): Host of platform service
            platform_port (str): Port of platform service

        Returns:
            str: URL to the platform service
        """
        if platform_host[-1] == "/":
            return f"{platform_host[:-1]}:{platform_port}"
        return f"{platform_host}:{platform_port}"

    @classmethod
    def is_public_adapter(cls: type[Self], adapter_id: str) -> bool:
        """Check if the given adapter_id is one of the public adapter keys.

        This method iterates over the attributes of the PublicAdapterKeys class
        and checks if the provided adapter_id matches any of the attribute values.

        Args:
            adapter_id (str): The ID of the adapter to check.

        Returns:
            bool: True if the adapter_id matches any public adapter key,
            False otherwise.
        """
        try:
            for attr in dir(PublicAdapterKeys):
                if getattr(PublicAdapterKeys, attr) == adapter_id:
                    return True
            return False
        except Exception as e:
            logger.warning(
                f"Unable to determine if adapter_id: {adapter_id}"
                f"is public or not: {str(e)}"
            )
            return False

    @classmethod
    def is_platform_model(cls: type[Self], adapter_instance_id: str) -> bool:
        """True for a `platform:<role>` id (an Unstract-funded model)."""
        return bool(adapter_instance_id) and adapter_instance_id.startswith(
            PlatformModelIds.PREFIX
        )

    @classmethod
    @retry_platform_service_call
    def _get_platform_model_configuration(
        cls: type[Self], tool: BaseTool | StreamMixin, role: str
    ) -> dict[str, Any]:
        """Fetch an Unstract-funded model config by role from platform service.

        Same transport and retry behaviour as `_get_adapter_configuration`; the
        shape of the returned dict is identical.
        """
        try:
            caller_key = tool.get_env_or_die(PlatformModelIds.CALLER_KEY_ENV)
        except SdkError as e:
            raise SdkError(
                "Unable to use platform models: platform models are not "
                "configured for this deployment."
            ) from e
        platform_host = tool.get_env_or_die(ToolEnv.PLATFORM_HOST)
        platform_port = tool.get_env_or_die(ToolEnv.PLATFORM_PORT)
        bearer_token = tool.get_env_or_die(ToolEnv.PLATFORM_API_KEY)

        url = f"{cls.get_platform_base_url(platform_host, platform_port)}/platform_model"
        headers = {
            "Authorization": f"Bearer {bearer_token}",
            PlatformModelIds.CALLER_KEY_HEADER: caller_key,
        }
        try:
            response = requests.get(url, headers=headers, params={"role": role})
            response.raise_for_status()
            adapter_data: dict[str, Any] = response.json()
            adapter_name = adapter_data.pop("adapter_name", "")
            adapter_data.pop("adapter_type", "")
            adapter_data[Common.ADAPTER_NAME] = adapter_name
            tool.stream_log(
                f"Retrieved platform model config for role '{role}'",
                level=LogLevel.DEBUG,
            )
        except HTTPError as e:
            if hasattr(e, "response") and e.response is not None:
                if e.response.status_code in (502, 503, 504):
                    raise  # Re-raise to allow retry decorator to retry
            default_err = (
                "Error while calling the platform service, please contact the admin."
            )
            msg = Utils.get_msg_from_request_exc(
                err=e, message_key="error", default_err=default_err
            )
            raise SdkError(f"Error retrieving platform model. {msg}") from e
        return adapter_data

    @classmethod
    @retry_platform_service_call
    def _get_adapter_configuration(
        cls: type[Self],
        tool: BaseTool | StreamMixin,
        adapter_instance_id: str,
    ) -> dict[str, Any]:
        """Get Adapter.

        Get the adapter config from platform service
        using the adapter_instance_id. This method automatically
        retries on connection errors with exponential backoff.

        Retry behavior is configurable via environment variables:
        - PLATFORM_SERVICE_MAX_RETRIES (default: 3)
        - PLATFORM_SERVICE_BASE_DELAY (default: 1.0s)
        - PLATFORM_SERVICE_MULTIPLIER (default: 2.0)
        - PLATFORM_SERVICE_JITTER (default: true)

        Args:
            adapter_instance_id (str): Adapter instance ID

        Returns:
            dict[str, Any]: Config stored for the adapter
        """
        platform_host = tool.get_env_or_die(ToolEnv.PLATFORM_HOST)
        platform_port = tool.get_env_or_die(ToolEnv.PLATFORM_PORT)
        bearer_token = tool.get_env_or_die(ToolEnv.PLATFORM_API_KEY)

        url = (
            f"{cls.get_platform_base_url(platform_host, platform_port)}/adapter_instance"
        )
        query_params = {AdapterKeys.ADAPTER_INSTANCE_ID: adapter_instance_id}
        headers = {"Authorization": f"Bearer {bearer_token}"}
        try:
            response = requests.get(url, headers=headers, params=query_params)
            response.raise_for_status()
            adapter_data: dict[str, Any] = response.json()

            # Removing name and type to avoid migration for already indexed records
            adapter_name = adapter_data.pop("adapter_name", "")
            adapter_type = adapter_data.pop("adapter_type", "")
            provider = adapter_data.get("adapter_id", "").split("|")[0]
            # Store adapter name under a private key for use in error messages.
            # This key is stripped before hashing in index key generation.
            adapter_data[Common.ADAPTER_NAME] = adapter_name
            # TODO: Print metadata after redacting sensitive information
            tool.stream_log(
                f"Retrieved adapter config — name: '{adapter_name}', "
                f"type: '{adapter_type}', provider: '{provider}'",
                level=LogLevel.DEBUG,
            )
        except HTTPError as e:
            # Check if this is a retryable HTTP error (502, 503, 504)
            # If so, re-raise it so the retry decorator can handle it
            if hasattr(e, "response") and e.response is not None:
                if e.response.status_code in (502, 503, 504):
                    raise  # Re-raise to allow retry decorator to retry

            # Non-retryable error - convert to SdkError
            default_err = (
                "Error while calling the platform service, please contact the admin."
            )
            msg = Utils.get_msg_from_request_exc(
                err=e, message_key="error", default_err=default_err
            )
            raise SdkError(f"Error retrieving adapter. {msg}") from e
        return adapter_data

    @classmethod
    def get_adapter_config(
        cls: type[Self], tool: BaseTool | StreamMixin, adapter_instance_id: str
    ) -> dict[str, Any] | None:
        """Get adapter spec by the help of unstract DB tool.

        This method first checks if the adapter_instance_id matches
        any of the public adapter keys. If it matches, the configuration
        is fetched from environment variables. Otherwise, it connects to the
        platform service to retrieve the configuration.

        Args:
            tool (AbstractTool): Instance of AbstractTool
            adapter_instance_id (str): ID of the adapter instance
        Required env variables:
            PLATFORM_HOST: Host of platform service
            PLATFORM_PORT: Port of platform service
        Returns:
            dict[str, Any]: Config stored for the adapter
        """
        if cls.is_platform_model(adapter_instance_id):
            role = adapter_instance_id[len(PlatformModelIds.PREFIX) :]
            if role not in PlatformModelIds.ROLES:
                raise SdkError(f"Unknown platform model: {adapter_instance_id}")
            try:
                return cls._get_platform_model_configuration(tool, role)
            except ConnectionError as e:
                raise SdkError(
                    "Unable to connect to platform service, please contact the admin."
                ) from e

        # Check if the adapter ID matches any public adapter keys
        if PlatformHelper.is_public_adapter(adapter_id=adapter_instance_id):
            adapter_metadata_config = tool.get_env_or_die(adapter_instance_id)
            adapter_metadata = json.loads(adapter_metadata_config)
            return adapter_metadata

        tool.stream_log(
            "Retrieving adapter configuration from platform service",
            level=LogLevel.DEBUG,
        )

        try:
            return cls._get_adapter_configuration(tool, adapter_instance_id)
        except ConnectionError as e:
            raise SdkError(
                "Unable to connect to platform service, please contact the admin."
            ) from e

    def _get_headers(self: Self, headers: dict[str, str] | None = None) -> dict[str, str]:
        """Get default headers for requests.

        Returns:
            dict[str, str]: Default headers including request ID and authorization
        """
        request_headers = {
            RequestHeader.REQUEST_ID: self.request_id,
            RequestHeader.AUTHORIZATION: f"Bearer {self.bearer_token}",
        }
        if headers:
            request_headers.update(headers)
        return request_headers

    @retry_platform_service_call
    def _call_service(
        self: Self,
        url_path: str,
        payload: dict[str, Any] | None = None,
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        method: str = "GET",
    ) -> dict[str, Any]:
        """Talks to platform-service to make GET / POST calls.

        Only GET calls are made to platform-service though functionality exists.
        This method automatically retries on connection errors with exponential backoff.

        Retry behavior is configurable via environment variables:
        - PLATFORM_SERVICE_MAX_RETRIES (default: 3)
        - PLATFORM_SERVICE_BASE_DELAY (default: 1.0s)
        - PLATFORM_SERVICE_MULTIPLIER (default: 2.0)
        - PLATFORM_SERVICE_JITTER (default: true)

        Args:
            url_path (str): URL path to the service endpoint
            payload (dict, optional): Payload to send in the request body
            params (dict, optional): Query parameters to include in the request
            headers (dict, optional): Headers to include in the request
            method (str): HTTP method to use for the request (GET or POST)

        Returns:
            dict: Response from the platform service

            Sample Response:
            {
                "status": "OK",
                "error": "",
                structure_output : {}
            }
        """
        url: str = f"{self.base_url}/{url_path}"
        req_headers = self._get_headers(headers)
        response: Response = Response()
        try:
            if method.upper() == "POST":
                response = requests.post(
                    url=url, json=payload, params=params, headers=req_headers
                )
            elif method.upper() == "GET":
                response = requests.get(url=url, params=params, headers=req_headers)
            else:
                raise ValueError(f"Unsupported HTTP method: {method}")

            response.raise_for_status()
        except ConnectionError as connect_err:
            logger.exception("Connection error to platform service")
            msg = (
                "Unable to connect to platform service. Retrying with backoff, "
                "please contact admin if retries ultimately fail."
            )
            self.tool.stream_log(msg, level=LogLevel.ERROR)
            raise ConnectionError(msg) from connect_err
        except RequestException as e:
            # Extract error information from the response if available
            error_message = str(e)
            content_type = response.headers.get("Content-Type", "").lower()
            if MimeType.JSON in content_type:
                response_json = response.json()
                if "error" in response_json:
                    error_message = response_json["error"]
            elif response.text:
                error_message = response.text

            # For 404 errors on tool lookups, raise exception to allow fallback
            # For other errors, exit immediately (existing behavior)
            if response.status_code == 404 and url_path in [
                "custom_tool_instance",
                "agentic_tool_instance",
            ]:
                raise RequestException(
                    f"Error from platform service. {error_message}"
                ) from e

            self.tool.stream_error_and_exit(
                f"Error from platform service. {error_message}"
            )
        return response.json()

    def get_platform_details(self: Self) -> dict[str, Any] | None:
        """Obtains platform details associated with the platform key.

        Currently helps fetch organization ID related to the key.

        Returns:
            Optional[dict[str, Any]]: Dictionary containing the platform details
        """
        response = self._call_service(
            url_path="platform_details",
            payload=None,
            params=None,
            headers=None,
            method="GET",
        )
        return response.get("details")

    def get_prompt_studio_tool(self: Self, prompt_registry_id: str) -> dict[str, Any]:
        """Get exported custom tool by the help of unstract DB tool.

        Args:
            prompt_registry_id (str): ID of the prompt_registry_id
        Required env variables:
            PLATFORM_HOST: Host of platform service
            PLATFORM_PORT: Port of platform service
        """
        query_params = {PromptStudioKeys.PROMPT_REGISTRY_ID: prompt_registry_id}
        return self._call_service(
            url_path="custom_tool_instance",
            payload=None,
            params=query_params,
            headers=None,
            method="GET",
        )

    def get_agentic_studio_tool(self: Self, agentic_registry_id: str) -> dict[str, Any]:
        """Get exported agentic tool by the help of unstract DB tool.

        Args:
            agentic_registry_id (str): ID of the agentic_registry_id
        Required env variables:
            PLATFORM_HOST: Host of platform service
            PLATFORM_PORT: Port of platform service
        """
        query_params = {"agentic_registry_id": agentic_registry_id}
        return self._call_service(
            url_path="agentic_tool_instance",
            payload=None,
            params=query_params,
            headers=None,
            method="GET",
        )

    def get_llm_profile(self: Self, llm_profile_id: str) -> dict[str, Any]:
        """Get llm profile by the help of unstract DB tool.

        Args:
            llm_profile_id (str): ID of the llm_profile_id
        Required env variables:
            PLATFORM_HOST: Host of platform service
            PLATFORM_PORT: Port of platform service
        """
        query_params = {PromptStudioKeys.LLM_PROFILE_ID: llm_profile_id}
        return self._call_service(
            url_path="llm_profile_instance",
            payload=None,
            params=query_params,
            headers=None,
            method="GET",
        )
