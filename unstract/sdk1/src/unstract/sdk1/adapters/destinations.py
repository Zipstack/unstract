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

Platform-provided adapters: ``LLM`` and ``Embedding`` skip the check for a
``PUBLIC_*_CONFIG`` adapter, which the platform configures. Adapter objects
built by ``guarded_init`` do not know their instance id, so for them the guard
trusts the platform's endpoints by host and port instead (see
``unstract.core.network.destination``); the platform vector DB config names
its port.

Run-time checks pass no tenant, so the per-tenant DNS lookup cap applies only
on the save path. At run time only the overall cap applies; it is per process,
and a worker or tool process runs a handful of tasks at once.
"""

from __future__ import annotations

import copy
import functools
from collections.abc import Callable, Mapping
from typing import Any

from unstract.core.network.destination import (
    DestinationKind,
    DestinationRefusedError,
    guard_destinations,
)
from unstract.sdk1.exceptions import AdapterDestinationError

# LiteLLM keyword arguments a validated LLM or embedding config can carry a
# destination in, whatever the tenant-facing field was called: validate() maps
# azure_endpoint and Ollama's base_url to api_base, location to
# vertex_location and region_name to aws_region_name, and it also accepts those
# LiteLLM names directly. Checking validate()'s output covers every alias.
LITELLM_DESTINATIONS: Mapping[str, DestinationKind] = {
    "api_base": DestinationKind.URL,
    "base_url": DestinationKind.URL,
    "vertex_location": DestinationKind.HOST_FRAGMENT,
    "aws_region_name": DestinationKind.HOST_FRAGMENT,
}


def check_adapter_destinations(
    adapter_class: type,
    settings: Mapping[str, Any],
    *,
    declarations: Mapping[str, DestinationKind] | None = None,
    adapter_instance_id: str = "",
    tenant: str = "",
) -> None:
    """Apply the destination guard to an adapter's settings.

    ``declarations`` defaults to the class's ``DESTINATIONS``; pass
    :data:`LITELLM_DESTINATIONS` to check a validated LiteLLM config.

    Raises:
        AdapterDestinationError: in enforce mode, when a declared setting names
            a destination tenants may not point at.
    """
    from unstract.sdk1.platform import PlatformHelper

    if adapter_instance_id and PlatformHelper.is_public_adapter(adapter_instance_id):
        return
    if declarations is None:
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
        raise AdapterDestinationError(str(e), retryable=e.retryable) from e


def check_adapter_destinations_by_id(
    adapter_id: str, settings: Mapping[str, Any], *, tenant: str = ""
) -> None:
    """Look the adapter class up by its id, then check its settings.

    An id the registry does not know is left alone: the paths that use the
    adapter already fail it.
    """
    from unstract.sdk1.adapters.adapterkit import Adapterkit
    from unstract.sdk1.adapters.base1 import BaseAdapter

    try:
        adapter_class = Adapterkit().get_adapter_class_by_adapter_id(adapter_id)
    except RuntimeError:  # what an unknown id raises; anything else propagates
        return
    check_adapter_destinations(adapter_class, settings, tenant=tenant)
    if isinstance(adapter_class, type) and issubclass(adapter_class, BaseAdapter):
        # The LLM and embedding validators accept LiteLLM's own names for a
        # destination too, so check what would actually be sent.
        try:
            validated = adapter_class.validate(copy.deepcopy(dict(settings)))
        except Exception:
            return  # invalid metadata fails when the adapter is used
        check_adapter_destinations(
            adapter_class, validated, declarations=LITELLM_DESTINATIONS, tenant=tenant
        )


def destinations_unchanged(
    adapter_id: str, new: Mapping[str, Any], old: Mapping[str, Any]
) -> bool:
    """Whether an edit leaves every field the guard checks as it was.

    Compares only the adapter's declared destinations and LiteLLM's names for
    them: the edit form resubmits display-only fields (``context_window_size``,
    a blanked ``unstract_key``), so the whole metadata never compares equal.
    """
    from unstract.sdk1.adapters.adapterkit import Adapterkit

    try:
        adapter_class = Adapterkit().get_adapter_class_by_adapter_id(adapter_id)
    except RuntimeError:
        return False
    fields = set(getattr(adapter_class, "DESTINATIONS", None) or {})
    fields |= set(LITELLM_DESTINATIONS)
    return all(new.get(f) == old.get(f) for f in fields)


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
