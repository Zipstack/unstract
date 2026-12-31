import glob
import inspect
import logging
import os
import re
from abc import ABC, abstractmethod
from collections.abc import Mapping
from importlib import import_module
from typing import TYPE_CHECKING, ClassVar
from urllib.parse import urlparse

if TYPE_CHECKING:
    from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator
from unstract.core.network.destination import Declaration, Mode, current_mode
from unstract.sdk1.adapters.constants import AdapterDocs, Common
from unstract.sdk1.adapters.enums import AdapterTypes

logger = logging.getLogger(__name__)

# Models that reject sampling parameters (`temperature`, `top_p`, `top_k`).
# Anthropic removed the sampling params starting with Claude Opus 4.7, and every
# model released since — Opus 4.8, Sonnet 5, Fable 5, Mythos 5 — rejects them
# with a 400 (directly, and through the Bedrock / Azure AI Foundry / Vertex
# proxies). Opus 4.6 / Sonnet 4.6 and older still accept them, so detection is
# a narrow allowlist rather than a broad `claude-*` match.
#
# OpenAI's GPT-6 family (`gpt-6-luna`, `gpt-6-sol`, `gpt-6-astra`, and the
# `gpt-6.1-*` point releases) rejects `temperature` too (observed on AWS
# Bedrock as `temperature not permitted`). GPT-5.x still accepts it —
# `gpt-5.6-terra` normalizes to `gpt-5-6-terra`, which the `gpt-6` stem does
# not match.
#
# Each stem is compiled into a pattern that is regex-searched against the model
# id after lowercasing and normalizing `.` / `_` to `-`. The match is anchored
# at the trailing edge so unrelated future ids (`claude-sonnet-50`,
# `claude-opus-4-70`, `claude-sonnet-5verbose`) do not match. One stem covers
# every encoding of the id we have observed, e.g. for `claude-sonnet-5`:
#   - Native Anthropic              `claude-sonnet-5`, `anthropic/claude-sonnet-5`
#   - Bedrock foundation model      `anthropic.claude-sonnet-5-<date>-v1:0`
#   - Bedrock cross-region profile  `us.anthropic.claude-sonnet-5-...`,
#                                   `eu.`, `apac.`, `global.` variants
#   - Bedrock foundation-model ARN  `arn:aws:bedrock:<region>::foundation-model/
#                                    anthropic.claude-sonnet-5-...`
#   - Bedrock inference-profile ARN `arn:aws:bedrock:<region>:<account>:
#                                    inference-profile/us.anthropic.claude-sonnet-5-...`
#   - Vertex AI                     `vertex_ai/claude-sonnet-5@<date>`
#   - Azure AI Foundry              deployments whose name embeds `claude-sonnet-5`
# Leading text (route prefixes like `converse/`, `invoke/`, `bedrock/`) passes
# through because the regex is anchored only at the trailing edge.
# Keep this list current — add a stem here when Anthropic deprecates sampling on
# a new model, or when another vendor ships a model that rejects them.
# Trailing anchor allows: end-of-string, or one of `-`/`:`/`@`/`/` (the
# delimiters used in date suffixes, ARN paths, Vertex `@<date>`, and the
# `v1:0` tag), or `v` followed by a digit (the version-tag start). A bare
# `v` is intentionally rejected so alpha continuations like `sonnet-5verbose`
# do not silently match.
# See https://docs.claude.com/en/about-claude/models/overview
_SAMPLING_DEPRECATED_MODEL_STEMS: tuple[str, ...] = (
    "claude-opus-4-7",
    "claude-opus-4-8",
    "claude-sonnet-5",
    "claude-fable-5",
    "claude-mythos-5",
    "gpt-6",
)
_SAMPLING_DEPRECATED_MODEL_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(rf"{re.escape(stem)}(?=$|[-:@/]|v\d)")
    for stem in _SAMPLING_DEPRECATED_MODEL_STEMS
)
_DEPRECATED_SAMPLING_PARAMS: tuple[str, ...] = ("temperature", "top_p", "top_k")
# Fields whose value can carry a model id. `model` is universal; `model_id` is
# Bedrock's separate ARN field used for Application Inference Profile cost
# tracking — when callers route through an AIP, the standard model id often
# only appears here, not in `model`.
_MODEL_ID_FIELDS: tuple[str, ...] = ("model", "model_id")
# LiteLLM provider prefixes for the two distinct AWS Bedrock endpoints:
# `bedrock/` is the classic bedrock-runtime Converse/Invoke surface, while
# `bedrock_mantle/` is the OpenAI-compatible bedrock-mantle endpoint that
# serves the OpenAI GPT-5.x and GPT-OSS, Google Gemma 4 and xAI Grok families.
# The membership list is not hardcoded — see `_is_bedrock_mantle_model`.
_BEDROCK_PREFIX = "bedrock/"
_BEDROCK_MANTLE_PREFIX = "bedrock_mantle/"
# Vendorless Claude aliases (`claude-opus-latest`). LiteLLM lists them for
# Mantle only; see `_reject_unroutable_bedrock_claude`.
_BEDROCK_CLAUDE_ALIAS = re.compile(r"claude-[a-z0-9-]+-latest")
# Claude 4 and later name the family before the version
# (`anthropic.claude-opus-5`, `anthropic.claude-haiku-4-5-20251001-v1:0`); the
# older ids put the version first (`anthropic.claude-3-haiku-...`) or have
# none (`anthropic.claude-v2:1`). See `_reject_bare_profile_only_bedrock_claude`.
_BEDROCK_FAMILY_FIRST_CLAUDE = re.compile(r"anthropic\.claude-[a-z]+-\d")
# Default effort used when reasoning is switched on for a model that takes
# `reasoning_effort` rather than Anthropic's `thinking` block.
_DEFAULT_REASONING_EFFORT = "medium"
# Substring of a Bedrock Application Inference Profile ARN; the rest of the
# ARN is an opaque profile id so the underlying foundation model id is not
# recoverable from the string. Used only to narrow the debug-breadcrumb path
# on the strip's no-match branch.
_OPAQUE_AIP_ARN_MARKER: str = "application-inference-profile"


def _looks_like_opaque_aip_arn(value: str | None) -> bool:
    """Return True when the value looks like a Bedrock AIP ARN.

    Bedrock AIP ARNs do not carry the underlying foundation-model id in the
    string, so the sampling-strip detector cannot decide whether the call is
    bound for a sampling-deprecated model (Claude Opus 4.7 and later, GPT-6).
    """
    return bool(value) and _OPAQUE_AIP_ARN_MARKER in value


def _has_deprecated_sampling_params(model: str | None) -> bool:
    """Return True when the model rejects sampling parameters.

    Anthropic deprecated `temperature`, `top_p`, and `top_k` starting with
    Claude Opus 4.7, and every model released since (Opus 4.8, Sonnet 5,
    Fable 5, Mythos 5) rejects them too; sending any of them yields a 400 from
    Anthropic and from the providers that proxy it (Bedrock, Azure AI Foundry,
    Vertex AI). OpenAI's GPT-6 family likewise rejects `temperature` (observed
    on AWS Bedrock). See `_SAMPLING_DEPRECATED_MODEL_STEMS` for the covered
    set.

    The check normalizes case and `.`/`_` separators to `-`, then regex-
    searches against the patterns with a trailing-edge boundary, so
    `claude-sonnet-50` and `claude-sonnet-5verbose` do not match. This
    catches every format that embeds the model id (foundation model ids,
    cross-region profiles, foundation-model ARNs, inference-profile ARNs,
    Vertex `@`-suffixed ids).

    It does NOT catch:
    - Bedrock Application Inference Profile ARNs (e.g.
      `arn:aws:bedrock:...:application-inference-profile/abcd1234`), whose
      tail is an opaque profile id — the underlying model is not recoverable
      from the string. Pass the AIP ARN in `model_id` and keep the standard
      model id in `model`, or the strip won't fire.
    - Azure AI Foundry deployment names that omit the model id; rename the
      deployment to include the model id (e.g. `claude-sonnet-5`) so detection
      works.
    """
    if not model:
        return False
    normalized = model.lower().replace(".", "-").replace("_", "-")
    return any(rx.search(normalized) for rx in _SAMPLING_DEPRECATED_MODEL_PATTERNS)


def _strip_deprecated_sampling_params(validated: dict[str, "Any"]) -> dict[str, "Any"]:
    """Return a copy of `validated` with deprecated sampling params removed.

    The input dict is not mutated. Returns a shallow copy so callers can rely
    on `before is not after` and follow the file's copy-then-mutate style.

    `temperature` is the load-bearing case: `BaseChatCompletionParameters`
    declares `temperature: float | None = Field(default=0.1)`, so Pydantic's
    `model_dump()` re-emits the default even when the caller never set one.
    `top_p` and `top_k` are not declared fields and are normally dropped by
    Pydantic, but the strip defends against caller-supplied values flowing
    through `**adapter_metadata`.

    Checks both `model` and `model_id` so Bedrock callers routing through an
    Application Inference Profile are covered when the standard model id only
    appears in `model_id`.

    Contract change: the returned dict may not contain a `temperature` key.
    Consumers must read via `.get("temperature")`, not `dict["temperature"]`.
    """
    result = dict(validated)
    if any(_has_deprecated_sampling_params(result.get(f)) for f in _MODEL_ID_FIELDS):
        for param in _DEPRECATED_SAMPLING_PARAMS:
            result.pop(param, None)
    elif any(_looks_like_opaque_aip_arn(result.get(f)) for f in _MODEL_ID_FIELDS):
        # An opaque Bedrock AIP ARN reached us with no Anthropic model id in
        # any field. If the underlying foundation model is Opus 4.7+, the
        # upstream call will 400 on `temperature is deprecated`; this debug
        # log makes the strip-skipped state distinguishable from a
        # never-attempted strip when debugging the resulting 400. The guard
        # is intentionally narrow — the broader "any sampling param present"
        # form fires for every routine call because Pydantic's `model_dump`
        # always re-emits the default `temperature=0.1`.
        logger.debug(
            "Sampling-param strip skipped for opaque Bedrock AIP ARN; no "
            "model id field matched a deprecation pattern. Model ids: %s",
            {f: result.get(f) for f in _MODEL_ID_FIELDS if result.get(f)},
        )
    return result


def register_adapters(adapters: dict[str, dict[str, "Any"]], adapter_type: str) -> None:
    """Register all SDK v1 adapters of given type.

    Args:
        adapters: Dictionary to store registered adapters.
        adapter_type: Type of adapter to register.
    """
    adapter_type = adapter_type.lower()
    adapter_type_ver = adapter_type + "1"  # e.g. embedding1, llm1, etc

    cwd = os.path.dirname(os.path.abspath(__file__))
    adapter_dir = os.path.join(cwd, adapter_type_ver)
    py_files = [
        file
        for file in glob.glob(os.path.join(adapter_dir, "*.py"))
        if not file.startswith("__")
    ]

    for py_file in py_files:
        file_name_w_ext = os.path.basename(py_file)
        file_name, ext = os.path.splitext(file_name_w_ext)
        module_name = f"unstract.sdk1.adapters.{adapter_type_ver}.{file_name}"

        for name, obj in inspect.getmembers(import_module(module_name)):
            if name.startswith("__"):
                continue
            if not name.lower().endswith(f"{adapter_type}adapter"):
                continue
            if not inspect.isclass(obj) or obj.__module__ != module_name:
                continue

            # IMPORTANT!
            #
            # We are introspecting adapter classes to retrieve id and metadata.
            # However their repr is DIFFERENT from their type, because
            # pydantic is involved.
            # e.g. repr - class unstract.sdk1.adapters.llm1.base.OpenAILLMAdapter
            #      type - class pydantic._internal._model_construction.ModelMetaclass
            #
            # This leads to following matrix for various introspection methods:
            #
            # member type                 | hasattr(obj, "<member_name>") | "<member_name>" in obj.__dict__ | "<member_name>" in obj.__annotations__  # noqa: E501
            # ----------------------------|-------------------------------|---------------------------------|---------------------------------------  # noqa: E501
            # method    (e.g. `get_id`)   | True                          | True                            | False  # noqa: E501
            # attribute (e.g. `metadata`) | False                         | False                           | True  # noqa: E501
            if hasattr(obj, Common.ADAPTER_ID_GETTER) and hasattr(
                obj, Common.ADAPTER_METADATA_GETTER
            ):
                adapter_id = getattr(obj, Common.ADAPTER_ID_GETTER)()
                metadata = getattr(obj, Common.ADAPTER_METADATA_GETTER)()

                adapters[adapter_id] = {
                    Common.MODULE: metadata[Common.ADAPTER],
                    Common.METADATA: metadata,
                }


class BaseAdapter(ABC):
    """Adapter base class for compatibility with all SDK v1 providers."""

    # Settings that name a host this adapter connects to, and in what form.
    # ``LLM`` and ``Embedding`` check them before any call. The
    # concrete adapters also subclass a pydantic model, so they annotate their
    # own values as ClassVar too, or pydantic would read them as fields.
    DESTINATIONS: ClassVar[Mapping[str, Declaration]] = {}
    # Schema fields that look like destinations but are not dialled, with why.
    NON_DESTINATION_FIELDS: ClassVar[Mapping[str, str]] = {}

    @staticmethod
    @abstractmethod
    def get_id() -> str:
        pass

    @staticmethod
    @abstractmethod
    def get_name() -> str:
        pass

    @staticmethod
    @abstractmethod
    def get_description() -> str:
        pass

    @staticmethod
    @abstractmethod
    def get_provider() -> str:
        pass

    @staticmethod
    @abstractmethod
    def get_icon() -> str:
        pass

    @classmethod
    def get_doc_url(cls) -> str:
        return AdapterDocs.type_index_url(cls.get_adapter_type())

    @classmethod
    def get_json_schema(cls) -> str:
        schema_path = (
            f"{os.path.dirname(__file__)}/"
            f"{cls.get_adapter_type().name.lower()}1/static/"
            f"{cls.get_provider()}.json"
        )
        with open(schema_path) as f:
            return f.read()

    @staticmethod
    @abstractmethod
    def get_adapter_type() -> AdapterTypes:
        pass


class BaseChatCompletionParameters(BaseModel):
    """Base parameters for all SDK v1 providers.

    See https://docs.litellm.ai/docs/completion/input#input-params-1
    """

    # Validation errors reach logs and stored results, so they omit the settings.
    model_config = ConfigDict(hide_input_in_errors=True)

    model: str
    # The sampling temperature to be used, between 0 and 2.
    temperature: float | None = Field(default=0.1, ge=0, le=2)
    # The number of chat completion choices to generate for each input message.
    n: int | None = 1
    timeout: float | int | None = 600
    max_tokens: int | None = None
    max_retries: int | None = None

    @staticmethod
    @abstractmethod
    # NOTE: Apply metadata transformations before provider args validation.
    def validate(adapter_metadata: dict[str, "Any"]) -> dict[str, "Any"]:
        pass

    @staticmethod
    @abstractmethod
    def validate_model(adapter_metadata: dict[str, "Any"]) -> str:
        pass


class BaseEmbeddingParameters(BaseModel):
    """Base parameters for all SDK v1 embedding providers."""

    # Validation errors reach logs and stored results, so they omit the settings.
    model_config = ConfigDict(hide_input_in_errors=True)

    model: str
    timeout: float | int | None = 600
    max_retries: int | None = None

    @staticmethod
    @abstractmethod
    def validate(adapter_metadata: dict[str, "Any"]) -> dict[str, "Any"]:
        pass

    @staticmethod
    @abstractmethod
    def validate_model(adapter_metadata: dict[str, "Any"]) -> str:
        pass


class OpenAILLMParameters(BaseChatCompletionParameters):
    """See https://docs.litellm.ai/docs/providers/openai/."""

    api_key: str
    api_base: str
    api_version: str | None = None
    reasoning_effort: str | None = None

    @staticmethod
    def validate(adapter_metadata: dict[str, "Any"]) -> dict[str, "Any"]:
        adapter_metadata["model"] = OpenAILLMParameters.validate_model(adapter_metadata)

        # Handle OpenAI reasoning configuration
        enable_reasoning = adapter_metadata.get("enable_reasoning", False)

        # If enable_reasoning is not explicitly provided but reasoning_effort is present,
        # assume reasoning was enabled in a previous validation
        has_reasoning_effort = (
            "reasoning_effort" in adapter_metadata
            and adapter_metadata.get("reasoning_effort") is not None
        )
        if not enable_reasoning and has_reasoning_effort:
            enable_reasoning = True

        # Create a copy to avoid mutating the original metadata
        result_metadata = adapter_metadata.copy()

        if enable_reasoning:
            reasoning_effort = adapter_metadata.get("reasoning_effort", "medium")
            result_metadata["reasoning_effort"] = reasoning_effort
            result_metadata["temperature"] = 1

        # Create validation metadata excluding control fields
        exclude_fields = {"enable_reasoning"}
        if not enable_reasoning:
            exclude_fields.add("reasoning_effort")

        validation_metadata = {
            k: v for k, v in result_metadata.items() if k not in exclude_fields
        }

        validated = OpenAILLMParameters(**validation_metadata).model_dump()

        # Clean up result based on reasoning state
        if not enable_reasoning and "reasoning_effort" in validated:
            validated.pop("reasoning_effort")
        elif enable_reasoning:
            validated["reasoning_effort"] = result_metadata.get(
                "reasoning_effort", "medium"
            )

        return _strip_deprecated_sampling_params(validated)

    @staticmethod
    def validate_model(adapter_metadata: dict[str, "Any"]) -> str:
        model = adapter_metadata.get("model", "")
        # Only add openai/ prefix if the model doesn't already have it
        if model.startswith(_OPENAI_PROVIDER_PREFIX):
            return model
        else:
            return f"{_OPENAI_PROVIDER_PREFIX}{model}"


# LiteLLM provider prefixes hoisted to module constants so the same literal is
# not duplicated across `OpenAILLMParameters`, `OpenAICompatibleLLMParameters`,
# and the reasoning-model detector below.
_OPENAI_PROVIDER_PREFIX = "openai/"
_CUSTOM_OPENAI_PROVIDER_PREFIX = "custom_openai/"
_OPENAI_REASONING_MODEL_PATTERN = re.compile(r"^(o1|o3|o4|gpt-5|gpt-6)(?:[-/.]|$)")
# Keyless gateways still need a non-empty key; the OpenAI SDK rejects a
# null/blank one before any request reaches the endpoint.
_NO_AUTH_API_KEY = "no-auth"


def _is_openai_reasoning_model(model: str) -> bool:
    """Best-effort detection of OpenAI reasoning model names.

    The check is conservative — it matches only OpenAI's known reasoning
    families (o1, o3, o4, gpt-5, gpt-6) after stripping the LiteLLM `custom_openai/`
    prefix and optional `openai/` sub-prefix. Custom gateway model aliases
    that hide a reasoning model behind an unrelated name still need the
    explicit `enable_reasoning` opt-in.
    """
    if not model:
        return False
    if model.startswith(_CUSTOM_OPENAI_PROVIDER_PREFIX):
        model = model[len(_CUSTOM_OPENAI_PROVIDER_PREFIX) :]
    if model.startswith(_OPENAI_PROVIDER_PREFIX):
        model = model[len(_OPENAI_PROVIDER_PREFIX) :]
    return bool(_OPENAI_REASONING_MODEL_PATTERN.match(model.lower()))


def _is_openai_api_endpoint(api_base: str | None) -> bool:
    """Return True when api_base points at OpenAI's own HTTPS API host."""
    if not api_base:
        return False
    parsed = urlparse(api_base)
    return (
        parsed.scheme == "https" and (parsed.hostname or "").lower() == "api.openai.com"
    )


class OpenAICompatibleLLMParameters(BaseChatCompletionParameters):
    """See https://docs.litellm.ai/docs/providers/openai_compatible/."""

    api_key: str | None = None
    api_base: str
    reasoning_effort: str | None = None

    @staticmethod
    def validate(adapter_metadata: dict[str, "Any"]) -> dict[str, "Any"]:
        adapter_metadata["model"] = OpenAICompatibleLLMParameters.validate_model(
            adapter_metadata
        )
        api_key = adapter_metadata.get("api_key")
        if not (isinstance(api_key, str) and api_key.strip()):
            adapter_metadata["api_key"] = _NO_AUTH_API_KEY

        # Reasoning models (OpenAI gpt-5, o1, o3, ...) routed through an
        # OpenAI-compatible gateway reject `temperature != 1` and `max_tokens`
        # (require `max_completion_tokens`). LiteLLM's `custom_openai` provider
        # is generic and does not apply these transformations, so we route the
        # reasoning-only fields via `extra_body` (which LiteLLM forwards as-is)
        # and strip the rejected fields from the top-level kwargs.
        # Auto-detect known OpenAI reasoning model names so users do not have
        # to know that gpt-5 / o-series need special handling — they can still
        # opt in explicitly for custom gateway aliases that hide the model id.
        enable_reasoning = adapter_metadata.get("enable_reasoning", False)
        has_reasoning_effort = (
            "reasoning_effort" in adapter_metadata
            and adapter_metadata.get("reasoning_effort") is not None
        )
        # When validate() runs again on its own previous output, the reasoning
        # fields live ONLY inside `extra_body` (this method strips them from
        # the top level on the reasoning path). Recover them from there so
        # re-validation is idempotent for non-auto-detected aliases too.
        existing_extra_body = adapter_metadata.get("extra_body")
        has_reasoning_extra_body = (
            isinstance(existing_extra_body, dict)
            and existing_extra_body.get("reasoning_effort") is not None
        )
        # Infer reasoning only when `enable_reasoning` is ABSENT (e.g. on a
        # re-validation pass that already stripped the field). Skip the inference
        # if the user explicitly submitted `enable_reasoning: false` with a
        # leftover `reasoning_effort` — that's an explicit opt-out, not an
        # implicit opt-in.
        if (
            not enable_reasoning
            and "enable_reasoning" not in adapter_metadata
            and (has_reasoning_effort or has_reasoning_extra_body)
        ):
            enable_reasoning = True
        if not enable_reasoning and _is_openai_reasoning_model(adapter_metadata["model"]):
            enable_reasoning = True

        reasoning_effort = (
            adapter_metadata.get("reasoning_effort")
            or (
                existing_extra_body.get("reasoning_effort")
                if isinstance(existing_extra_body, dict)
                else None
            )
            or "medium"
        )

        exclude_fields = {"enable_reasoning"}
        if not enable_reasoning:
            exclude_fields.add("reasoning_effort")
        validation_metadata = {
            k: v for k, v in adapter_metadata.items() if k not in exclude_fields
        }
        validated = OpenAICompatibleLLMParameters(**validation_metadata).model_dump()

        if enable_reasoning:
            # Read max_tokens from the validated dict so Pydantic's `int | None`
            # coercion (e.g. "4096" -> 4096) has already been applied before the
            # value is forwarded to the upstream API via extra_body. On the
            # re-validation path the original max_tokens is in extra_body, not
            # at the top level — fall back to that to keep the value across
            # passes.
            max_tokens = validated.get("max_tokens")
            if max_tokens is None and isinstance(existing_extra_body, dict):
                max_tokens = existing_extra_body.get("max_completion_tokens")
            extra_body = {"reasoning_effort": reasoning_effort}
            if max_tokens is not None:
                extra_body["max_completion_tokens"] = max_tokens
            validated["extra_body"] = extra_body
            validated.pop("temperature", None)
            validated.pop("max_tokens", None)
            validated.pop("reasoning_effort", None)
        else:
            validated.pop("reasoning_effort", None)

        # The custom_openai/ prefix has no entry in the cost price map. Strip
        # it only for OpenAI's own endpoint; other gateways price the same
        # model name differently, so leave their cost unresolved.
        if _is_openai_api_endpoint(validated.get("api_base")):
            validated["cost_model"] = validated["model"][
                len(_CUSTOM_OPENAI_PROVIDER_PREFIX) :
            ]

        # Gateway aliases the reasoning detector does not recognise still carry
        # the model id; drop sampling params for models that reject them.
        return _strip_deprecated_sampling_params(validated)

    @staticmethod
    def validate_model(adapter_metadata: dict[str, "Any"]) -> str:
        model = str(adapter_metadata.get("model", "")).strip()
        if not model:
            raise ValueError("model is required for the OpenAI Compatible adapter.")
        if model.startswith(_CUSTOM_OPENAI_PROVIDER_PREFIX):
            return model
        return f"{_CUSTOM_OPENAI_PROVIDER_PREFIX}{model}"


# Shared validation for branded adapters that reuse the OpenAI-compatible wire
# protocol with a fixed default endpoint.
def _validate_branded_openai_compatible(
    adapter_metadata: dict[str, "Any"], default_api_base: str
) -> dict[str, "Any"]:
    # Endpoint stays overridable so a provider URL change needs no release.
    api_base = adapter_metadata.get("api_base")
    if not (isinstance(api_base, str) and api_base.strip()):
        api_base = default_api_base
    adapter_metadata = {**adapter_metadata, "api_base": api_base}
    return OpenAICompatibleLLMParameters.validate(adapter_metadata)


_NVIDIA_BUILD_API_BASE = "https://integrate.api.nvidia.com/v1"
_OPENROUTER_API_BASE = "https://openrouter.ai/api/v1"
_MINIMAX_API_BASE = "https://api.minimax.io/v1"
_OPENROUTER_PROVIDER_PREFIX = "openrouter/"
_MINIMAX_PROVIDER_PREFIX = "minimax/"
_MINIMAX_ANTHROPIC_PROVIDER_PREFIX = "anthropic/"
_MINIMAX_CONTEXT_WINDOWS = {
    "MiniMax-M3": 1_000_000,
}
# All M2.x variants share one window. Kept local because LiteLLM overstates it.
# REF: https://platform.minimax.io/docs/api-reference/text-openai-api
_MINIMAX_M2_CONTEXT_WINDOW = 204_800


def _minimax_provider_prefix(api_base: str) -> str:
    path = urlparse(api_base).path.rstrip("/").lower()
    if path.endswith("/anthropic"):
        return _MINIMAX_ANTHROPIC_PROVIDER_PREFIX
    return _MINIMAX_PROVIDER_PREFIX


def _is_minimax_m2_model(model_id: str) -> bool:
    return re.match(r"^minimax-m2(?:$|[.-])", model_id, re.IGNORECASE) is not None


def _minimax_context_window(model_id: str) -> int | None:
    if context_window := _MINIMAX_CONTEXT_WINDOWS.get(model_id):
        return context_window
    if _is_minimax_m2_model(model_id):
        return _MINIMAX_M2_CONTEXT_WINDOW
    return None


class NvidiaBuildLLMParameters(OpenAICompatibleLLMParameters):
    """OpenAI-compatible adapter for NVIDIA's hosted models (build.nvidia.com)."""

    # Required str so a directly-constructed instance stays valid.
    api_base: str = _NVIDIA_BUILD_API_BASE

    @staticmethod
    def validate(adapter_metadata: dict[str, "Any"]) -> dict[str, "Any"]:
        return _validate_branded_openai_compatible(
            adapter_metadata, _NVIDIA_BUILD_API_BASE
        )


class MiniMaxLLMParameters(BaseChatCompletionParameters):
    """Adapter for MiniMax's OpenAI- and Anthropic-compatible APIs."""

    api_key: str
    api_base: str = _MINIMAX_API_BASE
    temperature: float | None = Field(default=1, ge=0, le=2)
    thinking: dict[str, str] | None = None
    service_tier: str | None = None

    @staticmethod
    def validate(adapter_metadata: dict[str, "Any"]) -> dict[str, "Any"]:
        adapter_metadata = dict(adapter_metadata)
        api_base = adapter_metadata.get("api_base")
        if not (isinstance(api_base, str) and api_base.strip()):
            adapter_metadata["api_base"] = _MINIMAX_API_BASE

        adapter_metadata["model"] = MiniMaxLLMParameters.validate_model(adapter_metadata)
        model_id = adapter_metadata["model"].split("/", 1)[-1]

        service_tier = adapter_metadata.get("service_tier")
        if service_tier not in {None, "standard", "priority"}:
            raise ValueError("service_tier must be standard or priority.")

        if "enable_thinking" in adapter_metadata:
            enable_thinking = adapter_metadata.pop("enable_thinking")
            if not isinstance(enable_thinking, bool):
                raise ValueError("enable_thinking must be a boolean.")
            adapter_metadata["thinking"] = {
                "type": "adaptive" if enable_thinking else "disabled"
            }

        thinking = adapter_metadata.get("thinking")
        if thinking is None and _is_minimax_m2_model(model_id):
            thinking = {"type": "adaptive"}
            adapter_metadata["thinking"] = thinking
        if thinking is not None:
            if not isinstance(thinking, dict) or thinking.get("type") not in {
                "adaptive",
                "disabled",
            }:
                raise ValueError("thinking.type must be adaptive or disabled.")
            if _is_minimax_m2_model(model_id) and thinking["type"] == "disabled":
                raise ValueError(f"{model_id} does not support disabling thinking.")

        validated = MiniMaxLLMParameters(**adapter_metadata).model_dump()
        validated["cost_model"] = f"{_MINIMAX_PROVIDER_PREFIX}{model_id}"
        if context_window := _minimax_context_window(model_id):
            validated["context_window"] = context_window
        validated["allowed_openai_params"] = ["service_tier", "thinking"]
        return validated

    @staticmethod
    def validate_model(adapter_metadata: dict[str, "Any"]) -> str:
        raw_model = adapter_metadata.get("model")
        model = str(raw_model).strip() if raw_model is not None else ""
        if not model:
            raise ValueError("model is required for the MiniMax adapter.")
        for prefix in (
            _MINIMAX_PROVIDER_PREFIX,
            _MINIMAX_ANTHROPIC_PROVIDER_PREFIX,
        ):
            if model.startswith(prefix):
                model = model[len(prefix) :]
                break
        api_base = str(adapter_metadata.get("api_base") or _MINIMAX_API_BASE)
        return f"{_minimax_provider_prefix(api_base)}{model}"


class OpenRouterLLMParameters(BaseChatCompletionParameters):
    """Adapter for OpenRouter (openrouter.ai).

    Routed through LiteLLM's native `openrouter/` provider so per-token costs
    resolve and reasoning params map without provider-specific workarounds.
    """

    api_key: str
    api_base: str = _OPENROUTER_API_BASE
    reasoning_effort: str | None = None

    @staticmethod
    def validate(adapter_metadata: dict[str, "Any"]) -> dict[str, "Any"]:
        adapter_metadata = dict(adapter_metadata)
        api_base = adapter_metadata.get("api_base")
        if not (isinstance(api_base, str) and api_base.strip()):
            adapter_metadata["api_base"] = _OPENROUTER_API_BASE
        adapter_metadata["model"] = OpenRouterLLMParameters.validate_model(
            adapter_metadata
        )
        # Reasoning models reject a non-default temperature; drop it and send
        # reasoning_effort only when reasoning is enabled. On a re-validation
        # pass `enable_reasoning` is absent (it isn't serialized), so recover the
        # state from a surviving reasoning_effort to keep reload idempotent —
        # unless the user explicitly opted out with `enable_reasoning: false`.
        enable_reasoning = adapter_metadata.get("enable_reasoning", False)
        if (
            not enable_reasoning
            and "enable_reasoning" not in adapter_metadata
            and adapter_metadata.get("reasoning_effort") is not None
        ):
            enable_reasoning = True
        adapter_metadata.pop("enable_reasoning", None)
        if enable_reasoning:
            adapter_metadata["temperature"] = None
        else:
            adapter_metadata.pop("reasoning_effort", None)
        return OpenRouterLLMParameters(**adapter_metadata).model_dump()

    @staticmethod
    def validate_model(adapter_metadata: dict[str, "Any"]) -> str:
        model = str(adapter_metadata.get("model", "")).strip()
        if not model:
            raise ValueError("model is required for the OpenRouter adapter.")
        if model.startswith(_OPENROUTER_PROVIDER_PREFIX):
            return model
        return f"{_OPENROUTER_PROVIDER_PREFIX}{model}"


def _azure_rejects_sampling_params(model_ids: tuple[str, ...]) -> bool:
    """Whether an Azure OpenAI deployment serves a model that rejects sampling.

    The deployment name routes the call but need not name the model, so the
    real model id comes from the optional ``model`` field on the first pass and
    from ``cost_model`` -- which ``LLM`` passes back on every re-validation --
    after that. Any of them naming the model is enough.
    """
    return any(_has_deprecated_sampling_params(m) for m in model_ids)


def _without_sampling_params(validated: dict[str, "Any"]) -> dict[str, "Any"]:
    """Return a copy of ``validated`` with every sampling param removed."""
    return {k: v for k, v in validated.items() if k not in _DEPRECATED_SAMPLING_PARAMS}


class AzureOpenAILLMParameters(BaseChatCompletionParameters):
    """See https://docs.litellm.ai/docs/providers/azure/#completion---using-azure_ad_token-api_base-api_version."""

    api_base: str
    api_version: str | None = None
    api_key: str
    temperature: float | None = 1
    num_retries: int | None = 3
    reasoning_effort: str | None = None

    @model_validator(mode="before")
    @classmethod
    def set_model_from_deployment_name(cls, data: dict[str, "Any"]) -> dict[str, "Any"]:
        """Convert deployment_name to model field before validation."""
        if "deployment_name" in data:
            deployment_name = data.pop("deployment_name")
            if not deployment_name.startswith("azure/"):
                deployment_name = f"azure/{deployment_name}"
            data["model"] = deployment_name
        return data

    @staticmethod
    def validate(adapter_metadata: dict[str, "Any"]) -> dict[str, "Any"]:
        # Capture user-provided model name before deployment_name overwrites it.
        # On re-validation `model` holds the deployment, so `LLM` passes the
        # first pass's `cost_model` back; prefer it so the real id survives.
        original_model = adapter_metadata.get("cost_model") or adapter_metadata.get(
            "model", ""
        )

        adapter_metadata["model"] = AzureOpenAILLMParameters.validate_model(
            adapter_metadata
        )

        # Ensure we have the endpoint in the right format for Azure
        azure_endpoint = adapter_metadata.get("azure_endpoint", "")
        if azure_endpoint:
            adapter_metadata["api_base"] = azure_endpoint

        sampling_deprecated = _azure_rejects_sampling_params(
            (original_model, adapter_metadata["model"])
        )

        # Handle Azure OpenAI reasoning configuration
        enable_reasoning = adapter_metadata.get("enable_reasoning", False)

        # If enable_reasoning is not explicitly provided but reasoning_effort is present,
        # assume reasoning was enabled in a previous validation
        has_reasoning_effort = (
            "reasoning_effort" in adapter_metadata
            and adapter_metadata.get("reasoning_effort") is not None
        )
        if not enable_reasoning and has_reasoning_effort:
            enable_reasoning = True

        # Create a copy to avoid mutating the original metadata
        result_metadata = adapter_metadata.copy()

        if enable_reasoning:
            reasoning_effort = adapter_metadata.get("reasoning_effort", "medium")
            result_metadata["reasoning_effort"] = reasoning_effort
            result_metadata["temperature"] = 1

        # Create validation metadata excluding control fields
        exclude_fields = {"enable_reasoning"}
        if not enable_reasoning:
            exclude_fields.add("reasoning_effort")

        validation_metadata = {
            k: v for k, v in result_metadata.items() if k not in exclude_fields
        }

        validated = AzureOpenAILLMParameters(**validation_metadata).model_dump()

        # Clean up result based on reasoning state
        if not enable_reasoning and "reasoning_effort" in validated:
            validated.pop("reasoning_effort")
        elif enable_reasoning:
            validated["reasoning_effort"] = result_metadata.get(
                "reasoning_effort", "medium"
            )

        # Preserve actual model name for cost tracking (deployment_name is used
        # for LiteLLM routing but doesn't match pricing table entries)
        if original_model:
            cost_model = original_model
            if not cost_model.startswith("azure/"):
                cost_model = f"azure/{cost_model}"
            validated["cost_model"] = cost_model

        if sampling_deprecated:
            validated = _without_sampling_params(validated)

        return validated

    @staticmethod
    def validate_model(adapter_metadata: dict[str, "Any"]) -> str:
        # deployment_name ALWAYS takes precedence over model
        if "deployment_name" in adapter_metadata:
            deployment_name = adapter_metadata["deployment_name"]
            if deployment_name.startswith("azure/"):
                return deployment_name
            return f"azure/{deployment_name}"

        # Only use model if deployment_name doesn't exist (second validation call)
        model = adapter_metadata.get("model", "")
        if model.startswith("azure/"):
            return model
        return f"azure/{model}"


VERTEX_CREDENTIALS_REQUIRED = (
    "Vertex AI credentials are required. Paste the JSON key of the service "
    "account to use."
)
VERTEX_CREDENTIALS_NOT_TEXT = (
    "Vertex AI credentials must be the JSON key of the service account, as text."
)


class VertexAILLMParameters(BaseChatCompletionParameters):
    """See https://docs.litellm.ai/docs/providers/vertex."""

    vertex_credentials: str
    vertex_project: str
    vertex_location: str | None = None
    safety_settings: list[dict[str, str]]

    @staticmethod
    def _map_vertex_fields(metadata: dict[str, "Any"]) -> None:
        """Map user-facing field names to litellm's vertex_* parameter names."""
        if "json_credentials" in metadata and not metadata.get("vertex_credentials"):
            metadata["vertex_credentials"] = metadata["json_credentials"]
        if "project" in metadata and not metadata.get("vertex_project"):
            metadata["vertex_project"] = metadata["project"]
        loc = metadata.get("location")
        if loc and loc.strip() and not metadata.get("vertex_location"):
            metadata["vertex_location"] = loc.strip()

    @staticmethod
    def check_blank_credentials(adapter_metadata: object) -> None:
        """Refuse a blank or missing key.

        LiteLLM reads an empty ``vertex_credentials`` as none and falls back to
        the pod's own credentials (an env var — ``VERTEXAI_CREDENTIALS``, and
        for embeddings also ``VERTEX_CREDENTIALS`` — then
        ``google.auth.default()``), so the call would run as the pod's Google
        identity instead of the tenant's service account. A key that is
        present is not judged here; its format is the destination guard's.

        Applies on every deployment, including unchanged settings resubmitted
        on save (UN-4757).

        Raises:
            ValueError: when the settings are not a mapping, or the key is
                blank, missing or not text.
        """
        if not isinstance(adapter_metadata, Mapping):
            raise ValueError("Adapter settings must be a JSON object.")
        # Read only the key _map_vertex_fields would pass on, so a malformed
        # sibling field (a non-string location) cannot break the check.
        credentials = adapter_metadata.get("vertex_credentials") or adapter_metadata.get(
            "json_credentials"
        )
        if credentials is not None and not isinstance(credentials, str):
            raise ValueError(VERTEX_CREDENTIALS_NOT_TEXT)
        if not credentials or not credentials.strip():
            raise ValueError(VERTEX_CREDENTIALS_REQUIRED)

    @staticmethod
    def _get_thinking_config(
        metadata: dict[str, "Any"], enable_thinking: bool, has_existing: bool
    ) -> dict[str, "Any"] | None:
        """Build thinking configuration for Vertex AI models.

        Returns None if thinking should not be sent (pro models with disabled).
        """
        if enable_thinking:
            if has_existing:
                return metadata["thinking"]
            config = {"type": "enabled"}
            budget = metadata.get("budget_tokens")
            if budget is not None:
                config["budget_tokens"] = budget
            return config

        # Pro models don't allow disabling thinking with budget_tokens=0
        model_name = metadata.get("model", "").lower()
        if "pro" in model_name:
            return None

        # Non-pro models support disabling thinking with budget_tokens=0
        return {"type": "disabled", "budget_tokens": 0}

    @staticmethod
    def validate(adapter_metadata: dict[str, "Any"]) -> dict[str, "Any"]:
        # Make a copy so we don't modify the original
        metadata_copy = {**adapter_metadata}

        # Set model with proper prefix
        metadata_copy["model"] = VertexAILLMParameters.validate_model(metadata_copy)

        # Map user-facing fields to litellm's vertex_* parameter names
        VertexAILLMParameters._map_vertex_fields(metadata_copy)
        VertexAILLMParameters.check_blank_credentials(metadata_copy)

        # Handle Vertex AI thinking configuration (for Gemini models)
        enable_thinking = metadata_copy.get("enable_thinking", False)

        # If enable_thinking is not explicitly provided but thinking config exists
        has_thinking_config = (
            "thinking" in metadata_copy and metadata_copy.get("thinking") is not None
        )
        if not enable_thinking and has_thinking_config:
            enable_thinking = True

        # Create a copy to avoid mutating the original metadata
        result_metadata = metadata_copy.copy()

        # Get thinking config (may be None for pro models with thinking disabled)
        thinking_config = VertexAILLMParameters._get_thinking_config(
            metadata_copy, enable_thinking, has_thinking_config
        )
        if thinking_config is not None:
            result_metadata["thinking"] = thinking_config
            if enable_thinking and not has_thinking_config:
                result_metadata["temperature"] = 1

        # Handle safety settings
        ss_dict = result_metadata.get("safety_settings", {})

        # Handle case where safety_settings is already a list
        if isinstance(ss_dict, list):
            result_metadata["safety_settings"] = ss_dict
        else:
            # Convert dictionary format to list format
            result_metadata["safety_settings"] = [
                {
                    "category": "HARM_CATEGORY_HARASSMENT",
                    "threshold": ss_dict.get("harassment", "BLOCK_ONLY_HIGH"),
                },
                {
                    "category": "HARM_CATEGORY_HATE_SPEECH",
                    "threshold": ss_dict.get("hate_speech", "BLOCK_ONLY_HIGH"),
                },
                {
                    "category": "HARM_CATEGORY_SEXUALLY_EXPLICIT",
                    "threshold": ss_dict.get("sexual_content", "BLOCK_ONLY_HIGH"),
                },
                {
                    "category": "HARM_CATEGORY_DANGEROUS_CONTENT",
                    "threshold": ss_dict.get("dangerous_content", "BLOCK_ONLY_HIGH"),
                },
                {
                    "category": "HARM_CATEGORY_CIVIC_INTEGRITY",
                    "threshold": ss_dict.get("civic_integrity", "BLOCK_ONLY_HIGH"),
                },
            ]

        # These are the fields to preserve (in addition to model fields)
        fields_to_preserve = [
            "max_tokens",
            "max_retries",
            "timeout",
            "temperature",
            "n",
            "stream",
        ]

        # Create validation metadata excluding control fields
        validation_metadata = {
            k: v
            for k, v in result_metadata.items()
            if k not in ("enable_thinking", "budget_tokens", "thinking")
        }

        # First validate using pydantic
        validated_data = VertexAILLMParameters(**validation_metadata).model_dump()

        # Preserve any important fields not in the model
        for field in fields_to_preserve:
            if field in result_metadata and field not in validated_data:
                validated_data[field] = result_metadata[field]

        # Add thinking config only when present (not set for pro models with disabled)
        if "thinking" in result_metadata:
            validated_data["thinking"] = result_metadata["thinking"]

        return _strip_deprecated_sampling_params(validated_data)

    @staticmethod
    def validate_model(adapter_metadata: dict[str, "Any"]) -> str:
        model = adapter_metadata.get("model", "")
        # Only add vertex_ai/ prefix if the model doesn't already have it
        if model.startswith("vertex_ai/"):
            return model
        else:
            return f"vertex_ai/{model}"


# AWS Bedrock auth helpers: shared by LLM and Embedding param classes.
# `auth_type` is a UI-only selector (Access Keys vs IAM Role / Instance
# Profile) that drives form rendering. The backend translates the user's
# choice into actual credential handling here so that both validate()
# methods stay symmetric and a single bug fix applies to both paths.
_BEDROCK_AWS_KEY_FIELDS: tuple[str, ...] = (
    "aws_access_key_id",
    "aws_secret_access_key",
)
# LiteLLM expects the Bedrock bearer token as `api_key`; the UI uses the
# more descriptive `aws_bearer_token` and the resolver translates between them.
_BEDROCK_BEARER_TOKEN_FIELD: str = "aws_bearer_token"
_BEDROCK_LITELLM_BEARER_KWARG: str = "api_key"
_BEDROCK_VALID_AUTH_TYPES: frozenset[str | None] = frozenset(
    {None, "access_keys", "iam_role", "bearer_token"}
)


def _drop_bedrock_access_keys(validated: dict[str, "Any"]) -> None:
    for key in _BEDROCK_AWS_KEY_FIELDS:
        validated.pop(key, None)


def _require_bedrock_access_keys(validated: dict[str, "Any"]) -> None:
    for key in _BEDROCK_AWS_KEY_FIELDS:
        value = validated.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{key} is required when auth_type is 'access_keys'.")


def _translate_bedrock_bearer_token(validated: dict[str, "Any"]) -> None:
    """Move ``aws_bearer_token`` to ``api_key``; raise if missing or blank.

    Stripped before storing so surrounding whitespace doesn't reach the
    ``Authorization`` header — AWS rejects mismatched bearer values with
    an opaque 401.
    """
    token = validated.pop(_BEDROCK_BEARER_TOKEN_FIELD, None)
    if not isinstance(token, str) or not token.strip():
        raise ValueError(
            f"{_BEDROCK_BEARER_TOKEN_FIELD} is required when auth_type is 'bearer_token'."
        )
    validated[_BEDROCK_LITELLM_BEARER_KWARG] = token.strip()


def _resolve_bedrock_aws_credentials(
    adapter_metadata: dict[str, "Any"],
    validated: dict[str, "Any"],
) -> dict[str, "Any"]:
    """Apply auth_type semantics to the validated LiteLLM kwargs.

    Each branch drops the credentials belonging to the *other* modes so a
    re-saved adapter cannot leak stale long-lived secrets. Blank values
    in an explicitly-selected mode raise rather than fall through to the
    boto3 default chain, which would mask the misconfiguration.

    - ``iam_role``: drop access keys and bearer token; boto3's default
      chain (IRSA / instance profile / env vars / AWS Profile) takes over.
    - ``access_keys``: require non-blank access keys; drop bearer token.
    - ``bearer_token``: require non-blank ``aws_bearer_token``; drop
      access keys; translate the token to ``api_key`` for LiteLLM.
    - ``None`` (legacy, pre-``auth_type``): lenient strip of empty access
      keys; drop any bearer token (must be opted into explicitly).

    Raises:
        ValueError: on unknown ``auth_type``, blank access keys in
            ``access_keys`` mode, or blank token in ``bearer_token`` mode.
    """
    auth_type = adapter_metadata.get("auth_type")
    if auth_type not in _BEDROCK_VALID_AUTH_TYPES:
        raise ValueError(
            f"Unknown auth_type {auth_type!r}; expected one of "
            f"{sorted(t for t in _BEDROCK_VALID_AUTH_TYPES if t)!r} or absent."
        )

    if auth_type == "iam_role":
        _drop_bedrock_access_keys(validated)
        validated.pop(_BEDROCK_BEARER_TOKEN_FIELD, None)
        validated.pop(_BEDROCK_LITELLM_BEARER_KWARG, None)
        return validated

    if auth_type == "access_keys":
        _require_bedrock_access_keys(validated)
        validated.pop(_BEDROCK_BEARER_TOKEN_FIELD, None)
        validated.pop(_BEDROCK_LITELLM_BEARER_KWARG, None)
        return validated

    if auth_type == "bearer_token":
        _drop_bedrock_access_keys(validated)
        _translate_bedrock_bearer_token(validated)
        return validated

    # No auth_type: strip blank access keys (boto3 chain takes over) and
    # drop any bearer token — bearer auth must be opted into explicitly
    # via auth_type='bearer_token' rather than promoted from this branch.
    # A non-blank `api_key` is preserved here to support `LLM.complete()`'s
    # re-validation pass, where bearer-mode kwargs round-trip without their
    # original `auth_type`. A blank `api_key` (Pydantic's `None` default
    # for an unset field) is dropped so LiteLLM doesn't see `api_key=None`.
    for key in _BEDROCK_AWS_KEY_FIELDS:
        if not validated.get(key):
            validated.pop(key, None)
    validated.pop(_BEDROCK_BEARER_TOKEN_FIELD, None)
    if not validated.get(_BEDROCK_LITELLM_BEARER_KWARG):
        validated.pop(_BEDROCK_LITELLM_BEARER_KWARG, None)
    return validated


def _pack_bedrock_guardrail_config(metadata: dict[str, "Any"]) -> None:
    """Translate snake_case guardrail_* fields into LiteLLM's guardrailConfig."""
    identifier = _clean_str(metadata.get("guardrail_identifier"))
    if not identifier:
        return
    version = _clean_str(metadata.get("guardrail_version"))
    # Fail fast — Bedrock rejects identifier without version with an opaque error.
    if not version:
        raise ValueError(
            "guardrail_version is required when guardrail_identifier is set."
        )
    cfg: dict[str, str] = {
        "guardrailIdentifier": identifier,
        "guardrailVersion": version,
    }
    trace = _clean_str(metadata.get("guardrail_trace"))
    if trace:
        cfg["trace"] = trace
    metadata["guardrailConfig"] = cfg


def _clean_str(value: str | None) -> str | None:
    """Strip surrounding whitespace; return None if the result is empty."""
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _is_bedrock_mantle_model(model: str) -> bool:
    """Whether ``model`` is served by the AWS Bedrock Mantle endpoint.

    Mantle (``bedrock-mantle.<region>.api.aws``) is a separate,
    OpenAI-compatible endpoint from the classic ``bedrock-runtime``
    Converse/Invoke surface, and LiteLLM exposes it as its own provider
    (``bedrock_mantle/``). The two model-id namespaces look confusingly
    similar -- ``openai.gpt-oss-120b-1:0`` is a Converse model while
    ``openai.gpt-oss-120b`` is a Mantle one -- and some ids, such as
    ``deepseek.v3.2``, are listed for both, so membership **for an
    unprefixed id** is decided by an exact lookup in LiteLLM's own registry,
    never by a family or substring match. An explicit prefix on the incoming id
    short-circuits that lookup and always wins, so an operator can override the
    routing by typing the fully-qualified model id (``validate_model`` refuses
    that override for Claude, which Mantle cannot serve here).

    Anything LiteLLM does not list as a Mantle model keeps the classic route:
    Titan, Nova, ARNs, and the ``us.``/``global.`` cross-Region inference
    profile ids that belong to ``bedrock-runtime``. Note that set is not
    closed — it also contains any genuine Mantle model missing from the
    registry this process loaded, which routes to ``bedrock/`` and fails there.

    Claude ids are the one exception to the registry lookup: an unprefixed
    Claude id always keeps the classic route, even when LiteLLM lists it under
    ``bedrock_mantle/`` (it does for the Claude 5 family in the remote
    registry). Mantle serves Claude only through the Anthropic Messages API,
    while ``litellm.completion()`` sends every ``bedrock_mantle/`` model to
    ``/v1/chat/completions``, which Mantle does not serve for Claude.
    """
    if model.startswith(_BEDROCK_MANTLE_PREFIX):
        return True
    if model.startswith(_BEDROCK_PREFIX):
        return False
    if _is_bedrock_claude_model_id(model):
        return False
    # Imported lazily: base1 is imported during adapter discovery, and litellm
    # is a heavy import we do not want on that path unless it is needed.
    import litellm

    return f"{_BEDROCK_MANTLE_PREFIX}{model}" in litellm.model_cost


def _is_listed_for_classic_bedrock(model: str) -> bool:
    """Whether LiteLLM lists an unprefixed id for the classic Bedrock route."""
    import litellm

    return (
        model in litellm.model_cost or f"{_BEDROCK_PREFIX}{model}" in litellm.model_cost
    )


def _uses_classic_only_feature(metadata: dict[str, "Any"]) -> bool:
    """Whether a Guardrail or an Application Inference Profile is configured.

    Accepts both forms of the Guardrail: the adapter form's
    ``guardrail_identifier`` and the packed ``guardrailConfig``.
    """
    return bool(
        _clean_str(metadata.get("guardrail_identifier"))
        or metadata.get("guardrailConfig")
        or _clean_str(metadata.get("model_id"))
    )


def _is_bedrock_claude_model_id(model: str) -> bool:
    """Whether a Bedrock model id names a Claude model, by its vendor prefix.

    Matches ``anthropic.<name>``, a geo or region qualified form of it
    (``us.anthropic.<name>``, ``us-gov-west-1/anthropic.<name>``) and the
    vendorless ``claude-<name>`` aliases. Deliberately not a substring match,
    so another vendor's model with "claude" in its name still gets the
    registry lookup.
    """
    name = model.rsplit("/", 1)[-1].lower()
    return name.startswith("claude-") or "anthropic" in name.split(".")[:2]


def _reject_unroutable_bedrock_claude(model: str, model_id: str | None = None) -> None:
    """Fail validation for a Claude id that no Bedrock route here can serve.

    Four cases can never succeed, so they are refused when the adapter is
    saved rather than on every call:

    - an explicit ``bedrock_mantle/`` prefix: LiteLLM sends it to Mantle's
      ``/v1/chat/completions``, which AWS does not serve for Claude;
    - a ``claude-*-latest`` alias: LiteLLM cannot resolve it on the classic
      route and raises before any request is made;
    - an id LiteLLM lists for Mantle only: ``bedrock-runtime`` rejects it as an
      invalid model identifier;
    - a bare Claude 4+ id with no inference profile: see
      ``_reject_bare_profile_only_bedrock_claude``.
    """
    hint = (
        "Enter the full Bedrock model ID or inference profile ID as AWS lists "
        "it, e.g. 'us.anthropic.claude-haiku-4-5-20251001-v1:0'."
    )
    if model.startswith(_BEDROCK_MANTLE_PREFIX):
        if _is_bedrock_claude_model_id(model):
            raise ValueError(
                f"'{model}': Claude models are not supported on the Bedrock "
                f"Mantle route. Remove the '{_BEDROCK_MANTLE_PREFIX}' prefix. {hint}"
            )
        return
    if _BEDROCK_CLAUDE_ALIAS.fullmatch(model.removeprefix(_BEDROCK_PREFIX)):
        raise ValueError(f"'{model}' is an alias, not a Bedrock model ID. {hint}")
    if _is_bedrock_claude_listed_for_mantle_only(model):
        raise ValueError(
            f"'{model}' is not a model ID the standard Bedrock endpoint accepts, "
            f"and Claude models are not supported on the Bedrock Mantle route. {hint}"
        )
    if not model_id or _is_bare_family_first_claude(model_id):
        _reject_bare_profile_only_bedrock_claude(model)


def _is_bare_family_first_claude(model: str) -> bool:
    """Whether ``model`` is a bare Claude 4+ id, with no geo or ARN prefix."""
    bare = model.removeprefix(_BEDROCK_PREFIX).rsplit("/", 1)[-1]
    return _BEDROCK_FAMILY_FIRST_CLAUDE.match(bare.lower()) is not None


def _reject_bare_profile_only_bedrock_claude(model: str) -> None:
    """Refuse a bare Claude 4+ id, which ``bedrock-runtime`` serves only via a profile.

    AWS serves the bare id (``anthropic.claude-opus-5``) only through an
    inference profile; the cross-Region profile id
    (``us.anthropic.claude-opus-5``) works.

    Scoped to the family-first ids of Claude 4 and later. The older Claude 3.x,
    v2 and Instant ids are left alone: some are served on demand, and an
    adapter already saved with one must keep working, because ``validate()``
    runs again on every completion. A caller setting ``model_id`` (an
    Application Inference Profile ARN or a profile id) is exempt, since LiteLLM
    sends that to AWS in place of ``model``.
    """
    if not _is_bare_family_first_claude(model):
        return
    bare = model.removeprefix(_BEDROCK_PREFIX).rsplit("/", 1)[-1]
    raise ValueError(
        f"'{model}': Bedrock serves this Claude model only through an inference "
        f"profile. Enter its cross-Region inference profile ID instead, e.g. "
        f"'us.{bare}' (or the 'eu.', 'apac.', 'us-gov.' or 'global.' form your "
        f"Region uses)."
    )


def _is_bedrock_anthropic_model(metadata: dict[str, "Any"]) -> bool:
    """Whether the configured Bedrock model is an Anthropic/Claude one.

    Checks both ``model`` and ``model_id`` so callers routing through a
    Bedrock Application Inference Profile (opaque ARN in ``model``, Claude id
    in ``model_id``) are still recognised.
    """
    model_ids = " ".join(
        str(metadata.get(field, "")) for field in _MODEL_ID_FIELDS
    ).lower()
    return "anthropic" in model_ids or "claude" in model_ids


def _is_bedrock_claude_listed_for_mantle_only(model: str) -> bool:
    """Whether LiteLLM lists a Claude id for Mantle and not for the classic route.

    True for ``anthropic.claude-haiku-4-5`` and ``anthropic.claude-mythos-5``:
    each has a ``bedrock_mantle/`` registry entry and none for ``bedrock/``.
    ``bedrock-runtime`` rejects both as invalid model identifiers, so no route
    here can serve them.
    """
    bare = model.removeprefix(_BEDROCK_PREFIX)
    if not _is_bedrock_claude_model_id(bare):
        return False
    import litellm

    if f"{_BEDROCK_MANTLE_PREFIX}{bare}" not in litellm.model_cost:
        return False
    return not _is_listed_for_classic_bedrock(bare)


def _apply_bedrock_reasoning_config(metadata: dict[str, "Any"]) -> bool:
    """Write the reasoning config for the model's family into ``metadata``.

    Bedrock exposes two different shapes behind the one user-facing switch:
    Anthropic models take a ``thinking`` block with an explicit token budget,
    while every other reasoning-capable family (Mantle GPT-5.x, gpt-oss on
    Converse, Nova 2) takes ``reasoning_effort``, which LiteLLM then maps to
    that family's own wire field. Emitting the Anthropic shape for a
    non-Anthropic model is a silent no-op -- LiteLLM drops it -- which is why
    the switch produced no *reasoning* outside Claude before this mapping
    existed. It was never wholly inert, though: the ``temperature = 1`` write
    below is unconditional, so enabling the toggle has always changed sampling
    for every Bedrock family, including ones that cannot reason at all.

    Returns whether reasoning ended up enabled, so the caller can decide which
    keys to carry onto the validated payload.
    """
    enable_thinking = bool(metadata.get("enable_thinking", False))

    # `enable_thinking` is a UI-only control field and is stripped before the
    # kwargs are stored, so on re-validation an already-configured reasoning
    # payload is the only evidence that it was switched on.
    has_thinking_config = metadata.get("thinking") is not None
    has_reasoning_effort = metadata.get("reasoning_effort") is not None
    if has_thinking_config or has_reasoning_effort:
        enable_thinking = True

    if not enable_thinking:
        return False

    # Both shapes require an unconstrained temperature.
    metadata["temperature"] = 1

    if not _is_bedrock_anthropic_model(metadata):
        # LiteLLM routes `reasoning_effort` per family (Mantle ->
        # reasoning.effort, gpt-oss -> additionalModelRequestFields, Nova 2 ->
        # reasoningConfig) and drops it for families that cannot reason, which
        # matches the previous behaviour for those models.
        metadata["reasoning_effort"] = (
            metadata.get("reasoning_effort") or _DEFAULT_REASONING_EFFORT
        )
        metadata.pop("thinking", None)
        return True

    # Mirrors the pop in the branch above: the two shapes are mutually
    # exclusive, and leaving a stray `reasoning_effort` on an Anthropic model
    # would emit both. That is inert on the wire only because
    # `litellm.drop_params` discards it on the Converse route, which is not a
    # guarantee worth resting on.
    metadata.pop("reasoning_effort", None)
    if not has_thinking_config:
        thinking_config: dict[str, Any] = {"type": "enabled"}
        budget_tokens = metadata.get("budget_tokens")
        if budget_tokens is not None:
            thinking_config["budget_tokens"] = budget_tokens
        metadata["thinking"] = thinking_config
    return True


# Params the Bedrock Mantle endpoint has no field for, mapped to the label used
# when telling the operator they were ignored. Single source of truth: the strip
# below iterates this mapping, so a new key cannot be added without its label.
_MANTLE_UNSUPPORTED_PARAMS: dict[str, str] = {
    "guardrailConfig": "Bedrock Guardrails",
    "model_id": "Application Inference Profile ARNs",
}


def _strip_unsupported_mantle_params(validated: dict[str, "Any"]) -> None:
    """Drop Bedrock-only params that the Mantle endpoint cannot honour.

    Guardrails and Application Inference Profiles are features of the
    ``bedrock-runtime`` Converse/Invoke APIs; the Mantle endpoint speaks the
    OpenAI wire format and has no field for either (AWS documents guardrails
    as "Converse API only" for these models). LiteLLM silently discards them,
    which would leave an operator believing a guardrail is enforced when it is
    not -- so drop them here and say so loudly.
    """
    unsupported = [key for key in _MANTLE_UNSUPPORTED_PARAMS if validated.get(key)]
    if not unsupported:
        return
    for key in unsupported:
        validated.pop(key, None)
    logger.warning(
        "AWS Bedrock model %r is served by the Bedrock Mantle endpoint, which "
        "does not support %s. The setting(s) were ignored -- to apply a "
        "Guardrail or an Application Inference Profile, use a model served by "
        "the standard Bedrock (Converse) endpoint.",
        validated.get("model"),
        " and ".join(_MANTLE_UNSUPPORTED_PARAMS[key] for key in unsupported),
    )


class AWSBedrockLLMParameters(BaseChatCompletionParameters):
    """See https://docs.litellm.ai/docs/providers/bedrock."""

    aws_access_key_id: str | None = None
    aws_secret_access_key: str | None = None
    # AWS_BEARER_TOKEN_BEDROCK; resolver translates to LiteLLM's `api_key`.
    aws_bearer_token: str | None = None
    # Declared so it survives `LLM.complete()`'s re-validation of self.kwargs;
    # otherwise Pydantic would drop it as an unknown field.
    api_key: str | None = None
    aws_region_name: str | None = None
    aws_profile_name: str | None = None  # For AWS SSO authentication
    model_id: str | None = None  # For Application Inference Profile (cost tracking)
    max_retries: int | None = None
    # Declared so it survives Pydantic re-validation of kwargs.
    # Matches LiteLLM's Bedrock kwarg name, hence the mixed case.
    guardrailConfig: dict | None = None  # noqa: N815

    @staticmethod
    def validate(adapter_metadata: dict[str, "Any"]) -> dict[str, "Any"]:
        adapter_metadata["model"] = AWSBedrockLLMParameters.validate_model(
            adapter_metadata
        )
        if "region_name" in adapter_metadata and not adapter_metadata.get(
            "aws_region_name"
        ):
            adapter_metadata["aws_region_name"] = adapter_metadata["region_name"]

        # Create a copy to avoid mutating the original metadata
        result_metadata = adapter_metadata.copy()

        enable_thinking = _apply_bedrock_reasoning_config(result_metadata)

        # Prompt caching is opt-in and applied on the message payload (a
        # `cache_control` block on the stable system prompt), not as a LiteLLM
        # completion param, so it is excluded from Pydantic validation and
        # carried through on the validated dict for the LLM layer to read.
        # Only Anthropic/Claude models on Bedrock support prompt caching, so
        # don't advertise the flag for other Bedrock families (Titan, Llama,
        # etc.). The LLM layer enforces the same model gate; this just keeps the
        # validated metadata honest.
        # The Anthropic check reuses the same helper as the reasoning config, so
        # the two gates *inside this function* cannot drift apart. It checks
        # both ``model`` and ``model_id`` so callers routing through a Bedrock
        # Application Inference Profile (opaque ARN in ``model``, Claude id in
        # ``model_id``) still qualify. Note the LLM layer keeps its own markers
        # (`llm.py`'s `_BEDROCK_CACHE_MODEL_MARKERS`) and does not call this
        # helper, so extending the helper alone will not move that gate.
        enable_prompt_caching = bool(
            adapter_metadata.get("enable_prompt_caching", False)
        ) and _is_bedrock_anthropic_model(result_metadata)

        _pack_bedrock_guardrail_config(result_metadata)

        # Create validation metadata excluding control fields. `auth_type` is
        # a UI-only selector that drives form rendering; LiteLLM never sees it.
        validation_metadata = {
            k: v
            for k, v in result_metadata.items()
            if k
            not in (
                "enable_thinking",
                "budget_tokens",
                "thinking",
                "reasoning_effort",
                "auth_type",
                "guardrail_identifier",
                "guardrail_version",
                "guardrail_trace",
                "enable_prompt_caching",
            )
        }

        validated = AWSBedrockLLMParameters(**validation_metadata).model_dump()

        # Drop unset value so it isn't forwarded as `None`.
        if not validated.get("guardrailConfig"):
            validated.pop("guardrailConfig", None)

        # Re-attach the reasoning config if enabled. Exactly one of the two
        # shapes is present, decided by the model family above.
        # `reasoning_effort` is deliberately not a declared field: it is
        # stripped from `validation_metadata` below, so Pydantic never sees it
        # and re-attaching here is what carries it across `LLM.complete()`'s
        # re-validation of self.kwargs.
        if enable_thinking:
            if "thinking" in result_metadata:
                validated["thinking"] = result_metadata["thinking"]
            if result_metadata.get("reasoning_effort"):
                validated["reasoning_effort"] = result_metadata["reasoning_effort"]

        # Bedrock Mantle is an OpenAI-compatible endpoint with no field for
        # Guardrails or Application Inference Profiles; drop them loudly rather
        # than let LiteLLM discard them behind the operator's back.
        if _is_bedrock_mantle_model(validated.get("model", "")):
            _strip_unsupported_mantle_params(validated)

        # Apply Bedrock auth semantics: IAM Role mode drops keys, Access
        # Keys mode requires non-blank values, legacy (no auth_type) is
        # lenient. Reads auth_type from result_metadata since validation_
        # metadata strips it before Pydantic.
        validated = _resolve_bedrock_aws_credentials(result_metadata, validated)
        validated["enable_prompt_caching"] = enable_prompt_caching
        return _strip_deprecated_sampling_params(validated)

    @staticmethod
    def validate_model(adapter_metadata: dict[str, "Any"]) -> str:
        """Prefix the model id with the LiteLLM provider that serves it.

        Models on the OpenAI-compatible Bedrock Mantle endpoint (OpenAI
        GPT-5.x, Google Gemma 4, xAI Grok) must be routed as
        ``bedrock_mantle/<model>``; everything else, Claude included, keeps
        the classic ``bedrock/<model>`` Converse/Invoke route. A model listed
        for both goes to Mantle, unless the adapter has a Guardrail or an
        Application Inference Profile, which only the classic route supports.
        Idempotent: an
        already prefixed id is returned untouched, which matters because
        ``LLM.complete()`` re-validates the kwargs on every call.

        Raises ``ValueError`` for a Claude id no route can serve; see
        ``_reject_unroutable_bedrock_claude``.
        """
        model = adapter_metadata.get("model", "")
        _reject_unroutable_bedrock_claude(model, adapter_metadata.get("model_id"))
        if model.startswith((_BEDROCK_PREFIX, _BEDROCK_MANTLE_PREFIX)):
            return model
        if _is_bedrock_mantle_model(model) and not (
            _uses_classic_only_feature(adapter_metadata)
            and _is_listed_for_classic_bedrock(model)
        ):
            return f"{_BEDROCK_MANTLE_PREFIX}{model}"
        return f"{_BEDROCK_PREFIX}{model}"


class AnthropicLLMParameters(BaseChatCompletionParameters):
    """See https://docs.litellm.ai/docs/providers/anthropic."""

    api_key: str

    @staticmethod
    def validate(adapter_metadata: dict[str, "Any"]) -> dict[str, "Any"]:
        adapter_metadata["model"] = AnthropicLLMParameters.validate_model(
            adapter_metadata
        )

        # Handle Anthropic thinking configuration
        enable_thinking = adapter_metadata.get("enable_thinking", False)

        # If enable_thinking is not explicitly provided but thinking config is present,
        # assume thinking was enabled in a previous validation
        has_thinking_config = (
            "thinking" in adapter_metadata
            and adapter_metadata.get("thinking") is not None
        )
        if not enable_thinking and has_thinking_config:
            enable_thinking = True

        # Handle extended context (1M tokens) configuration
        enable_extended_context = adapter_metadata.get("enable_extended_context", False)

        # If enable_extended_context is not explicitly provided but extra_headers
        # with context-1m is present, assume it was enabled in a previous validation
        extra_headers = adapter_metadata.get("extra_headers", {}) or {}
        anthropic_beta = str(extra_headers.get("anthropic-beta", ""))
        has_extended_context_header = (
            "extra_headers" in adapter_metadata
            and adapter_metadata.get("extra_headers") is not None
            and "anthropic-beta" in extra_headers
            and "context-1m" in anthropic_beta
        )
        if not enable_extended_context and has_extended_context_header:
            enable_extended_context = True

        # Create a copy to avoid mutating the original metadata
        result_metadata = adapter_metadata.copy()

        if enable_thinking:
            if has_thinking_config:
                # Preserve existing thinking config
                result_metadata["thinking"] = adapter_metadata["thinking"]
            else:
                # Create new thinking config
                thinking_config = {"type": "enabled"}
                budget_tokens = adapter_metadata.get("budget_tokens")
                if budget_tokens is not None:
                    thinking_config["budget_tokens"] = budget_tokens
                result_metadata["thinking"] = thinking_config
                result_metadata["temperature"] = 1

        # Prompt caching is opt-in and applied on the message payload (a
        # `cache_control` block on the stable system prompt), not as a LiteLLM
        # completion param, so it is excluded from Pydantic validation and
        # carried through on the validated dict for the LLM layer to read.
        enable_prompt_caching = bool(adapter_metadata.get("enable_prompt_caching", False))

        # Create validation metadata excluding control fields
        exclude_fields = (
            "enable_thinking",
            "budget_tokens",
            "thinking",
            "enable_extended_context",
            "extra_headers",
            "enable_prompt_caching",
        )
        validation_metadata = {
            k: v for k, v in result_metadata.items() if k not in exclude_fields
        }

        validated = AnthropicLLMParameters(**validation_metadata).model_dump()

        # Add thinking config to final result if enabled
        if enable_thinking and "thinking" in result_metadata:
            validated["thinking"] = result_metadata["thinking"]

        # Add extra_headers for extended context (1M tokens) if enabled
        if enable_extended_context:
            validated["extra_headers"] = {"anthropic-beta": "context-1m-2025-08-07"}

        validated["enable_prompt_caching"] = enable_prompt_caching

        return _strip_deprecated_sampling_params(validated)

    @staticmethod
    def validate_model(adapter_metadata: dict[str, "Any"]) -> str:
        model = adapter_metadata.get("model", "")
        # Only add anthropic/ prefix if the model doesn't already have it
        if model.startswith("anthropic/"):
            return model
        else:
            return f"anthropic/{model}"


class GeminiLLMParameters(BaseChatCompletionParameters):
    """See https://docs.litellm.ai/docs/providers/gemini."""

    api_key: str

    @staticmethod
    def validate(adapter_metadata: dict[str, "Any"]) -> dict[str, "Any"]:
        result_metadata = adapter_metadata.copy()
        result_metadata["model"] = GeminiLLMParameters.validate_model(adapter_metadata)

        # Handle Gemini thinking configuration
        enable_thinking = adapter_metadata.get("enable_thinking", False)

        # If enable_thinking is not explicitly provided but thinking config is present,
        # assume thinking was enabled in a previous validation
        has_thinking_config = (
            "thinking" in adapter_metadata
            and adapter_metadata.get("thinking") is not None
        )
        if not enable_thinking and has_thinking_config:
            enable_thinking = True

        if enable_thinking:
            if has_thinking_config:
                result_metadata["thinking"] = adapter_metadata["thinking"]
            else:
                budget_tokens = adapter_metadata.get("budget_tokens")
                if budget_tokens is None:
                    raise ValueError(
                        "budget_tokens is required when thinking mode is enabled"
                    )
                if not isinstance(budget_tokens, int) or budget_tokens < 1024:
                    raise ValueError(
                        f"budget_tokens must be an integer >= 1024, got {budget_tokens}"
                    )
                result_metadata["thinking"] = {
                    "type": "enabled",
                    "budget_tokens": budget_tokens,
                }
            # Gemini thinking mode requires temperature=1
            result_metadata["temperature"] = 1

        # Exclude control fields from pydantic validation
        exclude_fields = ("enable_thinking", "budget_tokens", "thinking")
        validation_metadata = {
            k: v for k, v in result_metadata.items() if k not in exclude_fields
        }

        validated = GeminiLLMParameters(**validation_metadata).model_dump()

        if enable_thinking and "thinking" in result_metadata:
            validated["thinking"] = result_metadata["thinking"]

        return validated

    @staticmethod
    def validate_model(adapter_metadata: dict[str, "Any"]) -> str:
        model = str(adapter_metadata.get("model", "")).strip()
        if not model:
            raise ValueError("model is required")
        if model.startswith("gemini/"):
            return model
        else:
            return f"gemini/{model}"


class AnyscaleLLMParameters(BaseChatCompletionParameters):
    """See https://docs.litellm.ai/docs/providers/anyscale."""

    api_key: str

    @staticmethod
    def validate(adapter_metadata: dict[str, "Any"]) -> dict[str, "Any"]:
        adapter_metadata["model"] = AnyscaleLLMParameters.validate_model(adapter_metadata)

        return AnyscaleLLMParameters(**adapter_metadata).model_dump()

    @staticmethod
    def validate_model(adapter_metadata: dict[str, "Any"]) -> str:
        model = adapter_metadata.get("model", "")
        # Only add anyscale/ prefix if the model doesn't already have it
        if model.startswith("anyscale/"):
            return model
        else:
            return f"anyscale/{model}"


class MistralLLMParameters(BaseChatCompletionParameters):
    """See https://docs.litellm.ai/docs/providers/mistral."""

    api_key: str
    reasoning_effort: str | None = None  # For Magistral models: low, medium, high

    @staticmethod
    def validate(adapter_metadata: dict[str, "Any"]) -> dict[str, "Any"]:
        adapter_metadata["model"] = MistralLLMParameters.validate_model(adapter_metadata)

        # Handle Mistral reasoning configuration (for Magistral models)
        enable_reasoning = adapter_metadata.get("enable_reasoning", False)

        # If enable_reasoning is not explicitly provided but reasoning_effort is present,
        # assume reasoning was enabled in a previous validation
        has_reasoning_effort = (
            "reasoning_effort" in adapter_metadata
            and adapter_metadata.get("reasoning_effort") is not None
        )
        if not enable_reasoning and has_reasoning_effort:
            enable_reasoning = True

        # Create a copy to avoid mutating the original metadata
        result_metadata = adapter_metadata.copy()

        if enable_reasoning:
            reasoning_effort = adapter_metadata.get("reasoning_effort", "medium")
            result_metadata["reasoning_effort"] = reasoning_effort

        # Create validation metadata excluding control fields
        exclude_fields = {"enable_reasoning"}
        if not enable_reasoning:
            exclude_fields.add("reasoning_effort")

        validation_metadata = {
            k: v for k, v in result_metadata.items() if k not in exclude_fields
        }

        validated = MistralLLMParameters(**validation_metadata).model_dump()

        # Clean up result based on reasoning state
        if not enable_reasoning and "reasoning_effort" in validated:
            validated.pop("reasoning_effort")
        elif enable_reasoning:
            validated["reasoning_effort"] = result_metadata.get(
                "reasoning_effort", "medium"
            )

        return validated

    @staticmethod
    def validate_model(adapter_metadata: dict[str, "Any"]) -> str:
        model = adapter_metadata.get("model", "")
        # Only add mistral/ prefix if the model doesn't already have it
        if model.startswith("mistral/"):
            return model
        else:
            return f"mistral/{model}"


class OllamaLLMParameters(BaseChatCompletionParameters):
    """See https://docs.litellm.ai/docs/providers/ollama."""

    api_base: str
    json_mode: bool | None = False  # Enable JSON mode for structured output

    @staticmethod
    def validate(adapter_metadata: dict[str, "Any"]) -> dict[str, "Any"]:
        adapter_metadata["model"] = OllamaLLMParameters.validate_model(adapter_metadata)
        adapter_metadata["api_base"] = adapter_metadata.get(
            "base_url", adapter_metadata.get("api_base", "")
        )

        # Handle JSON mode - convert to response_format
        result_metadata = adapter_metadata.copy()
        json_mode = result_metadata.pop("json_mode", False)

        validated = OllamaLLMParameters(**result_metadata).model_dump()

        # Re-insert response_format after model_dump() since
        # OllamaLLMParameters doesn't declare the field and Pydantic drops it.
        if json_mode:
            validated["response_format"] = {"type": "json_object"}

        return validated

    @staticmethod
    def validate_model(adapter_metadata: dict[str, "Any"]) -> str:
        model = adapter_metadata.get("model", "")
        # Only add ollama_chat/ prefix if the model doesn't already have it
        if model.startswith("ollama_chat/"):
            return model
        else:
            return f"ollama_chat/{model}"


class AzureAIFoundryLLMParameters(BaseChatCompletionParameters):
    """Azure AI Foundry LLM parameters.

    See https://docs.litellm.ai/docs/providers/azure_ai
    """

    api_key: str
    api_base: str

    @staticmethod
    def validate(adapter_metadata: dict[str, "Any"]) -> dict[str, "Any"]:
        adapter_metadata["model"] = AzureAIFoundryLLMParameters.validate_model(
            adapter_metadata
        )

        validated = AzureAIFoundryLLMParameters(**adapter_metadata).model_dump()
        return _strip_deprecated_sampling_params(validated)

    @staticmethod
    def validate_model(adapter_metadata: dict[str, "Any"]) -> str:
        model = adapter_metadata.get("model", "")
        # Only add azure_ai/ prefix if the model doesn't already have it
        if model.startswith("azure_ai/"):
            return model
        else:
            return f"azure_ai/{model}"


# Embedding Parameter Classes


def _force_provider_prefix(model: object, prefix: str) -> object:
    """``model`` routed through ``prefix`` when the destination guard enforces.

    Without a prefix LiteLLM picks the provider from the model name, so
    ``ollama/x`` on an OpenAI adapter would go to localhost:11434. Forcing the
    adapter's own provider closes that, but it also changes where a model
    named after another provider (``cohere/...``) goes, so it applies only in
    ``enforce``. ``report`` logs the models it would reroute; ``off`` leaves
    the name as it was. Idempotent for an already-prefixed name.
    """
    # A missing model is left for the pydantic model to reject.
    if not isinstance(model, str) or not model or model.startswith(prefix):
        return model
    mode = current_mode()
    if mode is Mode.ENFORCE:
        return f"{prefix}{model}"
    if mode is Mode.REPORT and _names_another_provider(model):
        logger.warning(
            "Destination guard would route embedding model %r through %s "
            "(report-only)",
            model,
            prefix,
        )
    return model


def _names_another_provider(model: str) -> bool:
    import litellm

    return model.split("/", 1)[0] in litellm.provider_list


def _keep_usage_model_name(
    validated: dict[str, "Any"], original_model: object
) -> dict[str, "Any"]:
    """Record usage and cost under the model name the user configured.

    The OpenAI, Vertex and Bedrock embedding validators force their LiteLLM
    provider prefix in enforce mode. ``Embedding`` records usage and looks up
    pricing under ``cost_model`` when set, else ``model``, so without this the
    same model would be reported under a new, prefixed name after the change.
    ``cost_model`` is popped before the call, so LiteLLM never sees it.
    """
    if isinstance(original_model, str) and original_model:
        validated["cost_model"] = original_model
    return validated


class OpenAIEmbeddingParameters(BaseEmbeddingParameters):
    """See https://docs.litellm.ai/docs/providers/openai."""

    api_key: str
    api_base: str | None = None
    embed_batch_size: int | None = 10
    dimensions: int | None = None  # For text-embedding-3-* models
    # Strict endpoints reject the null LiteLLM sends when this is unset.
    encoding_format: str | None = None

    @staticmethod
    def validate(adapter_metadata: dict[str, "Any"]) -> dict[str, "Any"]:
        original_model = adapter_metadata.get("model")
        adapter_metadata["model"] = OpenAIEmbeddingParameters.validate_model(
            adapter_metadata
        )

        validated = OpenAIEmbeddingParameters(**adapter_metadata).model_dump()
        return _keep_usage_model_name(validated, original_model)

    @staticmethod
    def validate_model(adapter_metadata: dict[str, "Any"]) -> str:
        return _force_provider_prefix(
            adapter_metadata.get("model"), _OPENAI_PROVIDER_PREFIX
        )


# custom_openai has no embedding support, so these route through LiteLLM's
# native nvidia_nim provider; its default api_base is pinned for the schema.
_NVIDIA_NIM_PROVIDER_PREFIX = "nvidia_nim/"


class NvidiaBuildEmbeddingParameters(OpenAIEmbeddingParameters):
    """OpenAI-compatible embeddings via NVIDIA's hosted endpoint (build.nvidia.com)."""

    # Overridable default endpoint.
    api_base: str = _NVIDIA_BUILD_API_BASE

    @staticmethod
    def validate(adapter_metadata: dict[str, "Any"]) -> dict[str, "Any"]:
        adapter_metadata = dict(adapter_metadata)
        # Endpoint stays overridable so a provider URL change needs no release.
        api_base = adapter_metadata.get("api_base")
        if not (isinstance(api_base, str) and api_base.strip()):
            adapter_metadata["api_base"] = _NVIDIA_BUILD_API_BASE
        # Strict endpoints reject the null LiteLLM sends; pin a real value.
        adapter_metadata.setdefault("encoding_format", "float")
        adapter_metadata["model"] = NvidiaBuildEmbeddingParameters.validate_model(
            adapter_metadata
        )
        return OpenAIEmbeddingParameters(**adapter_metadata).model_dump()

    @staticmethod
    def validate_model(adapter_metadata: dict[str, "Any"]) -> str:
        model = str(adapter_metadata.get("model", "")).strip()
        if not model:
            raise ValueError("model is required for the NVIDIA Build embedding adapter.")
        if model.startswith(_NVIDIA_NIM_PROVIDER_PREFIX):
            return model
        return f"{_NVIDIA_NIM_PROVIDER_PREFIX}{model}"


_ASSETFEED_API_BASE = "https://api.assetfeed.com/api/v1/models"


class AssetFeedEmbeddingParameters(OpenAIEmbeddingParameters):
    """OpenAI-format embeddings from the AssetFeed models API."""

    api_base: str = _ASSETFEED_API_BASE

    @staticmethod
    def validate(adapter_metadata: dict[str, "Any"]) -> dict[str, "Any"]:
        adapter_metadata = dict(adapter_metadata)
        api_base = adapter_metadata.get("api_base")
        if not (isinstance(api_base, str) and api_base.strip()):
            adapter_metadata["api_base"] = _ASSETFEED_API_BASE
        adapter_metadata.setdefault("encoding_format", "float")
        adapter_metadata["model"] = AssetFeedEmbeddingParameters.validate_model(
            adapter_metadata
        )
        result = OpenAIEmbeddingParameters(**adapter_metadata).model_dump()
        # LiteLLM rejects a top-level `dimensions` for models it does not know;
        # extra_body sends it in the request unchanged.
        dimensions = result.pop("dimensions", None)
        if dimensions is not None:
            result["extra_body"] = {"dimensions": dimensions}
        return result

    @staticmethod
    def validate_model(adapter_metadata: dict[str, "Any"]) -> str:
        model = str(adapter_metadata.get("model", "")).strip()
        if not model:
            raise ValueError("model is required for the AssetFeed embedding adapter.")
        if model.startswith(_OPENAI_PROVIDER_PREFIX):
            return model
        return f"{_OPENAI_PROVIDER_PREFIX}{model}"


class OpenAICompatibleEmbeddingParameters(OpenAIEmbeddingParameters):
    """Embeddings for any OpenAI-compatible server (vLLM, self-hosted, etc.).

    Routes through the `openai/` provider with a user-supplied `api_base`;
    cost stays unresolved since the endpoint is arbitrary.
    """

    # Some gateways are keyless; the endpoint is always required.
    api_key: str | None = None
    api_base: str

    @staticmethod
    def validate(adapter_metadata: dict[str, "Any"]) -> dict[str, "Any"]:
        adapter_metadata = dict(adapter_metadata)
        api_key = adapter_metadata.get("api_key")
        if not (isinstance(api_key, str) and api_key.strip()):
            adapter_metadata["api_key"] = _NO_AUTH_API_KEY
        # Strict endpoints reject the null LiteLLM sends; pin a real value.
        adapter_metadata.setdefault("encoding_format", "float")
        adapter_metadata["model"] = OpenAICompatibleEmbeddingParameters.validate_model(
            adapter_metadata
        )
        return OpenAICompatibleEmbeddingParameters(**adapter_metadata).model_dump()

    @staticmethod
    def validate_model(adapter_metadata: dict[str, "Any"]) -> str:
        model = str(adapter_metadata.get("model", "")).strip()
        if not model:
            raise ValueError(
                "model is required for the OpenAI Compatible embedding adapter."
            )
        if model.startswith(_OPENAI_PROVIDER_PREFIX):
            return model
        return f"{_OPENAI_PROVIDER_PREFIX}{model}"


class AzureOpenAIEmbeddingParameters(BaseEmbeddingParameters):
    """See https://docs.litellm.ai/docs/providers/azure."""

    api_key: str
    api_base: str
    api_version: str | None
    embed_batch_size: int | None = 5
    num_retries: int | None = 3
    dimensions: int | None = None  # For text-embedding-3-* models

    @staticmethod
    def validate(adapter_metadata: dict[str, "Any"]) -> dict[str, "Any"]:
        # Capture user-provided model name before deployment_name overwrites it
        original_model = adapter_metadata.get("model", "")

        adapter_metadata["model"] = AzureOpenAIEmbeddingParameters.validate_model(
            adapter_metadata
        )

        # Ensure we have the endpoint in the right format for Azure
        azure_endpoint = adapter_metadata.get("azure_endpoint", "")
        if azure_endpoint:
            adapter_metadata["api_base"] = azure_endpoint

        # Map num_retries to max_retries for consistency
        if "num_retries" in adapter_metadata and not adapter_metadata.get("max_retries"):
            adapter_metadata["max_retries"] = adapter_metadata["num_retries"]

        result = AzureOpenAIEmbeddingParameters(**adapter_metadata).model_dump()

        # Preserve actual model name for cost tracking (deployment_name is used
        # for LiteLLM routing but doesn't match pricing table entries)
        if original_model:
            cost_model = original_model
            if not cost_model.startswith("azure/"):
                cost_model = f"azure/{cost_model}"
            result["cost_model"] = cost_model

        return result

    @staticmethod
    def validate_model(adapter_metadata: dict[str, "Any"]) -> str:
        model = adapter_metadata.get(
            "deployment_name", ""
        )  # litellm expects model to be in the format of "azure/<deployment_name>"
        # Only add azure/ prefix if the model doesn't already have it
        if model.startswith("azure/"):
            formatted_model = model
        else:
            formatted_model = f"azure/{model}"
        del adapter_metadata["deployment_name"]
        return formatted_model


class VertexAIEmbeddingParameters(BaseEmbeddingParameters):
    """See https://docs.litellm.ai/docs/providers/vertex."""

    vertex_credentials: str
    vertex_project: str
    vertex_location: str | None = None
    embed_batch_size: int | None = 10
    embed_mode: str | None = "default"

    check_blank_credentials = staticmethod(VertexAILLMParameters.check_blank_credentials)

    @staticmethod
    def validate(adapter_metadata: dict[str, "Any"]) -> dict[str, "Any"]:
        # Make a copy so we don't modify the original
        metadata_copy = {**adapter_metadata}

        # Set model with proper prefix
        metadata_copy["model"] = VertexAIEmbeddingParameters.validate_model(metadata_copy)

        # Map user-facing fields to litellm's vertex_* parameter names
        VertexAILLMParameters._map_vertex_fields(metadata_copy)
        VertexAIEmbeddingParameters.check_blank_credentials(metadata_copy)

        validated = VertexAIEmbeddingParameters(**metadata_copy).model_dump()
        return _keep_usage_model_name(validated, adapter_metadata.get("model"))

    @staticmethod
    def validate_model(adapter_metadata: dict[str, "Any"]) -> str:
        # The Vertex LLM adapter forces its provider the same way.
        return _force_provider_prefix(adapter_metadata.get("model"), "vertex_ai/")


class AWSBedrockEmbeddingParameters(BaseEmbeddingParameters):
    """See https://docs.litellm.ai/docs/providers/bedrock."""

    # Region is still mandatory — credentials are the only fields that
    # may be absent (IAM Role / Instance Profile mode).
    aws_access_key_id: str | None = None
    aws_secret_access_key: str | None = None
    # AWS_BEARER_TOKEN_BEDROCK; resolver translates to LiteLLM's `api_key`.
    aws_bearer_token: str | None = None
    # Declared so it survives Pydantic re-validation if the kwargs ever round-
    # trip through validate() (parity with the LLM param class).
    api_key: str | None = None
    aws_region_name: str | None

    @staticmethod
    def validate(adapter_metadata: dict[str, "Any"]) -> dict[str, "Any"]:
        original_model = adapter_metadata.get("model")
        adapter_metadata["model"] = AWSBedrockEmbeddingParameters.validate_model(
            adapter_metadata
        )
        if "region_name" in adapter_metadata and not adapter_metadata.get(
            "aws_region_name"
        ):
            adapter_metadata["aws_region_name"] = adapter_metadata["region_name"]

        # `auth_type` is a UI-only selector; strip before LiteLLM kwargs.
        validation_metadata = {
            k: v for k, v in adapter_metadata.items() if k != "auth_type"
        }

        validated = AWSBedrockEmbeddingParameters(**validation_metadata).model_dump()

        # Apply Bedrock auth semantics: IAM Role drops keys, Access Keys
        # requires non-blank values, legacy (no auth_type) is lenient.
        resolved = _resolve_bedrock_aws_credentials(adapter_metadata, validated)
        return _keep_usage_model_name(resolved, original_model)

    @staticmethod
    def validate_model(adapter_metadata: dict[str, "Any"]) -> str:
        # The Bedrock LLM adapter forces its provider the same way.
        return _force_provider_prefix(adapter_metadata.get("model"), _BEDROCK_PREFIX)


class OllamaEmbeddingParameters(BaseEmbeddingParameters):
    """See https://docs.litellm.ai/docs/providers/ollama."""

    api_base: str
    embed_batch_size: int | None = 10

    @staticmethod
    def validate(adapter_metadata: dict[str, "Any"]) -> dict[str, "Any"]:
        adapter_metadata["model"] = OllamaEmbeddingParameters.validate_model(
            adapter_metadata
        )
        adapter_metadata["api_base"] = adapter_metadata.get(
            "base_url", adapter_metadata.get("api_base", "")
        )

        return OllamaEmbeddingParameters(**adapter_metadata).model_dump()

    @staticmethod
    def validate_model(adapter_metadata: dict[str, "Any"]) -> str:
        model = adapter_metadata.get("model_name", adapter_metadata.get("model", ""))
        if model.startswith("ollama/"):
            return model
        else:
            return f"ollama/{model}"


class GeminiEmbeddingParameters(BaseEmbeddingParameters):
    """See https://docs.litellm.ai/docs/providers/gemini."""

    api_key: str
    embed_batch_size: int | None = None

    @staticmethod
    def validate(adapter_metadata: dict[str, "Any"]) -> dict[str, "Any"]:
        metadata_copy = {**adapter_metadata}
        metadata_copy["model"] = GeminiEmbeddingParameters.validate_model(metadata_copy)

        return GeminiEmbeddingParameters(**metadata_copy).model_dump()

    @staticmethod
    def validate_model(adapter_metadata: dict[str, "Any"]) -> str:
        raw_model = adapter_metadata.get("model")
        model = raw_model.strip() if isinstance(raw_model, str) else ""
        if not model:
            raise ValueError(
                "The 'model' field is required for the Gemini embedding adapter. "
                "Example: 'gemini-embedding-001'"
            )
        if not model.startswith("gemini/"):
            model = f"gemini/{model}"
        return model


class MistralEmbeddingParameters(BaseEmbeddingParameters):
    """See https://docs.litellm.ai/docs/providers/mistral."""

    api_key: str
    embed_batch_size: int | None = None

    @staticmethod
    def validate(adapter_metadata: dict[str, "Any"]) -> dict[str, "Any"]:
        metadata_copy = {**adapter_metadata}
        metadata_copy["model"] = MistralEmbeddingParameters.validate_model(metadata_copy)

        return MistralEmbeddingParameters(**metadata_copy).model_dump()

    @staticmethod
    def validate_model(adapter_metadata: dict[str, "Any"]) -> str:
        raw_model = adapter_metadata.get("model")
        model = raw_model.strip() if isinstance(raw_model, str) else ""
        if not model:
            raise ValueError(
                "The 'model' field is required for the Mistral embedding adapter. "
                "Example: 'mistral-embed'"
            )
        if not model.startswith("mistral/"):
            model = f"mistral/{model}"
        return model
