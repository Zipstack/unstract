"""The usage-report queueing helpers, with the plugin and the queue replaced."""

import os
import uuid
from unittest import mock

import django
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

import pytest  # noqa: E402

from agent_kv import usage_reporting  # noqa: E402
from agent_kv.dispatch import CALLBACK_QUEUE  # noqa: E402

_PLUGIN = "agent_kv.usage_reporting.get_plugin"
_ENQUEUE = "pg_queue.producer.enqueue_task"


def _plugin(**extra):
    return {
        "usage_reporter": lambda job: "sent",
        "usage_reporting_enabled": lambda: True,
        **extra,
    }


class TestReporter:
    def test_reporter_none_without_plugin_or_when_disabled(self):
        with mock.patch(_PLUGIN, return_value={}):
            assert usage_reporting.reporter() is None
        only_reporter = {"usage_reporter": lambda job: "sent"}
        with mock.patch(_PLUGIN, return_value=only_reporter):
            assert usage_reporting.reporter() is None
        disabled = _plugin(usage_reporting_enabled=lambda: False)
        with mock.patch(_PLUGIN, return_value=disabled):
            assert usage_reporting.reporter() is None
        with mock.patch(_PLUGIN, side_effect=RuntimeError("boom")):
            assert usage_reporting.reporter() is None
        raising = _plugin(usage_reporting_enabled=mock.Mock(side_effect=RuntimeError))
        with mock.patch(_PLUGIN, return_value=raising):
            assert usage_reporting.reporter() is None

    def test_reporter_returns_the_plugins_callable_when_enabled(self):
        plugin = _plugin()
        with mock.patch(_PLUGIN, return_value=plugin):
            assert usage_reporting.reporter() is plugin["usage_reporter"]


class TestQueueReport:
    def test_queue_report_enqueues_one_task_with_job_and_org(self):
        job_id, org_id = uuid.uuid4(), 7
        with (
            mock.patch.object(usage_reporting, "reporter", return_value=lambda j: "sent"),
            mock.patch.object(usage_reporting, "_is_unreported", return_value=True),
            mock.patch.object(usage_reporting, "transaction"),
            mock.patch(_ENQUEUE) as enqueue,
        ):
            assert usage_reporting.queue_report(job_id, org_id) is True
        enqueue.assert_called_once_with(
            task_name=usage_reporting.REPORT_TASK,
            queue=CALLBACK_QUEUE,
            kwargs={"callback_kwargs": {"job_id": str(job_id), "org_id": str(org_id)}},
            org_id=str(org_id),
        )

    def test_queue_report_does_nothing_without_a_reporter(self):
        with (
            mock.patch.object(usage_reporting, "reporter", return_value=None),
            mock.patch(_ENQUEUE) as enqueue,
        ):
            assert usage_reporting.queue_report(uuid.uuid4(), 1) is False
        enqueue.assert_not_called()

    def test_queue_report_never_raises(self):
        with (
            mock.patch.object(usage_reporting, "reporter", return_value=lambda j: "sent"),
            mock.patch.object(usage_reporting, "_is_unreported", return_value=True),
            mock.patch.object(usage_reporting, "transaction"),
            mock.patch(_ENQUEUE, side_effect=RuntimeError("queue down")),
        ):
            assert usage_reporting.queue_report(uuid.uuid4(), 1) is False

    def test_record_rejects_an_unknown_outcome(self):
        with pytest.raises(ValueError):
            usage_reporting.record(uuid.uuid4(), 1, "bogus")
