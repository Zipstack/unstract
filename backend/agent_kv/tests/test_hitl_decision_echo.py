"""What a caller can see about the rules' decision.

A caller who submitted rules and got no review has to know why. The decision
TEXT is what tells them -- `matched: ...` or `no match: ...` -- and NOT which
fields are present, because a push whose review app returns no queue class
also stores a decision alone. See `docs/agent-kv-api.md` §3d.

Without the decision at all, "my document was not reviewed" has no answer that
does not involve reading server logs.
"""

import os
import uuid

import django
import pytest
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from agent_kv.execution_views import _status_document  # noqa: E402
from agent_kv.execution_views_result import result_payload  # noqa: E402
from agent_kv.models import AgentKVJob, JobStatus  # noqa: E402

_DECISION = "matched: invoice_total.qa_status eq 'failed'"
_CLASS = "9f1d7c3e-55aa-5e8b-9d21-6c4b0f2a7e13"


def _job(**overrides):
    """An unsaved job with an unsaved org, this suite's established pattern."""
    from account_v2.models import Organization

    job = AgentKVJob(id=uuid.uuid4(), input_ref="org/o/agent_kv/j/input.pdf")
    job.organization = Organization(id=7, organization_id="org_slug_1")
    job.extractor = "kv"
    job.status = JobStatus.COMPLETED
    job.result_ref = "org/o/agent_kv/j/result.json"
    job.usage_summary = {}
    for key, value in overrides.items():
        setattr(job, key, value)
    return job


@pytest.fixture
def _stored_result(monkeypatch):
    """`result_payload` reads the stored blob; this suite touches no storage."""
    import agent_kv.execution_views_result as evr

    monkeypatch.setattr(evr, "read_result", lambda *a, **k: {"fields": {}})
    return evr


class TestTheStatusDocument:
    def test_a_decision_is_echoed_when_there_was_one(self):
        doc = _status_document(
            _job(hitl_queue_name="invoices", hitl_push_decision=_DECISION)
        )
        assert doc["hitl_push_decision"] == _DECISION

    def test_a_job_that_sent_no_rules_sees_no_new_key(self):
        """The same rule `custom_data` and `hitl_queue_name` follow.

        A caller who does not use rules must get the document they got before
        the field existed, not one with an empty string in it.
        """
        doc = _status_document(_job(hitl_queue_name="invoices"))
        assert "hitl_push_decision" not in doc

    def test_a_job_with_no_queue_at_all_sees_no_new_key(self):
        assert "hitl_push_decision" not in _status_document(_job())


class TestTheTerminalResult:
    def test_a_decision_is_echoed_beside_the_read_back_coordinate(self, _stored_result):
        payload = result_payload(
            _job(
                hitl_queue_name="invoices",
                hitl_queue_class=_CLASS,
                hitl_push_decision=_DECISION,
            )
        )
        assert payload["hitl_push_decision"] == _DECISION
        assert payload["hitl_queue_class"] == _CLASS

    def test_a_decline_is_a_decision_with_NO_coordinate(self, _stored_result):
        """The state the field exists for: declined, not failed."""
        payload = result_payload(
            _job(
                hitl_queue_name="invoices",
                hitl_push_decision="no match: *.qa_status eq 'failed'",
            )
        )
        assert payload["hitl_push_decision"] == "no match: *.qa_status eq 'failed'"
        assert "hitl_queue_class" not in payload

    def test_a_job_that_sent_no_rules_sees_no_new_key(self, _stored_result):
        payload = result_payload(_job(hitl_queue_name="invoices"))
        assert "hitl_push_decision" not in payload


class TestThePacketIsEchoed:
    def test_in_the_status_and_the_result(self, _stored_result):
        job = _job(hitl_packet_id="pkt_4f2a")
        assert _status_document(job)["hitl_packet_id"] == "pkt_4f2a"
        assert result_payload(job)["hitl_packet_id"] == "pkt_4f2a"

    def test_a_job_that_named_none_sees_no_new_key(self, _stored_result):
        assert "hitl_packet_id" not in _status_document(_job())
        assert "hitl_packet_id" not in result_payload(_job())


class TestWhetherTheJobWasPushed:
    """Reported from staging: a declined job still carried its queue name."""

    def test_a_declined_job_says_it_was_not_pushed(self):
        doc = _status_document(
            _job(
                hitl_queue_name="invoices",
                hitl_push_decision="no match: rule_json",
                hitl_pushed=False,
            )
        )
        assert doc["hitl_pushed"] is False

    def test_a_pushed_job_says_so(self, _stored_result):
        payload = result_payload(
            _job(hitl_queue_name="invoices", hitl_queue_class=_CLASS, hitl_pushed=True)
        )
        assert payload["hitl_pushed"] is True

    def test_absent_until_a_push_was_tried(self, _stored_result):
        assert "hitl_pushed" not in _status_document(_job())
        assert "hitl_pushed" not in result_payload(_job())
