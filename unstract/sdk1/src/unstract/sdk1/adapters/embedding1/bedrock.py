from collections.abc import Mapping
from typing import Any, ClassVar

from unstract.core.network.destination import DestinationKind

from unstract.sdk1.adapters.base1 import AWSBedrockEmbeddingParameters, BaseAdapter
from unstract.sdk1.adapters.enums import AdapterTypes


class AWSBedrockEmbeddingAdapter(AWSBedrockEmbeddingParameters, BaseAdapter):
    DESTINATIONS: ClassVar[Mapping[str, DestinationKind]] = {
        "region_name": DestinationKind.HOST_FRAGMENT,
    }

    @staticmethod
    def get_id() -> str:
        return "bedrock|88199741-8d7e-4e8c-9d92-d76b0dc20c91"

    @staticmethod
    def get_metadata() -> dict[str, Any]:
        return {
            "name": "AWSBedrock",
            "version": "1.0.0",
            "adapter": AWSBedrockEmbeddingAdapter,
            "description": "AWSBedrock embedding adapter",
            "is_active": True,
        }

    @staticmethod
    def get_name() -> str:
        return "Bedrock"

    @staticmethod
    def get_description() -> str:
        return "AWS Bedrock embedding adapter"

    @staticmethod
    def get_provider() -> str:
        return "bedrock"

    @staticmethod
    def get_icon() -> str:
        return "/icons/adapter-icons/Bedrock.png"

    @staticmethod
    def get_doc_url() -> str:
        return "https://docs.unstract.com/unstract/unstract_platform/adapters/embedding/amazon_bedrock_embedding/"

    @staticmethod
    def get_adapter_type() -> AdapterTypes:
        return AdapterTypes.EMBEDDING
