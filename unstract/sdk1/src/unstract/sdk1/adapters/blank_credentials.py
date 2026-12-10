"""Checks for a call that would run on the pod's own identity (UN-4757).

LiteLLM falls back to the pod's Google credentials when a Vertex AI call
carries no key. Two checks refuse that, whatever the destination guard's mode:

- An adapter class whose own key can be blank defines
  ``check_blank_credentials(metadata)``, which raises ``ValueError`` on a
  blank, missing or non-text key, or on settings that are not an object. The
  class's ``validate()`` calls it at run time.
- :func:`check_vertex_route` refuses a validated config that LiteLLM will
  route to Vertex AI without a key, whichever adapter produced it: an
  embedding adapter whose model names a Vertex model is routed there when the
  guard is not enforcing its own provider prefix. ``LLM`` and ``Embedding``
  call it at run time.

The backend calls :func:`check_blank_credentials_by_id`, which applies both,
when adapter settings are submitted, and when an existing adapter changes to a
class with a ``check_blank_credentials`` without new settings.
"""

import copy
from collections.abc import Mapping
from typing import Any

# LiteLLM's providers that authenticate with Google credentials.
_VERTEX_PROVIDERS = frozenset({"vertex_ai", "vertex_ai_beta"})

VERTEX_ROUTE_REQUIRES_CREDENTIALS = (
    "This model is served by Vertex AI, which needs a service account key. "
    "Use the Vertex AI adapter and paste the key."
)


def check_blank_credentials_by_id(adapter_id: str, metadata: object) -> None:
    """Apply both checks to submitted adapter settings.

    An id the registry does not know is left alone: the paths that use the
    adapter already fail it. Settings the adapter's ``validate()`` rejects are
    left for that to refuse when the adapter is used.

    Raises:
        ValueError: whatever the adapter class's check raises (the key is
            blank, missing or not text, or the settings are not an object),
            or the validated settings route to Vertex AI without a key.
    """
    adapter_class = _adapter_class(adapter_id)
    if adapter_class is None:
        return
    check = getattr(adapter_class, "check_blank_credentials", None)
    if check is not None:
        check(metadata)
    validate = getattr(adapter_class, "validate", None)
    if validate is None:
        return
    try:
        validated = validate(copy.deepcopy(dict(metadata)))
    except Exception:
        return  # invalid settings fail when the adapter is used
    check_vertex_route(validated)


def check_vertex_route(validated: Mapping[str, Any]) -> None:
    """Refuse a validated config LiteLLM will send to Vertex AI with no key.

    Raises:
        ValueError: the model routes to a Vertex AI provider and
            ``vertex_credentials`` is blank or missing.
    """
    model = validated.get("model")
    if not isinstance(model, str) or not model:
        return
    try:
        import litellm

        provider = litellm.get_llm_provider(
            model, custom_llm_provider=validated.get("custom_llm_provider")
        )[1]
    except Exception:
        return  # a model LiteLLM cannot route fails on its own
    if provider not in _VERTEX_PROVIDERS:
        return
    credentials = validated.get("vertex_credentials")
    if not isinstance(credentials, str) or not credentials.strip():
        raise ValueError(VERTEX_ROUTE_REQUIRES_CREDENTIALS)


def has_blank_credentials_check(adapter_id: str) -> bool:
    """Whether the adapter class for ``adapter_id`` has a blank-key check.

    Lets a caller skip reading stored settings it would only pass to a check
    that does not exist.
    """
    adapter_class = _adapter_class(adapter_id)
    return getattr(adapter_class, "check_blank_credentials", None) is not None


def _adapter_class(adapter_id: str) -> type | None:
    from unstract.sdk1.adapters.adapterkit import Adapterkit

    try:
        return Adapterkit().get_adapter_class_by_adapter_id(adapter_id)
    except RuntimeError:  # what an unknown id raises; anything else propagates
        return None
