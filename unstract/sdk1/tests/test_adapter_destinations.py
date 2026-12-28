"""Destination guard wiring for adapters.

- Coverage: every registered adapter's JSON schema field that looks like a
  destination is declared in ``DESTINATIONS`` or exempted, with a reason, in
  ``NON_DESTINATION_FIELDS``. A new destination field fails CI until someone
  decides how it is checked.
- Check points: adapter objects (vector DB, text extraction, OCR) are checked
  before their constructor runs; ``LLM`` and ``Embedding`` before anything is
  sent; the save path through ``check_adapter_destinations_by_id``.
- Embedding adapters force their LiteLLM provider in enforce mode, so
  ``model`` cannot route the call to another provider and its endpoint.
"""

import json
import logging
import re
from unittest.mock import MagicMock

import pytest
from unstract.core.network import destination
from unstract.core.network.destination import MODE_ENV, DestinationKind, EmptyMeans

from unstract.sdk1.adapters.adapterkit import Adapterkit
from unstract.sdk1.adapters.base1 import (
    AWSBedrockEmbeddingParameters,
    OpenAIEmbeddingParameters,
    VertexAIEmbeddingParameters,
)
from unstract.sdk1.adapters.constants import Common
from unstract.sdk1.adapters.destinations import (
    check_adapter_destinations,
    check_adapter_destinations_by_id,
)
from unstract.sdk1.adapters.vectordb.qdrant.src import qdrant
from unstract.sdk1.exceptions import AdapterDestinationError, SdkError

# Field names that suggest a host, a URL, or something spliced into one. Broad
# on purpose: a false match costs one NON_DESTINATION_FIELDS line with a
# reason; a miss is an unchecked destination.
_DESTINATION_LIKE = re.compile(
    r"url|uri|host|server|endpoint|dsn|api_base|account|region|location|"
    r"credential|proxy|site|address|domain",
    re.IGNORECASE,
)

# Registered adapters that take a tenant-chosen destination; each must declare
# it. (Supabase declares one too but is not registered.)
_TAKES_A_DESTINATION = {
    "azure_ai_foundry", "azureopenai", "bedrock", "minimax", "nvidiabuild",
    "ollama", "openai", "openaicompatible", "openrouter", "vertexai", "milvus",
    "postgres", "qdrant", "weaviate", "llamaparse", "llmwhisperer",
    "unstructuredcommunity", "unstructuredenterprise", "googledocumentai",
}  # fmt: skip

ADAPTERS: list[type] = sorted(
    (entry[Common.METADATA][Common.ADAPTER] for entry in Adapterkit().adapters.values()),
    key=lambda a: a.get_id(),
)


def _adapter_id(adapter: type) -> str:
    return f"{adapter.get_id().split('|')[0]}-{adapter.__name__}"


def _schema_fields(node: object, out: set[str]) -> set[str]:
    if isinstance(node, dict):
        for name, sub in (node.get("properties") or {}).items():
            out.add(name)
            _schema_fields(sub, out)
        for key in ("oneOf", "anyOf", "allOf"):
            for sub in node.get(key) or []:
                _schema_fields(sub, out)
        for sub in (node.get("dependencies") or {}).values():
            _schema_fields(sub, out)
        for key in ("if", "then", "else", "items"):
            if key in node:
                _schema_fields(node[key], out)
    return out


def _fields(adapter: type) -> set[str]:
    return _schema_fields(json.loads(adapter.get_json_schema()), set())


@pytest.mark.parametrize("adapter", ADAPTERS, ids=_adapter_id)
def test_every_destination_like_field_is_declared_or_exempted(adapter: type) -> None:
    undecided = sorted(
        f
        for f in _fields(adapter)
        if _DESTINATION_LIKE.search(f)
        and f not in adapter.DESTINATIONS
        and f not in adapter.NON_DESTINATION_FIELDS
    )
    assert not undecided, (
        f"{adapter.__name__}: declare {undecided} in DESTINATIONS, or list them "
        "in NON_DESTINATION_FIELDS with the reason they are not dialled."
    )


# Settings an adapter still reads that its form no longer shows. Declaring
# them is how the guard covers saved adapters that carry them.
_LEGACY_SETTINGS = {"LlamaParseAdapter": {"url"}}


@pytest.mark.parametrize("adapter", ADAPTERS, ids=_adapter_id)
def test_declarations_name_real_fields_and_kinds(adapter: type) -> None:
    fields = _fields(adapter) | _LEGACY_SETTINGS.get(adapter.__name__, set())
    for field, kind in adapter.DESTINATIONS.items():
        assert isinstance(kind, DestinationKind | EmptyMeans), (adapter.__name__, field)
        assert field in fields, f"{adapter.__name__}.DESTINATIONS names '{field}'"
    for field, reason in adapter.NON_DESTINATION_FIELDS.items():
        assert field in fields and reason.strip(), (adapter.__name__, field)


def test_the_adapters_that_take_a_destination_declare_one() -> None:
    by_provider: dict[str, list[type]] = {}
    for adapter in ADAPTERS:
        by_provider.setdefault(adapter.get_id().split("|")[0], []).append(adapter)
    assert _TAKES_A_DESTINATION <= set(by_provider)
    for provider in _TAKES_A_DESTINATION:
        assert all(a.DESTINATIONS for a in by_provider[provider]), provider


def test_declarations_are_class_vars_not_pydantic_fields() -> None:
    openai_llm = next(a for a in ADAPTERS if a.get_id().startswith("openai|"))
    assert "DESTINATIONS" not in getattr(openai_llm, "model_fields", {})


# --------------------------------------------------------------------------- #
# Check points
# --------------------------------------------------------------------------- #


@pytest.fixture
def enforce(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(MODE_ENV, "enforce")
    destination._dns_cache.clear()


@pytest.fixture
def qdrant_clients(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the URLs Qdrant would connect to; it connects in ``__init__``."""
    opened: list[str] = []

    def fake_client(*_args: object, url: str = "", **_kwargs: object) -> None:
        opened.append(url)
        raise RuntimeError("stop after recording")

    monkeypatch.setattr(qdrant, "QdrantClient", fake_client)
    return opened


def test_an_adapter_object_is_refused_before_its_constructor_runs(
    enforce: None, qdrant_clients: list[str]
) -> None:
    with pytest.raises(AdapterDestinationError) as exc:
        qdrant.Qdrant({"url": "http://10.0.0.5:6333", "collection_name": "c"})
    assert qdrant_clients == []
    assert isinstance(exc.value, SdkError) and exc.value.status_code == 400


def test_off_mode_changes_nothing(
    monkeypatch: pytest.MonkeyPatch, qdrant_clients: list[str]
) -> None:
    monkeypatch.delenv(MODE_ENV, raising=False)
    with pytest.raises(Exception):  # noqa: B017 - the fake client stops it
        qdrant.Qdrant({"url": "http://10.0.0.5:6333", "collection_name": "c"})
    assert qdrant_clients == ["http://10.0.0.5:6333"]


def test_a_link_local_adapter_url_is_refused_while_the_guard_is_off(
    monkeypatch: pytest.MonkeyPatch, qdrant_clients: list[str]
) -> None:
    monkeypatch.delenv(MODE_ENV, raising=False)
    with pytest.raises(AdapterDestinationError) as exc:
        qdrant.Qdrant({"url": "http://169.254.169.254:6333", "collection_name": "c"})
    assert qdrant_clients == []
    assert exc.value.status_code == 400


def _registered_id(provider: str, adapter_type: str) -> str:
    return next(
        a.get_id()
        for a in ADAPTERS
        if a.get_id().startswith(f"{provider}|")
        and a.get_adapter_type().name == adapter_type
    )


def test_a_metadata_llm_or_embedding_url_is_refused_while_the_guard_is_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unstract.sdk1.embedding import Embedding
    from unstract.sdk1.llm import LLM

    monkeypatch.delenv(MODE_ENV, raising=False)
    url = "http://metadata.google.internal/v1"
    metadata = {"api_key": "k", "model": "gpt-4o", "api_base": url}
    with pytest.raises(AdapterDestinationError):
        LLM(adapter_id=_registered_id("openai", "LLM"), adapter_metadata=metadata)
    with pytest.raises(AdapterDestinationError):
        Embedding(
            adapter_id=_registered_id("openai", "EMBEDDING"), adapter_metadata=metadata
        )


def test_llm_is_refused_before_anything_is_sent(enforce: None) -> None:
    from unstract.sdk1.llm import LLM

    metadata = {"api_key": "k", "model": "gpt-4o", "api_base": "http://10.0.0.5/v1"}
    with pytest.raises(AdapterDestinationError):
        LLM(adapter_id=_registered_id("openai", "LLM"), adapter_metadata=metadata)


def test_embedding_is_refused_before_its_test_call(
    enforce: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    import litellm

    from unstract.sdk1.embedding import Embedding

    def must_not_send(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("an embedding was requested before the check")

    monkeypatch.setattr(litellm, "embedding", must_not_send)
    with pytest.raises(AdapterDestinationError):
        Embedding(
            adapter_id=_registered_id("ollama", "EMBEDDING"),
            adapter_metadata={"model": "nomic", "base_url": "http://127.0.0.1:11434"},
        )


def test_platform_provided_adapters_are_not_checked(enforce: None) -> None:
    adapter = next(a for a in ADAPTERS if a.get_id().startswith("openai|"))
    check_adapter_destinations(
        adapter,
        {"api_base": "http://10.0.0.5"},
        adapter_instance_id="PUBLIC_LLM_CONFIG",
    )


def test_the_save_path_checks_by_adapter_id(enforce: None) -> None:
    with pytest.raises(AdapterDestinationError):
        check_adapter_destinations_by_id(
            _registered_id("ollama", "LLM"), {"base_url": "http://localhost:11434"}
        )


def test_an_unknown_adapter_id_is_left_to_the_paths_that_use_it(enforce: None) -> None:
    check_adapter_destinations_by_id("nope|0", {"base_url": "http://10.0.0.5"})


# --------------------------------------------------------------------------- #
# Embedding provider prefix
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("params", "model", "expected"),
    [
        (OpenAIEmbeddingParameters, "text-embedding-3-small",
         "openai/text-embedding-3-small"),
        # Another provider's prefix stays inside the OpenAI route.
        (OpenAIEmbeddingParameters, "ollama/nomic", "openai/ollama/nomic"),
        (OpenAIEmbeddingParameters, "openai/text-embedding-3-small",
         "openai/text-embedding-3-small"),
        (VertexAIEmbeddingParameters, "text-embedding-005",
         "vertex_ai/text-embedding-005"),
        (VertexAIEmbeddingParameters, "ollama/x", "vertex_ai/ollama/x"),
        (AWSBedrockEmbeddingParameters, "amazon.titan-embed-text-v2:0",
         "bedrock/amazon.titan-embed-text-v2:0"),
        (AWSBedrockEmbeddingParameters, "bedrock/cohere.embed-english-v3",
         "bedrock/cohere.embed-english-v3"),
    ],
)  # fmt: skip
def test_embedding_adapters_force_their_provider(
    enforce: None, params: type, model: str, expected: str
) -> None:
    assert params.validate_model({"model": model}) == expected
    # Idempotent: validating the result again does not stack prefixes.
    assert params.validate_model({"model": expected}) == expected


# --------------------------------------------------------------------------- #
# LiteLLM's own names for a destination
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("provider", "metadata"),
    [
        # validate() falls back to api_base when Ollama's base_url is absent.
        ("ollama", {"model": "x", "api_base": "http://169.254.169.254"}),
        # ...and keeps api_base when azure_endpoint is empty.
        ("azureopenai", {"api_key": "k", "model": "gpt-4o", "deployment_name": "d",
                         "api_version": "2024-02-01", "azure_endpoint": "",
                         "api_base": "http://10.0.0.5"}),
        # vertex_location wins over location.
        ("vertexai", {"model": "gemini-1.5-pro", "project": "p",
                      "json_credentials": "{}", "location": "us-central1",
                      "vertex_location": "x@10.0.0.5/"}),
        # vertex_credentials wins over json_credentials.
        ("vertexai", {"model": "gemini-1.5-pro", "project": "p",
                      "location": "us-central1",
                      "vertex_credentials": json.dumps({"type": "external_account"})}),
        # aws_region_name wins over region_name.
        ("bedrock", {"model": "m", "region_name": "", "aws_region_name": "x@10.0.0.5/",
                     "aws_access_key_id": "a", "aws_secret_access_key": "s"}),
    ],
)  # fmt: skip
def test_litellm_names_for_a_destination_are_checked(
    enforce: None, provider: str, metadata: dict[str, object]
) -> None:
    from unstract.sdk1.llm import LLM

    adapter_id = _registered_id(provider, "LLM")
    with pytest.raises(AdapterDestinationError):
        check_adapter_destinations_by_id(adapter_id, dict(metadata))
    with pytest.raises(AdapterDestinationError):
        LLM(adapter_id=adapter_id, adapter_metadata=dict(metadata))


def test_the_save_path_lookup_only_tolerates_an_unknown_id(
    enforce: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_args: object) -> None:
        raise ImportError("an adapter module failed to import")

    # Adapterkit is a singleton; patch the one instance.
    monkeypatch.setattr(Adapterkit(), "get_adapter_class_by_adapter_id", broken)
    with pytest.raises(ImportError):
        check_adapter_destinations_by_id("ollama|x", {"base_url": "http://10.0.0.5"})


@pytest.mark.parametrize(
    "params",
    [
        OpenAIEmbeddingParameters,
        VertexAIEmbeddingParameters,
        AWSBedrockEmbeddingParameters,
    ],
)
def test_a_missing_embedding_model_is_left_for_validation(params: type) -> None:
    assert params.validate_model({"model": None}) is None
    assert params.validate_model({}) is None


# --------------------------------------------------------------------------- #
# DNS failures and usage names
# --------------------------------------------------------------------------- #


def test_a_dns_failure_is_a_retryable_503_not_a_400(
    enforce: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        destination, "_resolve_name", lambda _host: destination.REFUSED_DNS_FAILURE
    )
    adapter = next(a for a in ADAPTERS if a.get_id().startswith("openai|"))
    with pytest.raises(AdapterDestinationError) as exc:
        check_adapter_destinations(adapter, {"api_base": "https://flaky.example"})
    assert exc.value.retryable and exc.value.status_code == 503


@pytest.mark.parametrize(
    ("params", "metadata"),
    [
        (OpenAIEmbeddingParameters, {"api_key": "k", "model": "text-embedding-3-small"}),
        (AWSBedrockEmbeddingParameters, {"model": "amazon.titan-embed-text-v2:0",
                                         "region_name": "us-east-1"}),
        (VertexAIEmbeddingParameters, {"model": "text-embedding-005", "project": "p",
                                       "json_credentials": "{}"}),
    ],
)  # fmt: skip
def test_usage_keeps_the_configured_embedding_model_name(
    enforce: None, params: type, metadata: dict[str, object]
) -> None:
    # The provider prefix is for routing; usage and pricing keep the name the
    # user configured, so reports do not split one model across two keys.
    validated = params.validate(dict(metadata))
    assert validated["cost_model"] == metadata["model"]
    assert validated["model"] != metadata["model"]


def test_only_destination_fields_decide_whether_an_edit_changed_them() -> None:
    from unstract.sdk1.adapters.destinations import destinations_unchanged

    ollama = _registered_id("ollama", "LLM")
    stored = {"model": "m", "base_url": "http://10.0.0.5:11434"}
    assert destinations_unchanged(ollama, {**stored, "context_window_size": 1}, stored)
    assert not destinations_unchanged(
        ollama, {**stored, "base_url": "http://10.0.0.6:11434"}, stored
    )
    assert not destinations_unchanged(ollama, {**stored, "api_base": "http://x"}, stored)
    assert not destinations_unchanged("nope|0", stored, stored)


def test_llamaparse_legacy_url_is_checked(enforce: None) -> None:
    # _call_parser() falls back to the legacy "url" when base_url is empty.
    from unstract.sdk1.adapters.x2text.llama_parse.src.llama_parse import (
        LlamaParseAdapter,
    )

    legacy = {"api_key": "k", "url": "http://127.0.0.1:8000"}
    with pytest.raises(AdapterDestinationError):
        LlamaParseAdapter(dict(legacy))
    with pytest.raises(AdapterDestinationError):
        check_adapter_destinations_by_id(LlamaParseAdapter.get_id(), dict(legacy))


# --------------------------------------------------------------------------- #
# The embedding prefix outside enforce mode
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("model", ["cohere/embed-english-v3.0", "text-embedding-3-small"])
def test_off_mode_leaves_the_embedding_model_as_configured(
    monkeypatch: pytest.MonkeyPatch, model: str
) -> None:
    monkeypatch.delenv(MODE_ENV, raising=False)
    assert OpenAIEmbeddingParameters.validate_model({"model": model}) == model


def test_report_mode_logs_a_model_it_would_reroute_and_leaves_it(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv(MODE_ENV, "report")
    with caplog.at_level(logging.WARNING):
        assert (
            OpenAIEmbeddingParameters.validate_model({"model": "cohere/embed-v3"})
            == "cohere/embed-v3"
        )
        OpenAIEmbeddingParameters.validate_model({"model": "text-embedding-3-small"})
    assert caplog.text.count("would route embedding model") == 1
    assert "cohere/embed-v3" in caplog.text


# --------------------------------------------------------------------------- #
# Empty settings and LiteLLM defaults
# --------------------------------------------------------------------------- #


def test_embedding_checks_an_api_base_given_only_under_litellm_name(
    enforce: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Only the second check sees it: Ollama declares base_url, not api_base.
    import litellm

    from unstract.sdk1.embedding import Embedding

    def must_not_send(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("an embedding was requested before the check")

    monkeypatch.setattr(litellm, "embedding", must_not_send)
    with pytest.raises(AdapterDestinationError):
        Embedding(
            adapter_id=_registered_id("ollama", "EMBEDDING"),
            adapter_metadata={"model": "nomic", "api_base": "http://169.254.169.254"},
        )


@pytest.mark.parametrize("adapter_type", ["LLM", "EMBEDDING"])
def test_an_empty_ollama_endpoint_is_judged_as_localhost(
    enforce: None, adapter_type: str
) -> None:
    adapter_id = _registered_id("ollama", adapter_type)
    for metadata in ({"model": "x", "base_url": ""}, {"model": "x"}):
        with pytest.raises(AdapterDestinationError):
            check_adapter_destinations_by_id(adapter_id, dict(metadata))


def test_an_empty_qdrant_url_is_judged_as_localhost(
    enforce: None, qdrant_clients: list[str]
) -> None:
    for settings in ({"url": ""}, {}):
        with pytest.raises(AdapterDestinationError):
            qdrant.Qdrant({**settings, "collection_name": "c"})
    assert qdrant_clients == []


def test_an_ollama_api_base_without_base_url_is_judged_as_itself(enforce: None) -> None:
    adapter_id = _registered_id("ollama", "LLM")
    check_adapter_destinations_by_id(
        adapter_id, {"model": "x", "api_base": "http://93.184.216.34:11434"}
    )


def test_report_mode_logs_one_refusal_per_destination(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # base_url comes back from validate() as api_base; it is logged once.
    monkeypatch.setenv(MODE_ENV, "report")
    with caplog.at_level(logging.WARNING):
        check_adapter_destinations_by_id(
            _registered_id("ollama", "LLM"),
            {"model": "x", "base_url": "http://10.0.0.5:11434"},
        )
    assert caplog.text.count("would refuse") == 1


# --------------------------------------------------------------------------- #
# Connection strings built from parts
# --------------------------------------------------------------------------- #


def _postgres_settings(**overrides: object) -> dict[str, object]:
    return {
        "host": "93.184.216.34",
        "port": "5432",
        "database": "postgres",
        "user": "u",
        "password": "p@ss/word",
        "embedding_dimension": 8,
        **overrides,
    }


def test_pgvector_store_gets_the_real_password_and_literal_parts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The real from_params: it turns the URLs into strings, which once masked
    # the password as "***".
    from sqlalchemy.engine import make_url

    from unstract.sdk1.adapters.vectordb.postgres.src import postgres

    monkeypatch.delenv(MODE_ENV, raising=False)
    monkeypatch.setattr(postgres.psycopg2, "connect", MagicMock())
    adapter = postgres.Postgres(_postgres_settings(user="a@b/c", database="db#1"))
    store = adapter.get_vector_db_instance()
    for conn in (store.connection_string, store.async_connection_string):
        url = make_url(conn)
        assert url.password == "p@ss/word"
        assert url.username == "a@b/c"
        assert url.host == "93.184.216.34" and url.port == 5432
        assert url.database == "db#1" and not url.query


def test_pgvector_refuses_a_database_that_would_add_a_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unstract.sdk1.adapters.exceptions import AdapterError
    from unstract.sdk1.adapters.vectordb.postgres.src import postgres

    monkeypatch.delenv(MODE_ENV, raising=False)
    from_params = MagicMock()
    monkeypatch.setattr(postgres.PGVectorStore, "from_params", from_params)
    monkeypatch.setattr(postgres.psycopg2, "connect", MagicMock())
    with pytest.raises(AdapterError):
        postgres.Postgres(_postgres_settings(database="postgres?host=10.0.0.5"))
    from_params.assert_not_called()


def test_pgvector_refuses_a_port_that_is_not_a_number(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unstract.sdk1.adapters.exceptions import AdapterError
    from unstract.sdk1.adapters.vectordb.postgres.src import postgres

    monkeypatch.delenv(MODE_ENV, raising=False)
    monkeypatch.setattr(postgres.PGVectorStore, "from_params", MagicMock())
    monkeypatch.setattr(postgres.psycopg2, "connect", MagicMock())
    with pytest.raises(AdapterError):
        postgres.Postgres(_postgres_settings(port="5432?hostaddr=10.0.0.5"))


def test_supabase_encodes_each_part(monkeypatch: pytest.MonkeyPatch) -> None:
    # Supabase is not registered, so its client library may not be installed.
    pytest.importorskip("llama_index.vector_stores.supabase")
    from unstract.sdk1.adapters.vectordb.supabase.src import supabase

    monkeypatch.delenv(MODE_ENV, raising=False)
    store = MagicMock()
    monkeypatch.setattr(supabase, "SupabaseVectorStore", store)
    supabase.Supabase(_postgres_settings(database="db?host=10.0.0.5", user="a@b"))
    conn = store.call_args.kwargs["postgres_connection_string"]
    assert conn.endswith("@93.184.216.34:5432/db%3Fhost%3D10.0.0.5")
    assert conn.startswith("postgresql://a%40b:")


# --------------------------------------------------------------------------- #
# Weaviate's derived gRPC host
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://abc.example.com", "grpc-abc.example.com"),
        ("abc.example.com", "grpc-abc.example.com"),
        ("https://abc.weaviate.network", "abc.grpc.weaviate.network"),
    ],
)
def test_weaviate_grpc_host_is_derived_like_the_client(url: str, expected: str) -> None:
    from unstract.sdk1.adapters.vectordb.weaviate.src.weaviate import grpc_host

    assert grpc_host(url) == expected


def test_weaviate_refuses_a_grpc_host_that_resolves_inward(
    enforce: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unstract.sdk1.adapters.vectordb.weaviate.src import weaviate as weaviate_mod

    def fake_dns(host: str) -> frozenset[str]:
        inward = host.startswith("grpc-")
        return frozenset({"10.0.0.5" if inward else "93.184.216.34"})

    monkeypatch.setattr(destination, "_resolve_name", fake_dns)

    def must_not_connect(**_kwargs: object) -> None:
        raise AssertionError("connected before the gRPC host was checked")

    monkeypatch.setattr(
        weaviate_mod.weaviate, "connect_to_weaviate_cloud", must_not_connect
    )
    with pytest.raises(AdapterDestinationError):
        weaviate_mod.Weaviate({"url": "https://abc.example.com", "api_key": "k"})
