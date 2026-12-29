"""Destination guard for connector settings.

Every connector class declares, in ``DESTINATIONS``, which of its settings name
a host it connects to and in what form; ``unstract.core.network.destination``
decides whether that host may be dialled. ``UnstractConnector`` runs the check
before every concrete connector's ``__init__`` (see ``guarded_init``), so it
applies however a connector is built: the backend's save and test paths, the
workers, and any connector that connects inside its constructor (SFTP).

Fields that look like destinations but are not dialled are listed, with the
reason, in ``NON_DESTINATION_FIELDS``. A test fails when a connector's JSON
schema has a destination-like field in neither, so a new field cannot slip
past the guard unnoticed.
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

from unstract.connectors.exceptions import DestinationNotAllowedError
from unstract.core.network.destination import (
    DestinationRefusedError,
    guard_destinations,
)

if TYPE_CHECKING:
    from unstract.connectors.base import UnstractConnector


def check_connector_destinations(
    connector_class: type[UnstractConnector],
    settings: Mapping[str, Any],
    *,
    tenant: str = "",
    context: Mapping[str, Any] | None = None,
) -> None:
    """Apply the destination guard to a connector's settings.

    Raises:
        DestinationNotAllowedError: when a declared setting names a link-local
            or metadata destination or, in enforce mode, any other destination
            tenants may not point at.
    """
    try:
        guard_destinations(
            settings,
            connector_class.DESTINATIONS,
            subject=f"connector {connector_class.get_id()}",
            tenant=tenant,
            context=context,
        )
    except DestinationRefusedError as e:
        raise DestinationNotAllowedError(str(e), retryable=e.retryable) from e


def guarded_init(init: Callable[..., None]) -> Callable[..., None]:
    """Wrap a connector ``__init__`` so its settings are checked first.

    The settings are the first positional argument or ``settings=``. Only the
    outermost ``__init__`` checks: intermediate classes are called through
    ``super().__init__(name)``, and the instance is marked once checked.
    """

    @functools.wraps(init)
    def wrapper(self: UnstractConnector, *args: Any, **kwargs: Any) -> None:
        if not getattr(self, "_destinations_checked", False):
            settings = kwargs.get("settings", args[0] if args else None)
            if isinstance(settings, Mapping):
                self._destinations_checked = True
                check_connector_destinations(type(self), settings)
        init(self, *args, **kwargs)

    return wrapper
