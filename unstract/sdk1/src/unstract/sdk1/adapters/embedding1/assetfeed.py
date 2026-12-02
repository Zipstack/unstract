from typing import Any

from unstract.sdk1.adapters.base1 import AssetFeedEmbeddingParameters, BaseAdapter
from unstract.sdk1.adapters.enums import AdapterTypes

DESCRIPTION = (
    "Adapter for AssetFeed embeddings (assetfeed.com/models/embeddings). "
    "Supply your AssetFeed API key; the endpoint is preconfigured."
)


class AssetFeedEmbeddingAdapter(AssetFeedEmbeddingParameters, BaseAdapter):
    @staticmethod
    def get_id() -> str:
        return "assetfeed|c4b0f1d2-6a57-4e0e-9b0a-3f1d8c7e52a9"

    @staticmethod
    def get_metadata() -> dict[str, Any]:
        return {
            "name": "AssetFeed",
            "version": "1.0.0",
            "adapter": AssetFeedEmbeddingAdapter,
            "description": DESCRIPTION,
            "is_active": True,
        }

    @staticmethod
    def get_name() -> str:
        return "AssetFeed"

    @staticmethod
    def get_description() -> str:
        return DESCRIPTION

    @staticmethod
    def get_provider() -> str:
        return "assetfeed"

    @staticmethod
    def get_icon() -> str:
        return "/icons/adapter-icons/AssetFeed.png"

    @staticmethod
    def get_adapter_type() -> AdapterTypes:
        return AdapterTypes.EMBEDDING
