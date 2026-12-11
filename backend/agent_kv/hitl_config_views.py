"""The settings surface behind the Agent-KV keys screen.

One endpoint shape, two scopes: `.../keys/{id}/hitl-config/` is that key's
configuration and `.../hitl-config/` is the organisation default every key
without one inherits. The same serializer and the same semantics, so the
screen renders one form either way.

A GET that finds no row returns the empty configuration rather than a 404:
"this key has no configuration" is the normal state, not an error, and a
screen that has to treat 404 as a success case will eventually treat a real
404 as one too.
"""

import logging

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from utils.user_context import UserContext

from agent_kv.hitl_config_serializers import AgentKVHitlConfigSerializer
from agent_kv.models import AgentKVHitlConfig, AgentKVJob, AgentKVKey, JobStatus
from agent_kv.permissions import IsOrganizationAdmin
from agent_kv.storage import read_result

logger = logging.getLogger(__name__)


class AgentKVHitlConfigView(APIView):
    """Read, write or clear one scope's configuration.

    Admin-only, matching key management itself (`AgentKVKeyViewSet`): review
    routing decides what a human sees, so it belongs to whoever may mint the
    keys rather than to anyone holding one.
    """

    permission_classes = [IsAuthenticated, IsOrganizationAdmin]

    def _scope(self, key_id):
        """The key this request is about, or None for the organisation default.

        The key is fetched inside the current organisation. Without that scope
        an administrator of one organisation could address another's key by
        id and read or rewrite how its documents are reviewed.
        """
        if key_id is None:
            return None
        organization = UserContext.get_organization()
        try:
            return AgentKVKey.objects.get(id=key_id, organization=organization)
        except AgentKVKey.DoesNotExist:
            # A 404, not the 500 an uncaught `DoesNotExist` gives: it is
            # neither an `APIException` nor `Http404`, and nothing in the
            # exception handler chain converts it. A stale settings modal on
            # a deleted key is a routine click, and `AgentKVKeyViewSet` beside
            # this already answers 404 for the same id because it goes through
            # `get_object()`.
            #
            # Deliberately the same answer for "no such key" and "another
            # organisation's key", so this is not an existence oracle.
            raise NotFound("No such SuperExtract API key") from None

    def _row(self, key):
        organization = UserContext.get_organization()
        return AgentKVHitlConfig.objects.filter(
            organization=organization, key=key
        ).first()

    def get(self, request, pk=None):
        row = self._row(self._scope(pk))
        if row is None:
            return Response(
                {
                    "hitl_queue_name": "",
                    "hitl_rules": None,
                    "sync_with": AgentKVHitlConfig.SYNC_WITH_QUEUE,
                    "ttl_hours": None,
                }
            )
        return Response(AgentKVHitlConfigSerializer(row).data)

    def put(self, request, pk=None):
        key = self._scope(pk)
        try:
            # A SAVEPOINT, not a bare `try`. Under `DJANGO_ATOMIC_REQUESTS`
            # the view already runs inside a transaction and a failed
            # statement poisons it, so the re-read below would raise
            # `TransactionManagementError` rather than answer.
            with transaction.atomic():
                return self._write(request, key, self._row(key))
        except IntegrityError:
            # Two first-time writes to one scope: both read no row, both
            # INSERT, and the unique constraints exist so that exactly one
            # survives. The loser was saving valid settings -- a 500 is the
            # wrong answer to a double-click. Re-read and write again, now as
            # an UPDATE of the row the winner created.
            row = self._row(key)
            if row is None:
                # Not the race, then: some other constraint. Swallowing it
                # would report success for a write that did not happen.
                raise
            return self._write(request, key, row)

    def _write(self, request, key, row):
        """Validate and save one scope, creating the row or updating it.

        `scope_key` is what lets `validate()` see the organisation default
        standing behind a key's row, so a row carrying only rules is accepted
        when the default supplies a queue. Without it that whole path is dead
        and every rules-only key row is a 400 -- which is the arrangement this
        feature advertises as its main one.

        `None` for the organisation default itself, which has nothing above it
        to inherit from.
        """
        serializer = AgentKVHitlConfigSerializer(
            row, data=request.data, context={"scope_key": key}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save(
            organization=UserContext.get_organization(),
            key=key,
            modified_by=request.user,
            **({} if row else {"created_by": request.user}),
        )
        return Response(serializer.data)

    def delete(self, request, pk=None):
        """Clear this scope, so it inherits again.

        Deleting a KEY's row makes it fall back to the organisation default.
        Deleting the default leaves each key with whatever its own row says
        -- the rows survive; they lose only what they were inheriting. A key
        row carrying rules and no queue of its own then resolves to no queue,
        and `resolve()` drops its rules with a warning rather than failing
        the request, so review goes quiet for that key. Not validated here,
        deliberately: refusing a delete because of a row in another scope
        would leave an administrator unable to clean up.

        Both are a 204 whether or not a row existed -- the caller asked for
        "no configuration here" and that is the state afterwards either way.
        """
        row = self._row(self._scope(pk))
        if row is not None:
            row.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class AgentKVHitlFieldsView(APIView):
    """Key names a rule can address, taken from what this key last extracted.

    **Why this exists.** The review app's rules screen fills its field list
    from the workflow's Prompt Studio tool, and an Agent-KV key has no tool --
    its key schema arrives on each request and is not stored. That is why the
    field dropdown on the existing API rules screen is empty, and a rule you
    cannot name a field in is a rule you cannot write.

    The key's own most recent completed extraction is the closest thing to a
    schema it has. It is a suggestion, not a constraint: the screen also takes
    a typed field name, because a key that has never run has nothing here and
    because a later job may extract keys this one did not.
    """

    permission_classes = [IsAuthenticated, IsOrganizationAdmin]

    def get(self, request, pk=None):
        organization = UserContext.get_organization()
        # Scoped to the organisation for the same reason the config views are:
        # a bare id lookup would let one organisation's administrator read
        # another's extracted key names.
        # `files_purged` and `expires_at` are applied here for the same reason
        # every other reader of this blob applies them: a job can be COMPLETED
        # with a non-empty `result_ref` and have had its result deleted
        # underneath it, either by a caller's DELETE or by the TTL sweep. The
        # row's own fields are the only thing that records that -- the ref
        # cannot be inspected to find out, which `AgentKVJob`'s own field
        # comments state. Without these, the newest job is routinely one whose
        # result is gone, and the screen shows an empty field list while an
        # older readable job sits right behind it.
        job = (
            AgentKVJob.objects.filter(
                api_key__id=pk,
                organization=organization,
                status=JobStatus.COMPLETED,
                files_purged=False,
            )
            .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now()))
            .exclude(result_ref="")
            .order_by("-completed_at")
            .first()
        )
        if job is None:
            return Response({"fields": [], "source": None})
        try:
            result = read_result(job.result_ref)
        except Exception:
            # A purged or unreadable result is the normal end state for an old
            # job, not an error worth failing the screen over -- the field list
            # is a convenience and the screen still takes typed names.
            logger.info(
                "agent-kv: no readable result for job %s; no field suggestions",
                job.id,
            )
            return Response({"fields": [], "source": None})

        entries = (result or {}).get("keys")
        fields = sorted(
            {
                entry["key_path"]
                for entry in entries
                if isinstance(entry, dict) and entry.get("key_path")
            }
            if isinstance(entries, list)
            else set()
        )
        return Response({"fields": fields, "source": str(job.id)})
