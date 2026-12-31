from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING

import litellm
from llama_index.core.embeddings import BaseEmbedding
from pydantic import ValidationError
from unstract.sdk1.adapters.blank_credentials import check_vertex_route
from unstract.sdk1.adapters.constants import Common
from unstract.sdk1.adapters.destinations import (
    check_adapter_destinations,
    check_validated_destinations,
)
from unstract.sdk1.adapters.embedding1 import adapters
from unstract.sdk1.constants import Common as SdkCommon
from unstract.sdk1.constants import ToolEnv
from unstract.sdk1.exceptions import SdkError, parse_litellm_err
from unstract.sdk1.platform import PlatformHelper
from unstract.sdk1.utils.callback_manager import CallbackManager
from unstract.sdk1.utils.retry_utils import (
    acall_with_retry,
    call_with_retry,
    is_retryable_litellm_error,
    pop_litellm_retry_kwargs,
)

if TYPE_CHECKING:
    from unstract.sdk1.tool.base import BaseTool

logger = logging.getLogger(__name__)

litellm.drop_params = True

# Asymmetric embedding models need an input_type (query|passage); other
# providers reject the field, so it's sent only for this prefix.
_NVIDIA_NIM_MODEL_PREFIX = "nvidia_nim/"


class Embedding:
    """Unified embedding interface powered by LiteLLM.

    Internally invokes Unstract embedding adapters.

    Accepts either of the following pairs for init:
    - adapter ID and metadata       (e.g. test connection)
    - adapter instance ID and tool  (e.g. edit adapter)
    """

    _TEST_SNIPPET = "Hello, I am Unstract"

    def __init__(
        self,
        adapter_id: str = "",
        adapter_metadata: dict[str, object] = None,
        adapter_instance_id: str = "",
        tool: BaseTool | None = None,
        kwargs: dict[str, object] = None,
    ) -> None:
        """Initialize the Embedding interface.

        Args:
            adapter_id: Adapter identifier for embedding model
            adapter_metadata: Configuration metadata for the adapter
            adapter_instance_id: Instance identifier for the adapter
            tool: BaseTool instance for tool-specific operations
            kwargs: Additional keyword arguments for configuration
        """
        if adapter_metadata is None:
            adapter_metadata = {}
        if kwargs is None:
            kwargs = {}
        try:
            embedding_config = None

            if adapter_instance_id:
                if not tool:
                    raise SdkError(
                        "Broken LLM adapter tool binding: " + adapter_instance_id
                    )
                embedding_config = PlatformHelper.get_adapter_config(
                    tool, adapter_instance_id
                )

            if embedding_config:
                self._adapter_id = embedding_config[Common.ADAPTER_ID]
                self._adapter_metadata = embedding_config[Common.ADAPTER_METADATA]
                self._adapter_instance_id = adapter_instance_id
                self._adapter_name = embedding_config.pop(SdkCommon.ADAPTER_NAME, "")
                self._tool = tool
            else:
                self._adapter_id = adapter_id
                if adapter_metadata:
                    self._adapter_metadata = adapter_metadata
                    self._tool = tool
                else:
                    self._adapter_metadata = adapters[self._adapter_id][Common.METADATA]
                self._adapter_instance_id = ""
                self._adapter_name = ""
                self._tool = None

            # Retrieve the adapter class.
            self.adapter = adapters[self._adapter_id][Common.MODULE]
        except KeyError as e:
            raise SdkError(
                "Embedding adapter not supported: " + adapter_id or adapter_instance_id,
                safe_to_show=True,
            ) from e

        # Before the test embedding below is sent: refuse an internal
        # destination.
        check_adapter_destinations(
            self.adapter,
            self._adapter_metadata,
            adapter_instance_id=self._adapter_instance_id,
        )

        try:
            self.platform_kwargs: dict[str, object] = kwargs
            self.kwargs: dict[str, object] = self.adapter.validate(self._adapter_metadata)
            # Refuse a keyless call LiteLLM would route to Vertex AI, which
            # would run on the pod's own Google identity (UN-4757).
            check_vertex_route(self.kwargs)
            self._cost_model: str | None = self.kwargs.pop("cost_model", None)
            # Client-side batching hint, not an API field — keep it off the wire.
            self.kwargs.pop("embed_batch_size", None)
        except (ValidationError, ValueError) as e:
            raise SdkError(
                f"Invalid embedding adapter metadata for {self._get_adapter_info()}: {e}",
                safe_to_show=True,
            ) from e

        # Again on what LiteLLM will be given, which can name the destination
        # under LiteLLM's own keys.
        check_validated_destinations(
            self.adapter,
            self._adapter_metadata,
            self.kwargs,
            adapter_instance_id=self._adapter_instance_id,
        )

        # Test connection - wrap in error handling
        try:
            self._length = len(self.get_embedding(self._TEST_SNIPPET))
        except Exception as e:
            raise parse_litellm_err(e, self._get_adapter_info()) from e

    def _get_adapter_info(self) -> str:
        """Build a display string identifying this adapter for errors."""
        name = self.adapter.get_name()
        if self._adapter_name:
            return f"{self._adapter_name} ({name})"
        return name

    def _prepare_call(self, input_type: str | None) -> tuple[str, dict, int | None]:
        """Split model/retries out of kwargs and inject input_type when applicable."""
        kwargs = self.kwargs.copy()
        model = kwargs.pop("model")
        max_retries = pop_litellm_retry_kwargs(kwargs, self._get_adapter_info())
        if input_type and str(model).startswith(_NVIDIA_NIM_MODEL_PREFIX):
            kwargs["input_type"] = input_type
        return model, kwargs, max_retries

    def get_embedding(self, text: str, input_type: str = "query") -> list[float]:
        """Return embedding vector for query string."""
        try:
            model, kwargs, max_retries = self._prepare_call(input_type)
            resp = call_with_retry(
                lambda: litellm.embedding(model=model, input=[text], **kwargs),
                max_retries=max_retries,
                retry_predicate=is_retryable_litellm_error,
                description=self._get_adapter_info(),
            )
            return resp["data"][0]["embedding"]
        except Exception as e:
            raise parse_litellm_err(e, self._get_adapter_info()) from e

    def get_embeddings(
        self, texts: list[str], input_type: str = "passage"
    ) -> list[list[float]]:
        """Return embedding vectors for list of query strings."""
        try:
            model, kwargs, max_retries = self._prepare_call(input_type)
            resp = call_with_retry(
                lambda: litellm.embedding(model=model, input=texts, **kwargs),
                max_retries=max_retries,
                retry_predicate=is_retryable_litellm_error,
                description=self._get_adapter_info(),
            )
            return [data["embedding"] for data in resp["data"]]
        except Exception as e:
            raise parse_litellm_err(e, self._get_adapter_info()) from e

    async def get_aembedding(self, text: str, input_type: str = "query") -> list[float]:
        """Return async embedding vector for query string."""
        try:
            model, kwargs, max_retries = self._prepare_call(input_type)
            resp = await acall_with_retry(
                lambda: litellm.aembedding(model=model, input=[text], **kwargs),
                max_retries=max_retries,
                retry_predicate=is_retryable_litellm_error,
                description=self._get_adapter_info(),
            )
            return resp["data"][0]["embedding"]
        except Exception as e:
            raise parse_litellm_err(e, self._get_adapter_info()) from e

    async def get_aembeddings(
        self, texts: list[str], input_type: str = "passage"
    ) -> list[list[float]]:
        """Return async embedding vectors for list of query strings."""
        try:
            model, kwargs, max_retries = self._prepare_call(input_type)
            resp = await acall_with_retry(
                lambda: litellm.aembedding(model=model, input=texts, **kwargs),
                max_retries=max_retries,
                retry_predicate=is_retryable_litellm_error,
                description=self._get_adapter_info(),
            )
            return [data["embedding"] for data in resp["data"]]
        except Exception as e:
            raise parse_litellm_err(e, self._get_adapter_info()) from e

    def test_connection(self) -> bool:
        """Test connection to the embedding provider."""
        return self._length > 0


class EmbeddingCompat(BaseEmbedding):
    """Compatibility wrapper for Embedding."""

    def __init__(
        self,
        adapter_id: str = "",
        adapter_metadata: dict[str, object] = None,
        adapter_instance_id: str = "",
        tool: BaseTool | None = None,
        kwargs: dict[str, object] = None,
    ) -> None:
        """Initialize the EmbeddingCompat wrapper for compatibility.

        Args:
            adapter_id: Adapter identifier for embedding model
            adapter_metadata: Configuration metadata for the adapter
            adapter_instance_id: Instance identifier for the adapter
            tool: BaseTool instance for tool-specific operations
            kwargs: Additional keyword arguments for configuration
        """
        adapter_metadata = adapter_metadata or {}
        kwargs = kwargs or {}
        super().__init__(**kwargs)

        # For compatibility with Prompt Service, SDK indexing and VectorDB.
        self._embedding_instance = Embedding(
            adapter_id=adapter_id,
            adapter_metadata=adapter_metadata,
            adapter_instance_id=adapter_instance_id,
            tool=tool,
            kwargs=kwargs,
        )
        self._length = self._embedding_instance._length
        self._tool = tool

        # For compatibility with SDK Callback Manager.
        # Prefer cost_model (actual model name) for pricing lookup accuracy,
        # falling back to the model/deployment name used for routing.
        self.model_name = (
            self._embedding_instance._cost_model
            or self._embedding_instance.kwargs.get("model", "")
        )
        self.callback_manager = None

        if not PlatformHelper.is_public_adapter(
            adapter_id=self._embedding_instance._adapter_instance_id
        ):
            if self._tool:
                platform_api_key = self._embedding_instance._tool.get_env_or_die(
                    ToolEnv.PLATFORM_API_KEY
                )
            else:
                platform_api_key = os.environ.get(ToolEnv.PLATFORM_API_KEY, "")

            CallbackManager.set_callback(
                platform_api_key=platform_api_key,
                model=self,
                kwargs={
                    **self._embedding_instance.platform_kwargs,
                    "adapter_instance_id": self._embedding_instance._adapter_instance_id,
                },
            )

    def _get_query_embedding(self, query: str) -> list[float]:
        return self._embedding_instance.get_embedding(query, input_type="query")

    def _get_text_embedding(self, text: str) -> list[float]:
        return self._embedding_instance.get_embedding(text, input_type="passage")

    def _get_text_embeddings(self, texts: list[str]) -> list[list[float]]:
        return self._embedding_instance.get_embeddings(texts, input_type="passage")

    def get_query_embedding(self, query: str) -> list[float]:
        return self._get_query_embedding(query)

    async def _aget_query_embedding(self, query: str) -> list[float]:
        return await self._embedding_instance.get_aembedding(query, input_type="query")

    async def _aget_text_embedding(self, text: str) -> list[float]:
        return await self._embedding_instance.get_aembedding(text, input_type="passage")

    async def _aget_text_embeddings(self, texts: list[str]) -> list[list[float]]:
        return await self._embedding_instance.get_aembeddings(texts, input_type="passage")

    async def get_aquery_embedding(self, query: str) -> list[float]:
        return await self._aget_query_embedding(query)

    def test_connection(self) -> bool:
        return self._embedding_instance.test_connection()

    def flush_pending_usage(self) -> list[dict]:
        """Drain pending usage rows from registered callback handlers."""
        if not self.callback_manager:
            return []
        records: list[dict] = []
        for handler in self.callback_manager.handlers:
            if not hasattr(handler, "flush_pending_usage"):
                continue
            # Per-handler guard so one bad handler doesn't drop the rest.
            try:
                records.extend(handler.flush_pending_usage())
            except Exception:
                logger.warning(
                    "Failed to flush usage from embedding handler %s",
                    type(handler).__name__,
                    exc_info=True,
                )
        return records
