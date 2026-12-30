"""Which model runs each role of a `kv` job: the caller's own, or Unstract's.

A `kv` job runs four roles: `llm`, `lite_llm`, `ink_llm` and `x2text`. Where
platform models are enabled, a caller may name none, some or all of the roles
they care about and the rest run on Unstract's models. Where they are not
(on-prem, regions without them), the caller names the three public roles as
before and only the internal `ink_llm` role is filled in.

The ids this module hands out (`platform:<role>`) travel in the same
`adapter_instance_id` slot as a customer's adapter id, so usage rows are
tagged without a schema change. `ink_llm` is internal: callers cannot send it.
"""

import logging
from collections.abc import Mapping

from rest_framework import serializers

from unstract.sdk1.constants import PlatformModelIds

logger = logging.getLogger(__name__)

#: The roles a caller may name. `ink_llm` is derived, never accepted.
CALLER_ROLES = ("llm", "lite_llm", "x2text")

_PLATFORM_IDS = frozenset(f"{PlatformModelIds.PREFIX}{r}" for r in PlatformModelIds.ROLES)


def _platform_id(role: str) -> str:
    return f"{PlatformModelIds.PREFIX}{role}"


def is_platform_id(value: object) -> bool:
    """True only for the four platform ids, never for a lookalike."""
    return isinstance(value, str) and value in _PLATFORM_IDS


def resolve_kv_adapters(
    requested: Mapping[str, str],
    *,
    platform_enabled: bool,
    caller_ocr_allowed: bool = True,
) -> dict[str, str]:
    """The full role map a `kv` job runs on.

    `requested` is the caller's own adapters (shape-checked already). The result
    always holds exactly the four roles. A caller's own `llm` moves every LLM
    role off platform models, so none of that job's LLM calls is on Unstract's
    keys.

    Where platform models are enabled and `caller_ocr_allowed` is false, the OCR
    is always the service's own: any `x2text` the caller names is refused. The
    flag has no effect where platform models are off.

    Raises:
        serializers.ValidationError: `{"adapters": ...}` when the request
            cannot be completed under the current setting.
    """
    llm = requested.get("llm")
    lite_llm = requested.get("lite_llm")
    x2text = requested.get("x2text")

    if not platform_enabled:
        missing = [r for r in CALLER_ROLES if not requested.get(r)]
        if missing:
            raise serializers.ValidationError(
                {"adapters": f"missing adapters: {', '.join(missing)}"}
            )
        return {"llm": llm, "lite_llm": lite_llm, "ink_llm": llm, "x2text": x2text}

    if lite_llm and not llm:
        raise serializers.ValidationError({"adapters": "lite_llm needs llm"})
    if x2text and not caller_ocr_allowed:
        raise serializers.ValidationError(
            {
                "adapters": "x2text: OCR is provided by this service; "
                "do not send an x2text adapter"
            }
        )
    return {
        "llm": llm or _platform_id("llm"),
        "lite_llm": lite_llm or llm or _platform_id("lite_llm"),
        "ink_llm": llm or _platform_id("ink_llm"),
        "x2text": x2text or _platform_id("x2text"),
    }


def echo_adapters(
    adapters: Mapping[str, str], labels: Mapping[str, str]
) -> dict[str, str]:
    """The adapters as shown to a caller: platform ids become display labels.

    A platform id for role R reads `labels[R]` or, with no label configured,
    just `platform`. A caller's own id is returned unchanged.
    """
    return {
        role: (labels.get(role, "platform") if is_platform_id(value) else value)
        for role, value in adapters.items()
    }
