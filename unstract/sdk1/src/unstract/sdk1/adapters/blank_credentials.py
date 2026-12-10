"""Save-time check for a blank adapter key (UN-4757).

Some providers fall back to the pod's own identity when an adapter's key is
blank. Such an adapter class defines ``check_blank_credentials(metadata)``, which
raises ``ValueError`` on a blank or missing key. The class's ``validate()``
calls it at run time; the backend calls :func:`check_blank_credentials_by_id`
when an adapter is saved, whatever the destination guard's mode.
"""

from collections.abc import Mapping
from typing import Any


def check_blank_credentials_by_id(adapter_id: str, metadata: Mapping[str, Any]) -> None:
    """Apply the adapter class's blank-credentials check, if it has one.

    An id the registry does not know is left alone: the paths that use the
    adapter already fail it.

    Raises:
        ValueError: the adapter's key is blank or missing.
    """
    from unstract.sdk1.adapters.adapterkit import Adapterkit

    try:
        adapter_class = Adapterkit().get_adapter_class_by_adapter_id(adapter_id)
    except RuntimeError:  # what an unknown id raises; anything else propagates
        return
    check = getattr(adapter_class, "check_blank_credentials", None)
    if check is not None:
        check(metadata)
