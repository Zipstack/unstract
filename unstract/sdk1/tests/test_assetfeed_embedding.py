import json

import pytest
from pydantic import ValidationError

from unstract.sdk1.adapters.embedding1.assetfeed import AssetFeedEmbeddingAdapter
from unstract.sdk1.adapters.enums import AdapterTypes

API_BASE = "https://api.assetfeed.com/api/v1/models"


class TestAssetFeedEmbeddingAdapter:
    def test_adapter_registration(self) -> None:
        from unstract.sdk1.adapters.embedding1 import adapters

        ids = [k for k in adapters if "assetfeed" in k.lower()]
        assert len(ids) == 1

    def test_get_id_format(self) -> None:
        adapter_id = AssetFeedEmbeddingAdapter.get_id()
        assert adapter_id.startswith("assetfeed|")
        assert len(adapter_id.split("|")[1]) == 36

    def test_adapter_info(self) -> None:
        assert AssetFeedEmbeddingAdapter.get_adapter_type() == AdapterTypes.EMBEDDING
        assert AssetFeedEmbeddingAdapter.get_name() == "AssetFeed"
        assert AssetFeedEmbeddingAdapter.get_provider() == "assetfeed"

    def test_json_schema(self) -> None:
        schema = json.loads(AssetFeedEmbeddingAdapter.get_json_schema())
        assert schema["title"] == "AssetFeed Embedding"
        assert set(schema["required"]) == {"adapter_name", "api_key", "model"}
        props = schema["properties"]
        assert props["api_key"]["format"] == "password"
        assert props["model"]["default"] == "assetfeed/assetfeed-embed-v1"
        assert props["api_base"]["default"] == API_BASE
        assert props["dimensions"]["enum"] == [1024, 512, 256]

    def test_validate_model_adds_prefix(self) -> None:
        meta = {"model": "assetfeed/assetfeed-embed-v1"}
        assert (
            AssetFeedEmbeddingAdapter.validate_model(meta)
            == "openai/assetfeed/assetfeed-embed-v1"
        )

    def test_validate_model_idempotent(self) -> None:
        meta = {"model": "openai/assetfeed/assetfeed-embed-v1"}
        assert (
            AssetFeedEmbeddingAdapter.validate_model(meta)
            == "openai/assetfeed/assetfeed-embed-v1"
        )

    def test_validate_model_required(self) -> None:
        with pytest.raises(ValueError, match="model is required"):
            AssetFeedEmbeddingAdapter.validate_model({"model": "  "})

    def test_validate_defaults(self) -> None:
        result = AssetFeedEmbeddingAdapter.validate(
            {"model": "assetfeed/assetfeed-embed-v1", "api_key": "k"}
        )
        assert result["model"] == "openai/assetfeed/assetfeed-embed-v1"
        assert result["api_base"] == API_BASE
        assert result["encoding_format"] == "float"
        assert result["api_key"] == "k"

    def test_validate_blank_api_base_falls_back(self) -> None:
        result = AssetFeedEmbeddingAdapter.validate(
            {"model": "m", "api_key": "k", "api_base": "  "}
        )
        assert result["api_base"] == API_BASE

    def test_validate_keeps_custom_api_base_and_dimensions(self) -> None:
        result = AssetFeedEmbeddingAdapter.validate(
            {
                "model": "m",
                "api_key": "k",
                "api_base": "https://example.test/v1",
                "dimensions": 512,
            }
        )
        assert result["api_base"] == "https://example.test/v1"
        assert result["extra_body"] == {"dimensions": 512}
        assert "dimensions" not in result

    def test_validate_without_dimensions_has_no_extra_body(self) -> None:
        result = AssetFeedEmbeddingAdapter.validate({"model": "m", "api_key": "k"})
        assert "extra_body" not in result
        assert "dimensions" not in result

    def test_validated_kwargs_accepted_by_litellm(self) -> None:
        # Regression: a top-level `dimensions` raised UnsupportedParamsError.
        from litellm.utils import get_optional_params_embeddings

        result = AssetFeedEmbeddingAdapter.validate(
            {"model": "assetfeed/assetfeed-embed-v1", "api_key": "k", "dimensions": 256}
        )
        get_optional_params_embeddings(
            model="assetfeed/assetfeed-embed-v1",
            custom_llm_provider="openai",
            encoding_format=result["encoding_format"],
            extra_body=result["extra_body"],
        )

    def test_validate_requires_api_key(self) -> None:
        with pytest.raises(ValidationError):
            AssetFeedEmbeddingAdapter.validate({"model": "m"})

    def test_validate_does_not_mutate_input(self) -> None:
        meta = {"model": "m", "api_key": "k"}
        AssetFeedEmbeddingAdapter.validate(meta)
        assert meta == {"model": "m", "api_key": "k"}
