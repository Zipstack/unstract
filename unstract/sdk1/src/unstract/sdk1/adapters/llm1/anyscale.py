from collections.abc import Mapping
from typing import Any, ClassVar

from unstract.sdk1.adapters.base1 import AnyscaleLLMParameters, BaseAdapter
from unstract.sdk1.adapters.enums import AdapterTypes


class AnyscaleLLMAdapter(AnyscaleLLMParameters, BaseAdapter):
    NON_DESTINATION_FIELDS: ClassVar[Mapping[str, str]] = {
        "api_base": (
            "Not forwarded: AnyscaleLLMParameters keeps only api_key, so "
            "LiteLLM always uses its own Anyscale endpoint."
        ),
    }

    @staticmethod
    def get_id() -> str:
        return "anyscale|adec9815-eabc-4207-9389-79cb89952639"

    @staticmethod
    def get_metadata() -> dict[str, Any]:
        return {
            "name": "Anyscale",
            "version": "1.0.0",
            "adapter": AnyscaleLLMAdapter,
            "description": "Anyscale LLM adapter",
            "is_active": True,
        }

    @staticmethod
    def get_name() -> str:
        return "Anyscale"

    @staticmethod
    def get_description() -> str:
        return "Anyscale LLM adapter"

    @staticmethod
    def get_provider() -> str:
        return "anyscale"

    @staticmethod
    def get_icon() -> str:
        return "/icons/adapter-icons/anyscale.png"

    @staticmethod
    def get_doc_url() -> str:
        return "https://docs.unstract.com/unstract/unstract_platform/adapters/llms/anyscale_llm/"

    @staticmethod
    def get_adapter_type() -> AdapterTypes:
        return AdapterTypes.LLM
