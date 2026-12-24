"""Serializers for the session-authenticated ``agent-kv/jobs/`` routes.

Separate from ``serializers.py``, whose docstring scopes it to key management
and whose whole design is about not leaking plaintext keys.

**These shapes are not the public API's.** ``GET /api/v1/agentic-extract/{id}``
returns the spec'd status document (``job_id``, namespaced ``extractors``) and
``.../logs`` returns ``{job_id, status, logs, next_after}``. Both are a
documented wire format with external consumers. What the Logs screen needs is a
flat row per job and a DRF page of log lines, so these serializers are their own
thing and the public contract is left alone.

``api_key`` is rendered as its **name** only. The list backs a table showing
every job in the organization, which is exactly the setting the key serializers
refuse to put plaintext keys into.
"""

from rest_framework import serializers

from agent_kv.models import AgentKVJob, AgentKVJobLog


class AgentKVJobListSerializer(serializers.ModelSerializer):
    """One row of the Agentic Extraction tab on the Logs screen."""

    api_key_name = serializers.CharField(source="api_key.name", read_only=True)
    execution_time = serializers.SerializerMethodField()

    class Meta:
        model = AgentKVJob
        fields = [
            "id",
            "created_at",
            "status",
            "stage",
            "extractor",
            "pages_total",
            "dispatched_at",
            "completed_at",
            "error",
            "api_key_name",
            "execution_time",
            "tags",
        ]

    def get_execution_time(self, job) -> float | None:
        """Wall-clock seconds from dispatch to terminal state, or None.

        Measured from ``dispatched_at`` rather than ``created_at`` so a job that
        sat in the queue behind the concurrency limit is not reported as having
        run for the time it spent waiting.

        None while either end is missing -- a job that has not been dispatched,
        or one still running. A still-running job deliberately gets no partial
        figure: the column is sortable, and a live-ticking value in a sortable
        column reorders the table under the reader on every refresh.
        """
        if job.dispatched_at is None or job.completed_at is None:
            return None
        return (job.completed_at - job.dispatched_at).total_seconds()


class AgentKVJobLogSerializer(serializers.ModelSerializer):
    """One log line.

    ``seq`` is the ``BigAutoField`` primary key, exposed under the name the
    public endpoint already uses for it. It is monotonic per job, which is what
    a tailing client needs -- ``event_time`` is written by the worker and ties
    between lines flushed in the same batch.
    """

    seq = serializers.IntegerField(source="id", read_only=True)
    #: Which extractor's run wrote the line. Needed for a multi-extractor job,
    #: whose log interleaves several runs; on any other job it is that job's
    #: one extractor. Null on a line about a multi-extractor job as a whole.
    extractor = serializers.CharField(read_only=True, allow_null=True)

    class Meta:
        model = AgentKVJobLog
        fields = ["seq", "event_time", "level", "stage", "message", "extractor"]
