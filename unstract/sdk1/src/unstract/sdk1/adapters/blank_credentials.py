"""Checks for a keyless Vertex AI call (UN-4757).

LiteLLM falls back to the pod's Google credentials when a Vertex AI call
carries no key. Two checks refuse a keyless call, whatever the destination
guard's mode. They do not judge a key that is present: a key naming a file on
the pod, or a credential type other than a service account key, is refused
only by the destination guard (``unstract.core.network.destination``).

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
when adapter settings are submitted, and on the stored settings when an
existing adapter changes type without new settings.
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
    """Apply both checks to adapter settings.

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
        # dict() inside the try: settings that are not an object are the
        # adapter's to refuse, not a crash here.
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

        # api_base too: LiteLLM routes an unprefixed model to a known
        # endpoint's provider, as the real call does.
        provider = litellm.get_llm_provider(
            model,
            custom_llm_provider=validated.get("custom_llm_provider"),
            api_base=validated.get("api_base"),
        )[1]
    except Exception:
        return  # a model LiteLLM cannot route fails on its own
    if provider not in _VERTEX_PROVIDERS:
        return
    credentials = validated.get("vertex_credentials")
    if not isinstance(credentials, str) or not credentials.strip():
        raise ValueError(VERTEX_ROUTE_REQUIRES_CREDENTIALS)


def _adapter_class(adapter_id: str) -> type | None:
    from unstract.sdk1.adapters.adapterkit import Adapterkit

    try:
        return Adapterkit().get_adapter_class_by_adapter_id(adapter_id)
    except RuntimeError:  # what an unknown id raises; anything else propagates
        return None
