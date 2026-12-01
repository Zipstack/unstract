"""Destination guard for adapter settings (UN-4686).

Every adapter class declares, in ``DESTINATIONS``, which of its settings name a
host it connects to and in what form; ``unstract.core.network.destination``
decides whether that host may be dialled. Fields that look like destinations
but are not dialled are listed, with the reason, in ``NON_DESTINATION_FIELDS``.
A test fails when an adapter's JSON schema has a destination-like field in
neither.

Where the check runs:

- Vector DB, text extraction and OCR adapters are objects built from their
  settings, and some connect in the constructor (Qdrant). ``Adapter`` checks
  the settings before every concrete ``__init__`` (``guarded_init``).
- LLM and embedding adapters are never instantiated; ``LLM`` and ``Embedding``
  call :func:`check_adapter_destinations` once the config is resolved and
  before anything is sent.
- The backend calls :func:`check_adapter_destinations_by_id` when an adapter is
  saved. The test path builds the same objects, so it is covered by the above.

Platform-provided adapters (``PUBLIC_*_CONFIG``) are configured by the platform,
not a tenant, and are not checked.
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Mapping
from typing import Any

from unstract.core.network.destination import (
    DestinationRefusedError,
    guard_destinations,
)
from unstract.sdk1.exceptions import AdapterDestinationError


def check_adapter_destinations(
    adapter_class: type,
    settings: Mapping[str, Any],
    *,
    adapter_instance_id: str = "",
    tenant: str = "",
) -> None:
    """Apply the destination guard to an adapter's settings.

    Raises:
        AdapterDestinationError: in enforce mode, when a declared setting names
            a destination tenants may not point at.
    """
    from unstract.sdk1.platform import PlatformHelper

    if adapter_instance_id and PlatformHelper.is_public_adapter(adapter_instance_id):
        return
    declarations = getattr(adapter_class, "DESTINATIONS", None) or {}
    context = {"adapter_instance_id": adapter_instance_id} if adapter_instance_id else {}
    try:
        guard_destinations(
            settings,
            declarations,
            subject=f"adapter {adapter_class.get_id()}",
            tenant=tenant,
            context=context,
        )
    except DestinationRefusedError as e:
        raise AdapterDestinationError(str(e)) from e


def check_adapter_destinations_by_id(
    adapter_id: str, settings: Mapping[str, Any], *, tenant: str = ""
) -> None:
    """Look the adapter class up by its id, then check its settings.

    An id the registry does not know is left alone: the paths that use the
    adapter already fail it.
    """
    from unstract.sdk1.adapters.adapterkit import Adapterkit

    try:
        adapter_class = Adapterkit().get_adapter_class_by_adapter_id(adapter_id)
    except Exception:
        return
    check_adapter_destinations(adapter_class, settings, tenant=tenant)


def guarded_init(init: Callable[..., None]) -> Callable[..., None]:
    """Wrap an adapter ``__init__`` so its settings are checked first.

    The settings are the first positional argument or ``settings=``. Only the
    outermost ``__init__`` checks: base classes are reached through
    ``super().__init__(name, ...)``, and the instance is marked once checked.
    """

    @functools.wraps(init)
    def wrapper(self: object, *args: object, **kwargs: object) -> None:
        if not getattr(self, "_destinations_checked", False):
            settings = kwargs.get("settings", args[0] if args else None)
            if isinstance(settings, Mapping):
                self._destinations_checked = True
                check_adapter_destinations(type(self), settings)
        init(self, *args, **kwargs)

    return wrapper
