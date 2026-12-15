"""Fetch a submit's documents from presigned URLs.

Ported from the API-deployment endpoint (`api_v2.serializers`'s
`_validate_presigned_url` / `validate_presigned_urls` and
`api_v2.deployment_helper`'s `fetch_presigned_file` / `load_presigned_files`),
because a caller who already pushes documents to their own S3 bucket should
not have to download and re-upload them through a second request to use this
endpoint.

Every piece of hardening comes across: HTTPS only, `hostname` rather than
`netloc` (which strips userinfo and port before the host is matched), no
redirects followed, a connect
timeout, a per-read timeout AND a wall-clock deadline, the
`Content-Length` pre-check AND the running byte count, and the query string
stripped from every message and log line so a signature never reaches either.

Four things are deliberately NOT like `api_v2`'s copy:

* **The size limit is `AGENT_KV_MAX_FILE_SIZE_MB`**, this endpoint's existing
  §6.1 cap, not a second `API_DEPL_PRESIGNED_URL_MAX_FILE_SIZE_MB`. Two caps
  for "how big a document may be" would eventually disagree, and the caller
  would have no way to know which one refused them.
* **The body spills to a temporary file**, not to a `BytesIO`. `api_v2`'s
  `InMemoryUploadedFile` holds the whole document in the worker's heap; at 32
  documents times a 50 MB cap that is 1.6 GB per request, which is one
  request per worker away from an OOM. A `TemporaryUploadedFile` is what
  Django itself uses for large multipart uploads, and `_content_mime_type`
  already has a `temporary_file_path` fast path for exactly that type.
* **Only HTTP 200 is accepted.** `raise_for_status()` alone passes a 3xx
  through, and with redirects disabled the "document" is then the redirect
  page's body -- which would fail the MIME gate, but with a message about
  content type rather than about the redirect that actually happened.
* **`resolve=False` on the shared egress guard**, matching the webhook
  validator: DNS has no timeout and this runs on the request thread. The
  host allowlist is the real control here, and an `*.amazonaws.com` name
  cannot be an internal address literal.

The S3-only restriction is a PRODUCT limit, not a security floor. If it is
ever widened, keep the two independent predicates (`is_aws` and
`looks_like_s3`) rather than loosening the regex. Today every `looks_like_s3`
host also satisfies `is_aws`, so the conjunction is equivalent to
`looks_like_s3` alone -- which is exactly why the redundancy is worth keeping
rather than collapsing: widening either predicate must not silently widen the
other.
"""

import logging
import re
import time
from urllib.parse import urlparse

import requests
import urllib3
from django.conf import settings
from django.core.files.uploadedfile import TemporaryUploadedFile

from unstract.core.network.ssrf import webhook_url_refusal

logger = logging.getLogger(__name__)

#: Connect and read timeouts. A presigned GET that has not connected in 5
#: seconds is not going to, and a read that stalls for 30 is abandoned.
#:
#: These bound a STALL, not a TRICKLE: the read timeout is per-read, so every
#: read resets it and a server dripping bytes trips neither it nor the size
#: cap. `_DEADLINE_SECONDS` below is what bounds the whole fetch, and it is
#: checked per socket read for that reason -- see the loop in `fetch`.
_TIMEOUTS = (5, 30)

#: Wall-clock bound on one fetch, checked in the chunk loop.
#:
#: The slot is taken BEFORE the download by design, so the hold lasts the whole
#: fetch -- and without this it could last `SLOT_TTL_SECONDS` (6h). Five
#: trickling submits would hold an organisation's whole default ceiling, and
#: with `AGENT_KV_GLOBAL_CONCURRENT_LIMIT` set the same members sit in the
#: platform set, so one tenant could starve the others.
#:
#: 60s because the cap is 50 MiB: that needs under a second at any plausible
#: S3 throughput, so this refuses only a transfer that is already pathological.
#: Gunicorn does not cover it -- `--worker-class gthread` means `--timeout`
#: checks worker liveness, not a stalled thread.
_DEADLINE_SECONDS = 60

#: Ceiling on ALL presigned fetches in one submit, not just each one.
#:
#: `_DEADLINE_SECONDS` bounds a single fetch. Submit accepts up to
#: `MAX_FILES_PER_SUBMIT` presigned URLs and fetches them one after another in
#: the same request, so the per-fetch bound multiplies: 32 origins each
#: trickling just inside 60s hold one worker thread for ~32 minutes, against a
#: gunicorn worker count far below 32. Nothing above this layer bounds it --
#: the job rows are not yet saved, so no sweep sees them, and the slot is
#: already held per file.
#:
#: 180s is deliberately far below the per-fetch bound times the file cap: a
#: legitimate 32-file batch off S3 completes in seconds, so this is reached
#: only by origins that are slow or hostile.
_BATCH_DEADLINE_SECONDS = 180

#: Ceiling on one read, so the running size check can refuse a body that lies
#: about its `Content-Length` before much of it is on disk. A read may return
#: less, which is what keeps the deadline responsive.
_CHUNK_BYTES = 1024 * 1024

_S3_REGIONAL_HOST = re.compile(r"(^|.*\.)s3[.-]([a-z0-9-]+)\.amazonaws\.com$")


class PresignedFetchError(Exception):
    """A URL could not be turned into a document, with the reason to report.

    ``message`` never contains the query string, so a signed URL's credentials
    cannot reach a response body or a log line through it.
    """

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def sanitized(url: str) -> str:
    """``url`` with its query string removed, for logs and error messages.

    A presigned URL's entire credential IS the query string, so this removes
    what must never be echoed. It does NOT remove the object key, which is in
    the path and often carries the customer's filename -- so this is the right
    thing to put in an error the caller themselves reads, and the wrong thing
    to retain in a log line. Log the host instead.
    """
    try:
        return urlparse(url)._replace(query="").geturl()
    except ValueError:
        # Unparseable: say nothing rather than echo the raw string, which
        # would put the signature straight into the message this is here to
        # keep it out of.
        return "<unparseable url>"


def url_refusal(url: str) -> str | None:
    """Why ``url`` may not be fetched, or None when it may.

    Checked at SUBMIT, before anything is staged or slotted, so a malformed or
    disallowed URL is a 400 that costs nothing.
    """
    reason = webhook_url_refusal(url, allowed_schemes=("https",), resolve=False)
    if reason is not None:
        return f"must be an https URL on a public host ({reason})"
    # `hostname`, NOT `netloc`: it strips userinfo and port and lowercases,
    # so what is matched below is the host the request will actually go to.
    #
    # Userinfo precedes the `@`, so the host is always the TAIL of netloc: for
    # `https://s3.amazonaws.com@evil.com/x` the netloc is
    # `s3.amazonaws.com@evil.com`, which does not end in `.amazonaws.com`, so a
    # netloc-based `endswith` would refuse it too. The parser-disagreement check
    # in `webhook_url_refusal` above is what closes the userinfo/IDN family, as
    # an invariant rather than a blocklist.
    host = (urlparse(url).hostname or "").lower()
    is_aws = host.endswith(".amazonaws.com")
    looks_like_s3 = (
        host == "s3.amazonaws.com"
        or host.endswith(".s3.amazonaws.com")
        or _S3_REGIONAL_HOST.match(host) is not None
    )
    if not (is_aws and looks_like_s3):
        return (
            f"host '{host}' is not an S3 endpoint; only S3 presigned URLs are "
            "supported"
        )
    return None


def _filename(parsed) -> str:
    """The document's name, from the URL path.

    `validated_upload` derives the extension from this, so a path with no
    final segment lands on a name with no extension and is refused by the
    extension gate -- which is the honest outcome: nothing in the request says
    what kind of document it is.
    """
    return parsed.path.rsplit("/", 1)[-1] if parsed.path else "presigned-document"


def fetch(url: str, *, batch_deadline: float | None = None) -> TemporaryUploadedFile:
    """Download ``url`` into a temporary file and return it as an upload.

    The caller owns the returned file and must ``close()`` it, which is what
    deletes the temporary file -- nothing else will, because this one was not
    created by Django's upload handling and so is not in the request's
    cleanup.

    Bounded twice on purpose. `Content-Length` refuses an honestly-declared
    oversized body before a single chunk is read; the running count refuses
    one that declared nothing, or lied. Dropping either leaves a hole: a
    chunked response has no `Content-Length` at all.

    Raises:
        PresignedFetchError: the URL could not be fetched, or the body is over
            the §6.1 size cap.
    """
    parsed = urlparse(url)
    safe = sanitized(url)
    max_bytes = settings.AGENT_KV_MAX_FILE_SIZE_MB * 1024 * 1024
    too_large = (
        f"Document at {safe} exceeds the " f"{settings.AGENT_KV_MAX_FILE_SIZE_MB}MB limit"
    )

    # Started before the request, so connect time counts against it too, and
    # before the TemporaryUploadedFile below, so the refusal that follows does
    # not have to clean one up.
    started = time.monotonic()
    if batch_deadline is not None and started > batch_deadline:
        # Refuse BEFORE issuing the request, or the batch bound is not a
        # bound. `stream=True` defers only the body: the status line and headers
        # are read eagerly, under the 30s read timeout. Checking the budget only
        # inside the chunk loop therefore let every remaining file in the batch
        # pay a full connect + header round trip first, so a 32-URL submit
        # against an origin that accepts connections and then stalls held a
        # worker for 180 + 31 x 35 s (~21 min) rather than the 180 s this
        # constant promises.
        logger.warning(
            "agent-kv presigned fetch not attempted for host %s: the "
            "%ss budget for the whole submit was already spent",
            parsed.hostname or "?",
            _BATCH_DEADLINE_SECONDS,
        )
        raise PresignedFetchError(
            f"Fetching {safe} was not attempted: the "
            f"{_BATCH_DEADLINE_SECONDS}s budget for the whole submit "
            f"was already spent"
        )

    # Constructed only once the batch budget has admitted this file. Nothing
    # else deletes it: the `finally` below is the only closer, and it is reached
    # only from inside the `try`. Built above the refusal, each file a spent
    # batch refused left an on-disk temp file to garbage collection.
    upload = TemporaryUploadedFile(
        name=_filename(parsed),
        content_type="application/octet-stream",
        size=0,
        charset=None,
    )
    downloaded = 0
    delivered = False
    deadline = started + _DEADLINE_SECONDS
    if batch_deadline is not None:
        # Whichever bites first. The batch bound is absolute, so a late file in
        # a slow batch gets whatever is left of it rather than a fresh 60s.
        deadline = min(deadline, batch_deadline)
    try:
        with requests.get(
            url, stream=True, timeout=_TIMEOUTS, allow_redirects=False
        ) as resp:
            if resp.status_code != 200:
                # Not `raise_for_status()`: that passes a 3xx through, and with
                # redirects disabled the body would then be the redirect page,
                # refused later for its content type with a message that says
                # nothing about the redirect that actually happened.
                raise PresignedFetchError(
                    f"Fetching {safe} returned HTTP {resp.status_code}"
                )
            declared = resp.headers.get("Content-Length")
            if declared:
                try:
                    if int(declared) > max_bytes:
                        raise PresignedFetchError(too_large)
                except ValueError:
                    # A non-integer `Content-Length` says nothing; the running
                    # count below is the check that cannot be fooled.
                    pass
            # `read1` returns as soon as ANY bytes are available, where
            # `iter_content(chunk_size=N)` assembles a full N first. The
            # difference is the whole point: every socket read resets the
            # 30s read timeout, so a body trickled slower than one chunk
            # per deadline never completes a chunk and never reaches the
            # check below.
            while True:
                if time.monotonic() > deadline:
                    whole_batch = (
                        batch_deadline is not None and time.monotonic() > batch_deadline
                    )
                    # Logged, with the two numbers that distinguish a
                    # trickling origin from an expired signature: without this
                    # the only server-side record was the caller's generic
                    # "presigned fetch refused for job %s", which names
                    # neither the host nor the reason, and an operator paged
                    # with "acme's presigned submits are failing" could not
                    # tell the two apart. Host only -- `safe` keeps the object
                    # key, which is the customer's filename.
                    #
                    # BOTH numbers are measured, not reconstructed. Elapsed was
                    # `_DEADLINE_SECONDS + (now - deadline)`, which is the real
                    # elapsed time only when the per-fetch bound won: for a
                    # late file in a slow batch it reported ~60s for a fetch
                    # that had run microseconds, against a budget (60s) that
                    # was not the one exceeded (180s). An operator then read 32
                    # identical 60-second timeouts and concluded every origin
                    # was trickling, when one slow origin had spent the shared
                    # budget -- the one diagnosis this line exists to prevent.
                    logger.warning(
                        "agent-kv presigned fetch exceeded the %ss %s deadline "
                        "for host %s after %s bytes in %.1fs",
                        _BATCH_DEADLINE_SECONDS if whole_batch else _DEADLINE_SECONDS,
                        "whole-submit" if whole_batch else "per-fetch",
                        parsed.hostname or "?",
                        downloaded,
                        time.monotonic() - started,
                    )
                    raise PresignedFetchError(
                        f"Fetching {safe} exceeded the "
                        f"{_BATCH_DEADLINE_SECONDS}s budget for the whole submit"
                        if whole_batch
                        else f"Fetching {safe} exceeded {_DEADLINE_SECONDS}s"
                    )
                # `decode_content=True` because requests does the decoding in
                # `iter_content`, not on the raw response -- without it a
                # gzipped body would be written compressed and then fail the
                # MIME check.
                chunk = resp.raw.read1(_CHUNK_BYTES, decode_content=True)
                if not chunk:
                    break
                downloaded += len(chunk)
                if downloaded > max_bytes:
                    raise PresignedFetchError(too_large)
                upload.write(chunk)
        upload.size = downloaded
        upload.seek(0)
        # Host, not the full path. `sanitized()` strips the QUERY -- which is
        # where a presigned URL's credential lives -- but the object KEY is in
        # the path, and an object key routinely carries the customer's own
        # filename. That belongs in an error a caller reads, not in a
        # success-path log line retained for every fetch.
        logger.info(
            "agent-kv fetched %s bytes from %s", downloaded, parsed.hostname or "?"
        )
        delivered = True
        return upload
    except (requests.Timeout, urllib3.exceptions.ReadTimeoutError) as exc:
        # Logged HERE, not below: `requests.Timeout` subclasses
        # `RequestException`, so this branch is taken first and never reached
        # the warning in the generic handler.
        logger.warning(
            "agent-kv presigned fetch timed out for host %s after %s bytes: %s",
            parsed.hostname or "?",
            downloaded,
            type(exc).__name__,
        )
        # urllib3's own timeout is here, not below, because reading `resp.raw`
        # bypasses the translation `iter_content` used to do: `requests` wraps
        # urllib3's body-phase errors only on ITS iterator, so a mid-body stall
        # on the raw stream raises `urllib3.exceptions.ReadTimeoutError`, which
        # is NOT a `requests.RequestException` (verified: `issubclass` is False
        # for ReadTimeoutError, ProtocolError and DecodeError alike). Without
        # this the stall escaped `fetch()` entirely and the caller was told
        # "Job could not be accepted" instead of that the fetch timed out.
        # `from None`, NOT `from exc`. `middleware/exception.py` logs
        # `traceback.format_exc()` at ERROR on a path not gated on DEBUG, and
        # that renders `__cause__`: for a ConnectTimeout/ConnectionError,
        # urllib3's own text embeds `Max retries exceeded with url:
        # /<key>?X-Amz-Signature=...`, so chaining put the customer's complete
        # live presigned URL -- the bearer credential itself -- into our logs.
        # No attacker needed: any customer whose S3 endpoint hiccups writes
        # their own signature there. The host-only WARNING above already
        # carries the diagnostic, which is the whole reason this file
        # describes failures by exception CLASS rather than by `str(exc)`;
        # chaining the exception re-attached the text that discipline exists
        # to keep out.
        raise PresignedFetchError(f"Fetching {safe} timed out") from None
    except (requests.RequestException, urllib3.exceptions.HTTPError) as exc:
        # The exception's own text can quote the request URL, signature and
        # all, so the reason is described by class rather than by `str(exc)`.
        # Host, not `safe`: `sanitized()` strips the query but keeps the object
        # key, which carries the customer's filename. The caller-facing error
        # below may name it -- that key is theirs -- but the log may not.
        logger.warning(
            "agent-kv presigned fetch failed for host %s: %s",
            parsed.hostname or "?",
            type(exc).__name__,
        )
        # `from None` for the reason given at the timeout raise above: the
        # chained cause reaches a log line that renders it, signature and all.
        raise PresignedFetchError(
            f"Fetching {safe} failed: {type(exc).__name__}"
        ) from None
    finally:
        # Nothing else will delete the temporary file: this one was not made
        # by Django's upload handling, so it is not in the request's cleanup.
        # Once it is returned the caller owns it and closes it instead.
        if not delivered:
            upload.close()
