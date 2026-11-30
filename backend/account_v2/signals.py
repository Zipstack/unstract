import logging
from typing import Any

from django.contrib.auth.signals import user_logged_in, user_logged_out
from django.db import transaction
from django.dispatch import receiver
from django.http import HttpRequest

from account_v2.session_tracking import SessionTracker

logger = logging.getLogger(__name__)


# Both receivers run inside sign-in and sign-out. Recording where a user is signed
# in must never be the reason either fails, so errors are logged and swallowed.


@receiver(user_logged_in)
def record_session_on_sign_in(
    sender: Any, request: HttpRequest | None, user: Any, **kwargs: Any
) -> None:
    if request is None or not hasattr(request, "session"):
        return
    try:
        SessionTracker.record_sign_in(request, user)
    except Exception:
        logger.warning(
            "Failed to record signed-in session of user %s", user.pk, exc_info=True
        )


@receiver(user_logged_out)
def forget_session_on_sign_out(
    sender: Any, request: HttpRequest | None, user: Any, **kwargs: Any
) -> None:
    if request is None or not hasattr(request, "session"):
        return
    session_key = request.session.session_key
    if session_key:
        # Registered apart from the bookkeeping below, so a failure to forget
        # the record never leaves the session's sockets connected. Runs after
        # the flush only inside a transaction: sign out through
        # `session_tracking.sign_out`, which provides one.
        try:
            SessionTracker.after_sign_out_on_commit(session_key)
        except Exception:
            logger.warning(
                "Failed to schedule socket cleanup for a signed-out session of user %s",
                getattr(user, "pk", None),
                exc_info=True,
            )
    try:
        with transaction.atomic():
            SessionTracker.forget(session_key)
    except Exception:
        logger.warning(
            "Failed to forget signed-out session of user %s",
            getattr(user, "pk", None),
            exc_info=True,
        )
