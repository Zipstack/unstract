from collections.abc import Mapping
from typing import Any, ClassVar

from unstract.core.network.destination import DestinationKind

from unstract.sdk1.adapters.base1 import AzureOpenAIEmbeddingParameters, BaseAdapter
from unstract.sdk1.adapters.enums import AdapterTypes


class AzureOpenAIEmbeddingAdapter(AzureOpenAIEmbeddingParameters, BaseAdapter):
    DESTINATIONS: ClassVar[Mapping[str, DestinationKind]] = {
        "azure_endpoint": DestinationKind.URL,
    }

    @staticmethod
    def get_id() -> str:
        return "azureopenai|9770f3f6-f8ba-4fa0-bb3a-bef48a00e66f"

    @staticmethod
    def get_metadata() -> dict[str, Any]:
        return {
            "name": "AzureOpenAI",
            "version": "1.0.0",
            "adapter": AzureOpenAIEmbeddingAdapter,
            "description": "AzureOpenAI embedding adapter",
            "is_active": True,
        }

    @staticmethod
    def get_name() -> str:
        return "AzureOpenAIEmbedding"

    @staticmethod
    def get_description() -> str:
        return "AzureOpenAI LLM adapter"

    @staticmethod
    def get_provider() -> str:
        return "azure"

    @staticmethod
    def get_icon() -> str:
        return "/icons/adapter-icons/AzureopenAI.png"

    @staticmethod
    def get_doc_url() -> str:
        return "https://docs.unstract.com/unstract/unstract_platform/adapters/embedding/azure_openai_embedding/"

    @staticmethod
    def get_adapter_type() -> AdapterTypes:
        return AdapterTypes.EMBEDDING
