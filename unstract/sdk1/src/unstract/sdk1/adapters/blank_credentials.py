"""Save-time check for a blank adapter key (UN-4757).

Some providers fall back to the pod's own identity when an adapter's key is
blank. Such an adapter class defines ``check_blank_credentials(metadata)``, which
raises ``ValueError`` on a blank, missing or non-text key, or on settings that
are not an object. The class's ``validate()`` calls it at run time; the backend
calls :func:`check_blank_credentials_by_id` when an adapter is saved, and when
an existing adapter changes to such a class without new settings, whatever the
destination guard's mode.
"""

from collections.abc import Callable, Mapping
from typing import Any


def check_blank_credentials_by_id(adapter_id: str, metadata: Mapping[str, Any]) -> None:
    """Apply the adapter class's blank-credentials check, if it has one.

    An id the registry does not know is left alone: the paths that use the
    adapter already fail it.

    Raises:
        ValueError: whatever the adapter class's check raises: the key is
            blank, missing or not text, or the settings are not an object.
    """
    check = _blank_credentials_check(adapter_id)
    if check is not None:
        check(metadata)


def has_blank_credentials_check(adapter_id: str) -> bool:
    """Whether the adapter class for ``adapter_id`` has a blank-key check.

    Lets a caller skip reading stored settings it would only pass to a check
    that does not exist.
    """
    return _blank_credentials_check(adapter_id) is not None


def _blank_credentials_check(adapter_id: str) -> Callable[[Any], None] | None:
    from unstract.sdk1.adapters.adapterkit import Adapterkit

    try:
        adapter_class = Adapterkit().get_adapter_class_by_adapter_id(adapter_id)
    except RuntimeError:  # what an unknown id raises; anything else propagates
        return None
    return getattr(adapter_class, "check_blank_credentials", None)
