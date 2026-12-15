"""Which webhook a job's notifications go to, and the headers they carry.

Two sources, request first:

1. `webhook_url` from the submit request, stored on the job. Sent without
   authorization, always: the key's credential belongs to the URL an
   administrator saved it with, and anyone holding the API key can name a
   different URL in a request.
2. The submitting key's `AgentKVWebhookConfig`, sent with its authorization.

The credential never leaves the backend in a queue message. A message names
only the job, and the worker asks for the headers when it is about to send.
"""

from typing import NamedTuple

from agent_kv.models import AgentKVWebhookConfig
from unstract.core.notification_utils import build_webhook_headers

SOURCE_REQUEST = "request"
#: The worker must fetch the headers for this source before sending
#: (`ide_callback.agent_kv_tasks._resolve_target`).
SOURCE_KEY = "key"

#: The one entry of `AgentKVWebhookConfig.authorization_secret`.
SECRET_FIELD = "authorization_key"


class Webhook(NamedTuple):
    url: str
    source: str


NO_WEBHOOK = Webhook("", SOURCE_REQUEST)


def _config(job):
    """The job's key's setting, as a queryset of at most one row."""
    return AgentKVWebhookConfig.objects.filter(
        key_id=job.api_key_id, organization_id=job.organization_id
    )


def webhook_for(job) -> Webhook:
    """Where ``job``'s notifications go. ``url`` is empty when nowhere.

    Never a child of a multi-extractor job. A child carries its parent's
    ``api_key``, so without this check it would pick up the key's setting and
    notify about an id the caller has never seen.
    """
    if job.parent_id:
        return NO_WEBHOOK
    if job.webhook_url:
        return Webhook(job.webhook_url, SOURCE_REQUEST)
    if not job.api_key_id:
        return NO_WEBHOOK
    url = _config(job).values_list("url", flat=True).first()
    return Webhook(url, SOURCE_KEY) if url else NO_WEBHOOK


def delivery_target(job) -> tuple[str, dict[str, str]]:
    """The URL and headers to send ``job``'s notification with, right now.

    The only place the credential is decrypted.
    """
    url, source = webhook_for(job)
    if source != SOURCE_KEY:
        return url, {}
    config = _config(job).first()
    if config is None:
        return "", {}
    return config.url, build_webhook_headers(
        authorization_type=config.authorization_type,
        authorization_key=(config.authorization_secret or {}).get(SECRET_FIELD),
        authorization_header=config.authorization_header,
    )
