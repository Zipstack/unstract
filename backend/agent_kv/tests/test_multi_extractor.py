"""Multi-extractor jobs end to end against real rows (`agent_kv.multi`).

DB-backed, so ``TestCase`` and the integration tier. What is faked is only
what leaves the process: the executor queue (``dispatch_job``), object storage,
the Redis slot limiter, webhooks and the engine plugin. Every job row, every
guarded terminal write and every roll-up query runs for real, because the
properties under test -- one parent per submit, followers released exactly
once, the parent terminal exactly once -- are properties of those queries.

The flow each test drives is the one production runs: the public submit, then
the executor's stage reports and the callback worker's finalize calls, both
addressed to CHILD ids through the internal views, then the public reads.
"""

import os
import uuid
from datetime import timedelta
from unittest import mock

import django
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from account_v2.models import Organization  # noqa: E402
from django.core.files.uploadedfile import SimpleUploadedFile  # noqa: E402
from django.test import TestCase, override_settings  # noqa: E402
from django.utils import timezone  # noqa: E402
from rest_framework.test import APIRequestFactory  # noqa: E402
from utils.user_context import UserContext  # noqa: E402

from agent_kv import execution_views as ev  # noqa: E402
from agent_kv import internal_views as iv  # noqa: E402
from agent_kv import maintenance, multi, queueing  # noqa: E402
from agent_kv.models import AgentKVJob, AgentKVJobLog, AgentKVKey, JobStatus  # noqa: E402
from agent_kv.rate_limiter import (  # noqa: E402
    AgentKVConcurrencyLimiter,
    SlotDecision,
)

ADAPTERS = {
    "llm": "11111111-1111-4111-8111-111111111111",
    "lite_llm": "22222222-2222-4222-8222-222222222222",
    "x2text": "33333333-3333-4333-8333-333333333333",
}
KV_KEYS = {"invoice_total": {"description": "the total"}}
TABLE_KEYS = {"target_table": "Line items"}


def _validated(**over):
    data = {
        "file": SimpleUploadedFile("invoice.pdf", b"%PDF"),
        "extractors": [
            {"name": "kv", "keys": KV_KEYS, "adapters": ADAPTERS, "options": {}},
            {"name": "table", "keys": TABLE_KEYS, "adapters": ADAPTERS, "options": {}},
        ],
        "page_start": 1,
        "page_end": None,
        "extraction_priority": "text",
        "timeout": 0,
        "tags": ["t"],
        "custom_data": {"batch": "b1"},
        "webhook_url": "https://hook.example/x",
        "hitl_queue_name": "",
        "hitl_rules": None,
    }
    data.update(over)
    return data


class _Storage:
    """In-memory object storage for results and parked review text."""

    def __init__(self):
        self.results = {}
        self.parked = {}

    def write_result(self, org_id, job_id, result, **_):
        ref = f"mem/{job_id}/result-{uuid.uuid4().hex}.json"
        self.results[ref] = result
        return ref

    def read_result(self, ref):
        return self.results[ref]

    def write_review_text(self, org_id, job_id, text):
        self.parked[str(job_id)] = text

    def take_review_text(self, org_id, job_id):
        return self.parked.pop(str(job_id), None)


class MultiExtractorTestCase(TestCase):
    def setUp(self):
        UserContext.set_organization_identifier(None)
        self.org = Organization.objects.create(
            display_name="Acme", organization_id="org_acme", name="acme"
        )
        self.key = AgentKVKey(name="k", organization=self.org)
        self.key.save()
        self.storage = _Storage()
        self.dispatched = []
        self.webhooks = []
        self.released = []

        def _dispatch(job, **kwargs):
            self.dispatched.append((job.extractor, kwargs))
            # What `dispatch_job`'s own bookkeeping writes after the enqueue.
            AgentKVJob.objects.filter(id=job.id, status=JobStatus.PENDING).update(
                status=JobStatus.DISPATCHED,
                task_id=kwargs["task_id"],
                dispatched_at=timezone.now(),
            )
            # `dispatch_job` answers whether the enqueue landed, and
            # `dispatch_child` now refuses the job when it did not.
            return True

        adapter = mock.Mock(
            adapter_type="LLM", is_usable=True, is_available=True, adapter_id="x"
        )

        def _lookup(adapter_id, org_id):
            adapter.adapter_type = "X2TEXT" if adapter_id == ADAPTERS["x2text"] else "LLM"
            return adapter

        gate = mock.Mock()
        gate.check.return_value = None
        s = self.storage
        patches = [
            mock.patch.object(multi, "dispatch_job", side_effect=_dispatch),
            mock.patch.object(
                ev, "get_plugin", return_value={"service_class": lambda: gate}
            ),
            mock.patch.object(ev, "check_key_rate", return_value=True),
            mock.patch.object(ev, "_lookup_adapter", side_effect=_lookup),
            mock.patch.object(
                ev, "stage_input", side_effect=lambda o, j, f: f"mem/{j}/input.pdf"
            ),
            mock.patch.object(
                ev,
                "dispatch_cancelled_webhook",
                side_effect=lambda job: self._webhook(job, "cancelled"),
            ),
            mock.patch.object(
                ev, "delete_job_files", return_value=["input_ref", "result_ref"]
            ),
            mock.patch.object(
                multi, "delete_job_files", return_value=["input_ref", "result_ref"]
            ),
            mock.patch.object(
                AgentKVConcurrencyLimiter,
                "acquire_slot",
                return_value=SlotDecision(acquired=True),
            ),
            mock.patch.object(
                AgentKVConcurrencyLimiter,
                "release",
                side_effect=lambda o, j: self.released.append(j),
            ),
            mock.patch.object(iv, "write_result", side_effect=s.write_result),
            mock.patch.object(iv, "delete_input", return_value=True),
            mock.patch.object(iv, "dispatch_terminal_webhook", side_effect=self._webhook),
            mock.patch.object(
                multi, "dispatch_terminal_webhook", side_effect=self._webhook
            ),
            mock.patch.object(multi, "read_result", side_effect=s.read_result),
            mock.patch.object(multi, "delete_input", return_value=True),
            mock.patch.object(
                multi, "write_review_text", side_effect=s.write_review_text
            ),
            mock.patch.object(multi, "take_review_text", side_effect=s.take_review_text),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def _webhook(self, job, status):
        """What the real enqueue does: nothing for a job with no webhook."""
        if not job.webhook_url:
            return False
        self.webhooks.append((job.id, status))
        return True

    # -- drivers --------------------------------------------------------------

    def submit(self, *, query="", **over):
        """`query` puts response-shaping flags on the submit URL, where the
        endpoint publishes them."""
        with mock.patch.object(ev, "SubmitSerializer") as m_cls:
            v = _validated(**over)
            m_cls.return_value.is_valid.return_value = True
            m_cls.return_value.validated_data = v
            # One entry per document, shaped as `SubmitSerializer.validate`
            # builds it for an upload: the bytes are already here, so the page
            # counts were measured at validation time and `url` stays None.
            m_cls.return_value.file_specs = [
                {
                    "upload": v["file"],
                    "url": None,
                    "pages_total": 3,
                    "pages_selected": 3,
                }
            ]
            req = APIRequestFactory().post(
                f"/api/v1/agentic-extract/?{query}" if query else
                "/api/v1/agentic-extract/",
                {},
                format="multipart",
            )
            req.META["HTTP_AUTHORIZATION"] = f"Bearer {self.key.key}"
            return ev.SubmitView.as_view()(req)

    def _authed(self, method, path="/x"):
        req = getattr(APIRequestFactory(), method)(path)
        req.META["HTTP_AUTHORIZATION"] = f"Bearer {self.key.key}"
        return req

    def status(self, job_id):
        return ev.JobStatusView.as_view()(self._authed("get"), job_id=job_id)

    def result(self, job_id):
        return ev.JobResultView.as_view()(self._authed("get"), job_id=job_id)

    def stage(self, child, stage, status="done"):
        req = APIRequestFactory().post(
            "/x",
            {"org_id": str(self.org.id), "stage": stage, "status": status},
            format="json",
        )
        return iv.StageReportView.as_view()(req, job_id=child.id)

    def finalize(self, child, *, success=True, result=None, error="", usage=None):
        body = {"org_id": str(self.org.id), "success": success}
        if result is not None:
            body["result"] = result
        if error:
            body["error"] = error
        if usage is not None:
            body["usage_summary"] = usage
        req = APIRequestFactory().post("/x", body, format="json")
        return iv.FinalizeView.as_view()(req, job_id=child.id)

    def parent_and_children(self, response):
        parent = AgentKVJob.objects.get(id=response.data["job_id"])
        children = {c.extractor: c for c in AgentKVJob.objects.filter(parent=parent)}
        return parent, children


class TestSubmit(MultiExtractorTestCase):
    def test_one_parent_and_a_child_per_extractor(self):
        resp = self.submit()

        assert resp.status_code == 202, resp.data
        parent, children = self.parent_and_children(resp)
        assert parent.is_multi
        assert parent.parent_id is None
        assert set(children) == {"kv", "table"}
        # The request lives on the parent; the children own no notification.
        assert parent.webhook_url == "https://hook.example/x"
        assert all(c.webhook_url == "" for c in children.values())
        assert all(c.custom_data == {"batch": "b1"} for c in children.values())
        # Each child is staged under its own directory, which is the only
        # input the executor will accept for that job id.
        assert all(c.input_ref == f"mem/{c.id}/input.pdf" for c in children.values())

    def test_only_the_ocr_leader_is_dispatched_at_submit(self):
        resp = self.submit()

        parent, children = self.parent_and_children(resp)
        assert [name for name, _ in self.dispatched] == ["kv"]
        assert children["table"].status == JobStatus.PENDING
        assert children["table"].task_id is None
        assert children["table"].dispatch_spec["schema"] == TABLE_KEYS
        # The page range is job-level on the wire but read from options.
        assert children["table"].dispatch_spec["options"]["page_start"] == 1
        assert parent.status == JobStatus.DISPATCHED
        assert resp.data["status"] == "dispatched"

    def test_both_extractors_run_with_the_jobs_priority(self):
        resp = self.submit(extraction_priority="image")

        _, children = self.parent_and_children(resp)
        kv_options = dict(self.dispatched)["kv"]["options"]
        assert kv_options["extraction_priority"] == "image"
        table_options = children["table"].dispatch_spec["options"]
        assert table_options["extraction_priority"] == "image"

    def test_a_slot_for_the_leader_only_and_none_for_the_parent(self):
        """Followers take their slots when dispatched, not at submit.

        A follower cannot start until its leader's OCR pass ends, so a slot
        taken for it here would be held idle for that whole pass -- and the
        all-or-nothing acquire this replaced refused the entire submit when
        the last extractor's slot was missing.
        """
        with mock.patch.object(
            AgentKVConcurrencyLimiter,
            "acquire_slot",
            return_value=SlotDecision(acquired=True),
        ) as m_acquire:
            resp = self.submit()

        parent, children = self.parent_and_children(resp)
        assert {c.args[1] for c in m_acquire.call_args_list} == {
            str(children["kv"].id)
        }
        assert str(parent.id) not in {c.args[1] for c in m_acquire.call_args_list}

    @override_settings(AGENT_KV_QUEUEING_ENABLED=False)
    def test_a_refused_leader_slot_creates_nothing_with_queueing_off(self):
        """One slot is asked for, so a refusal has nothing to hand back.

        This replaces an all-or-nothing acquire over every child, where the
        second refusal had to release the first.
        """
        with mock.patch.object(
            AgentKVConcurrencyLimiter,
            "acquire_slot",
            return_value=SlotDecision(acquired=False, limit_type="org", limit=5),
        ):
            resp = self.submit()

        assert resp.status_code == 429
        assert self.released == []
        assert not AgentKVJob.objects.exists()

    def test_a_leader_that_cannot_be_dispatched_fails_the_whole_job(self):
        with mock.patch.object(
            multi, "dispatch_job", side_effect=RuntimeError("queue down")
        ):
            resp = self.submit()

        assert resp.status_code == 500
        parent = AgentKVJob.objects.get(id=resp.data["job_id"])
        assert parent.status == JobStatus.FAILED
        children = {c.extractor: c for c in AgentKVJob.objects.filter(parent=parent)}
        assert {c.status for c in children.values()} == {JobStatus.FAILED}
        # The leader's slot, and only its own: a follower holds none until it
        # is dispatched, and none of these was.
        assert self.released == [str(children["kv"].id)]

    @override_settings(AGENT_KV_HITL_ENABLED=True)
    def test_review_queue_puts_the_document_on_the_parent_too(self):
        resp = self.submit(hitl_queue_name="q1")

        parent, children = self.parent_and_children(resp)
        assert parent.hitl_queue_name == "q1"
        assert parent.input_ref == f"mem/{parent.id}/input.pdf"
        assert all(c.hitl_queue_name == "" for c in children.values())
        # The leader is asked for the OCR text the parent's record needs.
        assert self.dispatched[0][1]["include_review_text"] is True


@override_settings(AGENT_KV_QUEUEING_ENABLED=True)
class TestQueueing(MultiExtractorTestCase):
    """With every slot busy the job waits, as a single-extractor one does."""

    def setUp(self):
        super().setUp()
        p = mock.patch.object(
            queueing, "dispatch_terminal_webhook", side_effect=self._webhook
        )
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(queueing, "delete_job_files", return_value=["input_ref"])
        self.deleted = p.start()
        self.addCleanup(p.stop)

    def _slots(self, decision):
        return mock.patch.object(
            AgentKVConcurrencyLimiter, "acquire_slot", return_value=decision
        )

    def submit_queued(self, **over):
        with self._slots(SlotDecision(acquired=False, limit_type="org", limit=5)):
            resp = self.submit(**over)
        assert resp.status_code == 202, resp.data
        return (resp, *self.parent_and_children(resp))

    def _age(self, seconds, *jobs):
        AgentKVJob.objects.filter(id__in=[j.id for j in jobs]).update(
            created_at=timezone.now() - timedelta(seconds=seconds)
        )

    def test_a_busy_organisation_queues_the_job(self):
        resp, parent, children = self.submit_queued()

        assert resp.data["queued"] is True
        assert resp.data["status"] == "pending"
        assert self.dispatched == []
        assert self.released == []
        assert AgentKVJob.objects.filter(id=parent.id, **queueing.QUEUED).exists()
        assert {c.status for c in children.values()} == {JobStatus.PENDING}

    def test_a_freed_slot_dispatches_the_leader_and_then_the_follower(self):
        _, parent, children = self.submit_queued()

        with self._slots(SlotDecision(acquired=True)) as m_acquire:
            assert queueing.promote_for_organization(self.org.id) == 1
            # Once: the job has left the queue.
            assert queueing.promote_for_organization(self.org.id) == 0

        assert [c.args[1] for c in m_acquire.call_args_list] == [str(children["kv"].id)]
        assert [name for name, _ in self.dispatched] == ["kv"]
        assert self.dispatched[0][1]["schema"] == KV_KEYS
        parent.refresh_from_db()
        assert parent.status == JobStatus.DISPATCHED
        self.stage(children["kv"], multi.OCR_STAGE_NAME)
        assert [name for name, _ in self.dispatched] == ["kv", "table"]

    def test_a_slot_freed_during_the_submit_is_taken_at_once(self):
        busy = SlotDecision(acquired=False, limit_type="org", limit=5)
        with mock.patch.object(
            AgentKVConcurrencyLimiter,
            "acquire_slot",
            side_effect=[busy, SlotDecision(acquired=True)],
        ):
            self.submit()
        assert [name for name, _ in self.dispatched] == ["kv"]

    def test_a_promoted_job_that_cannot_be_dispatched_fails_whole(self):
        _, parent, children = self.submit_queued()

        with mock.patch.object(multi, "dispatch_job", side_effect=RuntimeError("down")):
            assert queueing.promote_for_organization(self.org.id) == 0

        parent.refresh_from_db()
        assert parent.status == JobStatus.FAILED
        assert parent.error == multi.DISPATCH_FAILED_ERROR
        assert {c.status for c in AgentKVJob.objects.filter(parent=parent)} == {
            JobStatus.FAILED
        }
        assert set(self.released) == {str(children["kv"].id)}
        assert self.webhooks == [(parent.id, "failed")]

    def test_a_leader_cancelled_before_its_dispatch_gives_the_slot_back(self):
        """Nothing runs, so no finalize will ever release it."""
        _, _, children = self.submit_queued()
        AgentKVJob.objects.filter(id=children["kv"].id).update(
            status=JobStatus.CANCELLED
        )

        assert queueing.promote_for_organization(self.org.id) == 0

        assert self.dispatched == []
        assert str(children["kv"].id) in self.released

    def test_a_job_that_waits_too_long_fails_with_its_children(self):
        _, parent, children = self.submit_queued()
        self._age(10**7, parent, *children.values())

        assert queueing.fail_expired_queued_jobs() == 1

        rows = AgentKVJob.objects.filter(organization=self.org)
        assert {r.status for r in rows} == {JobStatus.FAILED}
        assert {r.error for r in rows} == {queueing.QUEUE_TIMEOUT_ERROR}
        assert {c.args[0].id for c in self.deleted.call_args_list} == {r.id for r in rows}
        assert self.webhooks == [(parent.id, "failed")]

    def test_the_sweep_does_not_call_a_waiting_job_abandoned(self):
        _, parent, children = self.submit_queued()
        grace = maintenance.settings.AGENT_KV_SWEEP_GRACE_SECONDS
        self._age(grace + 60, parent, *children.values())
        with self._slots(SlotDecision(acquired=False, limit_type="org", limit=5)):
            maintenance.run_sweep()
        live = AgentKVJob.objects.filter(organization=self.org)
        assert {j.status for j in live} == {JobStatus.PENDING}

        # Nor one a promoter has just claimed and is dispatching.
        AgentKVJob.objects.filter(id=parent.id).update(
            dispatch_payload=None, dispatched_at=timezone.now()
        )
        maintenance.run_sweep()
        assert {j.status for j in live.all()} == {JobStatus.PENDING}

        # But a promoter that died there does not strand it.
        AgentKVJob.objects.filter(id=parent.id).update(
            dispatched_at=timezone.now() - timedelta(seconds=grace + 60)
        )
        maintenance.run_sweep()
        assert {j.status for j in live.all()} == {JobStatus.FAILED}

    def test_cancelling_a_queued_job_cancels_its_children(self):
        _, parent, _ = self.submit_queued()

        resp = ev.JobCancelView.as_view()(self._authed("post"), job_id=parent.id)

        assert resp.status_code == 200, resp.data
        rows = AgentKVJob.objects.filter(organization=self.org)
        assert {r.status for r in rows} == {JobStatus.CANCELLED}
        assert queueing.promote_for_organization(self.org.id) == 0
        assert self.dispatched == []

    def test_a_full_queue_refuses_before_anything_is_stored(self):
        with mock.patch.object(ev, "queue_has_room", return_value=(False, 1)):
            with self._slots(SlotDecision(acquired=False, limit_type="org", limit=5)):
                resp = self.submit()
        assert resp.status_code == 429
        assert not AgentKVJob.objects.exists()

    def test_a_queue_that_filled_meanwhile_refuses_the_whole_job(self):
        with (
            mock.patch.object(ev, "queue_has_room", return_value=(True, 1)),
            mock.patch.object(ev, "queued_ahead_of", return_value=1),
            self._slots(SlotDecision(acquired=False, limit_type="org", limit=5)),
        ):
            resp = self.submit()
        assert resp.status_code == 429
        rows = AgentKVJob.objects.all()
        assert {r.status for r in rows} == {JobStatus.FAILED}
        assert self.dispatched == []

    def test_an_unreachable_limiter_still_refuses(self):
        with self._slots(SlotDecision(acquired=False, limit_type="unavailable")):
            resp = self.submit()
        assert resp.status_code == 429
        assert not AgentKVJob.objects.exists()


class TestFollowerRelease(MultiExtractorTestCase):
    def test_the_leader_finishing_ocr_dispatches_the_follower_once(self):
        _, children = self.parent_and_children(self.submit())

        self.stage(children["kv"], "document_processing", "running")
        assert [n for n, _ in self.dispatched] == ["kv"]

        self.stage(children["kv"], "document_processing", "done")
        self.stage(children["kv"], "document_processing", "done")

        assert [n for n, _ in self.dispatched] == ["kv", "table"]

    def test_the_follower_takes_its_slot_when_it_is_dispatched(self):
        """The other half of the lazy-slot contract.

        `TestSubmit` pins that submit asks for the leader's slot alone; this
        pins that the follower's is asked for later, at the moment its leader
        releases it. Without this the submit-side assertion is satisfied by a
        follower that never takes a slot at all.
        """
        _, children = self.parent_and_children(self.submit())

        with mock.patch.object(
            AgentKVConcurrencyLimiter,
            "acquire_slot",
            return_value=SlotDecision(acquired=True),
        ) as m_acquire:
            self.stage(children["kv"], "document_processing", "done")

        assert [c.args[1] for c in m_acquire.call_args_list] == [
            str(children["table"].id)
        ]

    def test_the_multi_submit_and_status_satisfy_the_published_schemas(self):
        """Nothing in this suite read the spec, which is how four of these drifted.

        The 202 was hand-built as `{job_id, status, status_url, created_at}`
        while `JobHandle.required` includes `queued` -- and the published 202
        is a `oneOf` over `JobHandle` and `BatchSubmitResponse` with NO
        discriminator, so a body missing `queued` matches neither branch of
        the spec the client's transport is generated from.

        The status document had the mirror-image fault: `StatusDocument`
        declared `adapters` required, and a multi-extractor job deliberately
        has none at the top level because its extractors may run different
        language models. Every poll returned a document missing a required
        property.

        Checked against the serializers the spec is GENERATED from, not
        against the committed JSON, so this cannot pass by someone
        regenerating the file.
        """
        from agent_kv import openapi_schema as oas

        def _required(schema):
            return {n for n, f in schema().fields.items() if f.required}

        resp = self.submit()
        assert resp.status_code == 202
        missing = _required(oas.JobHandle) - set(resp.data)
        assert not missing, f"202 body is missing {missing}"

        parent, _ = self.parent_and_children(resp)
        doc = self.status(parent.id)
        assert doc.status_code == 200
        missing = _required(oas.StatusDocument) - set(doc.data)
        assert not missing, f"status document is missing {missing}"
        # The reason `adapters` cannot be required: this document has none,
        # and the per-extractor ones are where that information lives.
        assert "adapters" not in doc.data
        assert all("adapters" in e for e in doc.data["extractors"].values())

    def test_a_multi_sync_submit_honours_the_response_shaping_flags(self):
        """Parsed, able to 400 the caller, and then dropped.

        `_sync_wait_response` was called with `shape` left at its `None`
        default, so a caller who asked for `include_extracted_text=true` got a
        body without it and one who asked for `include_metrics=false` still
        got `usage_summary`. They are published as submit parameters with no
        note that they apply to a single extractor only, and the
        single-extractor path passes them.

        Asserted on what reaches `_sync_wait_response`, because the flags are
        applied inside it and reaching a terminal parent from here would test
        `result_shape.apply` rather than the wiring that was broken.
        """
        from agent_kv import result_shape

        with mock.patch.object(
            ev, "_sync_wait_response", return_value=None
        ) as m_sync:
            self.submit(query="include_extracted_text=true&include_metrics=false")

        _, kwargs = m_sync.call_args
        shape = kwargs["shape"]
        assert shape is not None, "the flags were parsed and then dropped"
        assert shape == result_shape.ResultShape(
            include_extracted_text=True, include_metrics=False
        )

    def test_the_master_stop_stops_follower_dispatch(self):
        """`sample.env` promises nothing further is dispatched or billed.

        Its only enforcement was submit validation and the queue promoter, so
        an operator pulling the lever mid-incident still had every in-flight
        multi-extractor job starting new extractor runs from each stage report
        and each sweep tick. Left waiting rather than failed: the stop is
        reversible, and the row has to survive it.

        The job is submitted BEFORE the lever is pulled, which is the whole
        scenario -- an operator stops a system that is already running. (With
        the stop already on, submit is refused by the serializer gate, and the
        parent never gets as far as a follower.)
        """
        _, children = self.parent_and_children(self.submit())
        before = list(self.dispatched)

        with override_settings(AGENT_KV_EXTRACTION_ENABLED=False):
            self.stage(children["kv"], "document_processing", "done")
            maintenance.run_sweep()

        assert self.dispatched == before
        follower = AgentKVJob.objects.get(id=children["table"].id)
        assert follower.status == JobStatus.PENDING
        assert follower.task_id is None

    def test_a_follower_past_its_result_window_is_failed_not_dispatched(self):
        """A follower past its result window must not be dispatched (billed,
        with nowhere to read the result), and must be FAILED here rather than
        skipped -- a follower waiting on its leader has no `queued_at`, so no
        sweep can reap it. See the comment on `dispatch_child`.
        """
        _, children = self.parent_and_children(self.submit())
        follower = children["table"]
        AgentKVJob.objects.filter(id=follower.id).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        before = list(self.dispatched)

        self.stage(children["kv"], "document_processing", "done")
        maintenance.run_sweep()

        assert self.dispatched == before, "an expired follower was still dispatched"
        row = AgentKVJob.objects.get(id=follower.id)
        assert row.status == JobStatus.FAILED
        assert row.error == queueing.QUEUE_EXPIRED_ERROR
        assert row.task_id is None

    def test_a_follower_that_expires_under_the_stop_is_still_failed(self):
        """The retention promise is not the operator's to suspend.

        A follower frozen by the stop never reaches the slot refusal that
        stamps `queued_at`, and that column is what `WAITING_FOLLOWER` selects
        on while `QUEUED` wants a `dispatch_payload` no child carries. So
        unless it is failed here, neither arm of `fail_expired_queued_jobs`
        can see the row and `run_ttl_cleanup` skips anything not TERMINAL:
        nothing in the system reclaims the document.

        Failing it costs nothing the stop protects: past `expires_at` the
        result is unreadable anyway, so there is no extraction to spend and
        nothing to roll back when the lever comes up.
        """
        _, children = self.parent_and_children(self.submit())
        follower = children["table"]
        AgentKVJob.objects.filter(id=follower.id).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        before = list(self.dispatched)

        with override_settings(AGENT_KV_EXTRACTION_ENABLED=False):
            self.stage(children["kv"], "document_processing", "done")
            maintenance.run_sweep()

        assert self.dispatched == before, "an expired follower was dispatched"
        row = AgentKVJob.objects.get(id=follower.id)
        assert row.status == JobStatus.FAILED, (
            "left PENDING with queued_at NULL, which no sweep arm selects and "
            "run_ttl_cleanup skips: the document is held past its window"
        )
        assert row.error == queueing.QUEUE_EXPIRED_ERROR
        assert row.queued_at is None, "the stop returns before the slot refusal"

    def test_the_leaders_slot_is_freed_before_its_follower_asks_for_one(self):
        """At a ceiling of 1 this ordering is the difference between a job that
        finishes and one that fails on the wait budget.

        A follower takes its slot at dispatch, and the leader's finalize is
        what dispatches it. Reporting to the parent before the `finally`
        released the leader meant the follower asked for the slot its own
        leader was still holding, was refused, and -- with no release path
        able to reach a follower -- waited until the budget failed it, after
        the leader had already run and been billed.
        """
        _, children = self.parent_and_children(self.submit())
        self.stage(children["kv"], "document_processing", "running")
        order = []

        def _release(org, job_id):
            order.append(("release", job_id))
            self.released.append(job_id)

        def _acquire(org, job_id):
            order.append(("acquire", job_id))
            return SlotDecision(acquired=True)

        with (
            mock.patch.object(
                AgentKVConcurrencyLimiter, "release", side_effect=_release
            ),
            mock.patch.object(
                AgentKVConcurrencyLimiter, "acquire_slot", side_effect=_acquire
            ),
        ):
            self.finalize(children["kv"], result={"record": {}})

        leader_freed = order.index(("release", str(children["kv"].id)))
        follower_asked = order.index(("acquire", str(children["table"].id)))
        assert leader_freed < follower_asked

    def test_a_follower_refused_a_slot_stays_waiting_and_is_stamped_queued(self):
        """A refusal leaves the row in the shape the release and sweep select.

        `queued_at` is the clock the wait budget is charged against, and it is
        stamped HERE rather than at submit: until this refusal the follower was
        waiting for its leader's OCR, which is not a queue.
        """
        _, children = self.parent_and_children(self.submit())

        with mock.patch.object(
            AgentKVConcurrencyLimiter,
            "acquire_slot",
            return_value=SlotDecision(acquired=False, limit_type="org", limit=5),
        ):
            self.stage(children["kv"], "document_processing", "done")

        follower = AgentKVJob.objects.get(id=children["table"].id)
        assert follower.status == JobStatus.PENDING
        assert follower.task_id is None
        assert follower.queued_at is not None
        assert [n for n, _ in self.dispatched] == ["kv"]

    def test_the_parent_follows_its_children_to_running(self):
        resp = self.submit()
        parent, children = self.parent_and_children(resp)

        self.stage(children["kv"], "document_processing", "running")

        parent.refresh_from_db()
        assert parent.status == JobStatus.RUNNING
        doc = self.status(parent.id).data
        assert doc["status"] == "running"
        assert doc["extractors"]["kv"]["status"] == "running"
        assert doc["extractors"]["table"]["status"] == "pending"
        # kv's internal fourth role, ink_llm, is filled in with the llm adapter
        assert doc["extractors"]["kv"]["adapters"] == {
            **ADAPTERS,
            "ink_llm": ADAPTERS["llm"],
        }
        assert "adapters" not in doc

    def test_a_leader_that_ends_without_reporting_ocr_still_releases(self):
        _, children = self.parent_and_children(self.submit())

        self.finalize(children["kv"], success=False, error="engine crashed")

        assert [n for n, _ in self.dispatched] == ["kv", "table"]

    def _pages_counted_by_leader(self):
        return {name: kw["pages_counted_by_leader"] for name, kw in self.dispatched}

    def test_a_follower_of_finished_ocr_is_told_its_pages_are_counted(self):
        _, children = self.parent_and_children(self.submit())

        self.stage(children["kv"], "document_processing", "done")

        assert self._pages_counted_by_leader() == {"kv": False, "table": True}

    def test_a_completed_leader_counts_the_pages_without_a_stage_report(self):
        _, children = self.parent_and_children(self.submit())

        self.finalize(children["kv"], result={"record": {}})

        assert self._pages_counted_by_leader() == {"kv": False, "table": True}

    def test_a_leader_that_failed_before_ocr_leaves_the_pages_to_the_follower(self):
        _, children = self.parent_and_children(self.submit())

        self.finalize(children["kv"], success=False, error="engine crashed")

        assert self._pages_counted_by_leader() == {"kv": False, "table": False}

    def test_another_jobs_finished_ocr_does_not_count_these_pages(self):
        _, other = self.parent_and_children(self.submit())
        self.finalize(other["kv"], result={"record": {}})
        self.dispatched.clear()
        _, children = self.parent_and_children(self.submit())

        self.finalize(children["kv"], success=False, error="engine crashed")

        assert self._pages_counted_by_leader() == {"kv": False, "table": False}

    def test_the_sweep_releases_a_follower_whose_trigger_was_lost(self):
        _, children = self.parent_and_children(self.submit())
        AgentKVJob.objects.filter(id=children["kv"].id).update(
            stages={"document_processing": {"status": "done"}}
        )

        assert multi.sweep_waiting_followers(500) == 1
        assert multi.sweep_waiting_followers(500) == 0
        assert [n for n, _ in self.dispatched] == ["kv", "table"]

    def test_the_sweep_does_not_fail_a_follower_still_waiting(self):
        _, children = self.parent_and_children(self.submit())
        AgentKVJob.objects.filter(id=children["table"].id).update(
            created_at="2000-01-01T00:00:00Z"
        )

        out = maintenance.run_sweep()

        assert out["swept"] == 0
        assert AgentKVJob.objects.get(id=children["table"].id).status == JobStatus.PENDING

    def test_a_follower_is_charged_from_its_refusal_not_its_submit(self):
        """The wait budget starts at the refusal -- the whole point of `queued_at`.

        Clocked from `created_at` instead, the budget runs while the follower
        is still waiting for its LEADER, so a document whose OCR pass outlasts
        it had its second extractor terminalized mid-job with the leader still
        reading. The row here is old enough to be long expired on the submit
        clock and was refused a slot a moment ago on its own.
        """
        _, children = self.parent_and_children(self.submit())
        AgentKVJob.objects.filter(id=children["table"].id).update(
            created_at="2000-01-01T00:00:00Z", queued_at=timezone.now()
        )

        maintenance.run_sweep()

        follower = AgentKVJob.objects.get(id=children["table"].id)
        assert follower.status == JobStatus.PENDING

    def test_a_claimed_follower_whose_dispatch_never_landed_is_swept(self):
        """The claim stops phase 0 retrying it, so phase 1 must still reach it."""
        _, children = self.parent_and_children(self.submit())
        AgentKVJob.objects.filter(id=children["table"].id).update(
            task_id=uuid.uuid4(), created_at="2000-01-01T00:00:00Z"
        )

        out = maintenance.run_sweep()

        assert out["swept"] == 1
        assert AgentKVJob.objects.get(id=children["table"].id).status == JobStatus.FAILED

    def test_a_submit_that_died_before_dispatching_its_leader_is_swept_whole(self):
        """No child was claimed, so nothing would ever release them."""
        parent, children = self.parent_and_children(self.submit())
        AgentKVJob.objects.filter(parent=parent).update(
            status=JobStatus.PENDING,
            task_id=None,
            dispatched_at=None,
            created_at="2000-01-01T00:00:00Z",
        )
        AgentKVJob.objects.filter(id=parent.id).update(
            status=JobStatus.PENDING, dispatched_at=None
        )

        out = maintenance.run_sweep()

        assert out["swept"] == 2
        statuses = set(
            AgentKVJob.objects.filter(parent=parent).values_list("status", flat=True)
        )
        assert statuses == {JobStatus.FAILED}
        # Failing the leader did not release the follower it was sweeping.
        assert [n for n, _ in self.dispatched] == ["kv"]
        parent.refresh_from_db()
        assert parent.status == JobStatus.FAILED
        assert self.webhooks == [(parent.id, "failed")]

    def test_an_abandoned_job_split_by_the_batch_limit_is_failed_whole(self):
        """The sibling past the limit must not be released by the first's failure."""
        parent, _ = self.parent_and_children(self.submit())
        AgentKVJob.objects.filter(parent=parent).update(
            status=JobStatus.PENDING,
            task_id=None,
            dispatched_at=None,
            created_at="2000-01-01T00:00:00Z",
        )
        AgentKVJob.objects.filter(id=parent.id).update(
            status=JobStatus.PENDING, dispatched_at=None
        )

        with mock.patch.object(maintenance, "_MAINTENANCE_BATCH_LIMIT", 1):
            out = maintenance.run_sweep()

        assert out["swept"] == 2
        statuses = set(
            AgentKVJob.objects.filter(parent=parent).values_list("status", flat=True)
        )
        assert statuses == {JobStatus.FAILED}
        assert [n for n, _ in self.dispatched] == ["kv"]
        parent.refresh_from_db()
        assert parent.status == JobStatus.FAILED


class TestRollUp(MultiExtractorTestCase):
    def _run_both(self, *, kv_ok=True, table_ok=True):
        resp = self.submit()
        parent, children = self.parent_and_children(resp)
        self.stage(children["kv"], "document_processing", "done")
        if kv_ok:
            self.finalize(
                children["kv"],
                result={"record": {"invoice_total": "10"}},
                usage={
                    "pages": 3,
                    "input_tokens": 100,
                    "output_tokens": 10,
                    "total_cost": 0.5,
                },
            )
        else:
            self.finalize(children["kv"], success=False, error="kv broke")
        if table_ok:
            self.finalize(
                children["table"],
                result={"tables": [[1]]},
                usage={
                    "pages": 3,
                    "input_tokens": 50,
                    "output_tokens": 5,
                    "total_cost": 0.25,
                },
            )
        else:
            self.finalize(children["table"], success=False, error="table broke")
        parent.refresh_from_db()
        return parent, children

    def test_every_child_completed_completes_the_parent_once(self):
        parent, _ = self._run_both()

        assert parent.status == JobStatus.COMPLETED
        assert self.webhooks == [(parent.id, "completed")]
        assert parent.usage_summary == {
            "pages": 6,
            "input_tokens": 150,
            "output_tokens": 15,
            "total_cost": 0.75,
        }

    def test_a_leader_that_stopped_after_ocr_still_counts_the_document_once(self):
        """`kv` reports no usage when it fails, and `table` read its OCR."""
        parent, children = self.parent_and_children(self.submit())
        self.stage(children["kv"], "document_processing", "done")
        AgentKVJob.objects.filter(parent=parent).update(pages_total=3)

        self.finalize(children["kv"], success=False, error="kv broke")
        self.finalize(
            children["table"],
            result={"tables": []},
            usage={"pages": 0, "input_tokens": 50},
        )

        parent.refresh_from_db()
        assert parent.usage_summary == {"pages": 3, "input_tokens": 50}

    def test_a_table_result_kept_after_a_cancel_counts_the_document(self):
        parent, children = self.parent_and_children(self.submit())
        self.stage(children["kv"], "document_processing", "done")
        AgentKVJob.objects.filter(parent=parent).update(pages_total=3)
        ev.JobCancelView.as_view()(self._authed("post"), job_id=parent.id)

        self.finalize(
            children["table"],
            result={"tables": []},
            usage={"pages": 0, "input_tokens": 50},
        )

        usage = self.result(parent.id).data["usage_summary"]
        assert usage["total"] == {"pages": 3, "input_tokens": 50}
        assert usage["by_extractor"]["table"]["pages"] == 0

    def test_the_result_is_keyed_by_extractor_with_per_extractor_usage(self):
        parent, _ = self._run_both()

        body = self.result(parent.id).data

        assert body["success"] is True
        assert body["status"] == "completed"
        assert body["extractors"] == {
            "kv": {"record": {"invoice_total": "10"}},
            "table": {"tables": [[1]]},
        }
        assert body["usage_summary"]["by_extractor"]["table"]["input_tokens"] == 50
        assert body["usage_summary"]["total"]["input_tokens"] == 150
        assert body["custom_data"] == {"batch": "b1"}

    def test_one_failed_extractor_fails_the_job_and_keeps_the_other_result(self):
        parent, _ = self._run_both(table_ok=False)

        assert parent.status == JobStatus.FAILED
        assert parent.error == "table: table broke"
        body = self.result(parent.id).data
        assert body["success"] is False
        assert body["extractor_errors"] == {"table": "table broke"}
        assert body["extraction_salvaged"] is True
        assert body["extractors"] == {"kv": {"record": {"invoice_total": "10"}}}
        assert self.webhooks == [(parent.id, "failed")]

    def test_an_unreadable_result_is_not_served_as_complete(self):
        parent, _ = self._run_both()

        def _read(ref):
            if "table" in str(self.storage.results.get(ref)):
                raise OSError("bucket unreachable")
            return self.storage.results[ref]

        with mock.patch.object(multi, "read_result", side_effect=_read):
            out = self.result(parent.id)

        assert out.status_code == 500

    def test_a_parent_webhook_that_could_not_be_queued_goes_to_the_worker(self):
        """The parent is terminal, so the worker's inline send is all that is left."""
        resp = self.submit()
        parent, children = self.parent_and_children(resp)
        self.stage(children["kv"], "document_processing", "done")
        self.finalize(children["kv"], result={"record": {}})

        with mock.patch.object(multi, "dispatch_terminal_webhook", return_value=False):
            out = self.finalize(children["table"], result={"tables": []})

        assert out.data["finalized"] is True
        assert out.data["webhook_enqueued"] is False
        assert out.data["webhook_url"] == "https://hook.example/x"
        assert out.data["webhook_job_id"] == str(parent.id)
        assert out.data["status"] == "completed"

    def test_a_queued_parent_webhook_leaves_the_worker_nothing_to_send(self):
        parent, children = self._run_both()

        out = self.finalize(children["table"], result={"tables": [[1]]})

        assert self.webhooks == [(parent.id, "completed")]
        assert out.data["webhook_url"] == ""

    def test_a_duplicate_finalize_does_not_notify_twice(self):
        parent, children = self._run_both()

        self.finalize(children["table"], result={"tables": [[1]]})

        assert self.webhooks == [(parent.id, "completed")]

    def test_the_sweep_rolls_up_a_parent_whose_roll_up_was_lost(self):
        resp = self.submit()
        parent, children = self.parent_and_children(resp)
        for child in children.values():
            AgentKVJob.mark_terminal(
                child.id,
                self.org.id,
                JobStatus.COMPLETED,
                result_ref=self.storage.write_result(None, child.id, {}),
            )

        assert multi.sweep_stale_parents(500) == 1
        parent.refresh_from_db()
        assert parent.status == JobStatus.COMPLETED
        assert multi.sweep_stale_parents(500) == 0


class TestPublicSurface(MultiExtractorTestCase):
    def test_a_child_id_is_not_addressable(self):
        _, children = self.parent_and_children(self.submit())

        assert self.status(children["kv"].id).status_code == 404
        assert self.result(children["kv"].id).status_code == 404

    def test_cancel_cancels_every_child_and_frees_the_waiting_follower(self):
        resp = self.submit()
        parent, children = self.parent_and_children(resp)

        out = ev.JobCancelView.as_view()(self._authed("post"), job_id=parent.id)

        assert out.status_code == 200
        statuses = set(
            AgentKVJob.objects.filter(parent=parent).values_list("status", flat=True)
        )
        assert statuses == {JobStatus.CANCELLED}
        # The follower never ran, so its slot is free now. The leader is
        # running and its slot belongs to its finalize.
        assert str(children["table"].id) in self.released
        assert str(children["kv"].id) not in self.released
        # One notification, for the job.
        assert self.webhooks == [(parent.id, "cancelled")]
        # And a later stage report finds the leader cancelled.
        report = self.stage(children["kv"], "extraction", "running")
        assert report.data.get("reason") == "already_terminal"

    def test_a_result_kept_after_cancel_is_announced_under_the_jobs_own_id(self):
        resp = self.submit()
        parent, children = self.parent_and_children(resp)
        ev.JobCancelView.as_view()(self._authed("post"), job_id=parent.id)

        with mock.patch.object(
            AgentKVJob, "attach_result_to_cancelled", return_value=True
        ):
            out = self.finalize(children["kv"], result={"record": {}})

        assert out.data["result_attached"] is True
        assert out.data["webhook_url"] == "https://hook.example/x"
        assert out.data["webhook_job_id"] == str(parent.id)

    def test_a_childs_own_finalize_names_no_webhook(self):
        _, children = self.parent_and_children(self.submit())

        out = self.finalize(children["kv"], success=False, error="x")

        assert out.data["webhook_url"] == ""

    def test_delete_purges_the_children_too(self):
        resp = self.submit()
        parent, _ = self.parent_and_children(resp)

        out = ev.JobStatusView.as_view()(self._authed("delete"), job_id=parent.id)

        assert out.status_code == 204
        assert set(AgentKVJob.objects.values_list("files_purged", flat=True)) == {True}

    def test_delete_cancels_the_children_too(self):
        """DELETE is a cancel plus a purge, so it owes the children the same cancel.

        The parent is stamped DISPATCHED the moment its leader is, so a guard on
        the parent's own dispatch state never fires here: the children stayed
        non-terminal, kept their slots and kept billing, and the parent was by
        then cancelled, so `release_followers` could not reach them either.
        """
        resp = self.submit()
        parent, children = self.parent_and_children(resp)

        out = ev.JobStatusView.as_view()(self._authed("delete"), job_id=parent.id)

        assert out.status_code == 204
        statuses = set(
            AgentKVJob.objects.filter(parent=parent).values_list("status", flat=True)
        )
        assert statuses == {JobStatus.CANCELLED}
        # Same split as the cancel path: the follower never ran, so its slot is
        # free; the leader is running and its slot belongs to its finalize.
        assert str(children["table"].id) in self.released
        assert str(children["kv"].id) not in self.released

    def test_the_log_merges_the_children_and_names_the_extractor(self):
        resp = self.submit()
        parent, children = self.parent_and_children(resp)
        for name, child in children.items():
            AgentKVJobLog.objects.create(
                job=child, event_time="2026-12-01T00:00:00Z", level="INFO", message=name
            )

        out = ev.JobLogsView.as_view()(self._authed("get"), job_id=parent.id)

        assert sorted(
            (line["extractor"], line["message"]) for line in out.data["logs"]
        ) == [
            ("kv", "kv"),
            ("table", "table"),
        ]


@override_settings(AGENT_KV_HITL_ENABLED=True)
class TestReviewPush(MultiExtractorTestCase):
    def test_pushed_once_with_both_results_and_the_kv_ocr_text(self):
        resp = self.submit(hitl_queue_name="q1")
        parent, children = self.parent_and_children(resp)
        self.stage(children["kv"], "document_processing", "done")

        with mock.patch.object(multi, "push_completed_job") as m_push:
            self.finalize(
                children["kv"],
                result={"record": {"a": 1}, "_review_text": "THE OCR TEXT"},
            )
            m_push.assert_not_called()
            self.finalize(children["table"], result={"tables": []})

        m_push.assert_called_once()
        args, kwargs = m_push.call_args
        assert args[0].id == parent.id
        assert args[1] == {"kv": {"record": {"a": 1}}, "table": {"tables": []}}
        assert kwargs["review_text"] == "THE OCR TEXT"
        assert kwargs["rules_result"] == {"record": {"a": 1}}
        assert kwargs["extractor_label"] == "kv,table"
        # The text never reaches the stored, caller-readable result.
        assert all("_review_text" not in r for r in self.storage.results.values())

    def test_a_packet_routed_job_is_pushed_with_its_ocr_text_and_document(self):
        """A packet is a review destination in its own right, and the highest-
        precedence one: a job routed by packet alone names no queue at all.

        Three sibling sites used to ask for `hitl_queue_name` by itself, so
        such a job had its OCR text fetched and dropped, its roll-up skip the
        push, and its document never staged -- with no exception, no log line
        and `success: true` returned to a caller who had routed it to review.
        """
        resp = self.submit(hitl_packet_id="pkt-1", hitl_queue_name="")
        parent, children = self.parent_and_children(resp)
        assert parent.hitl_packet_id == "pkt-1"
        assert parent.hitl_queue_name == ""
        # The parent reads the document only for the review, so a packet must
        # stage it just as a queue does.
        assert parent.input_ref == f"mem/{parent.id}/input.pdf"
        self.stage(children["kv"], "document_processing", "done")

        with mock.patch.object(multi, "push_completed_job") as m_push:
            self.finalize(
                children["kv"],
                result={"record": {"a": 1}, "_review_text": "THE OCR TEXT"},
            )
            self.finalize(children["table"], result={"tables": []})

        m_push.assert_called_once()
        args, kwargs = m_push.call_args
        assert args[0].id == parent.id
        assert kwargs["review_text"] == "THE OCR TEXT"

    def test_the_kv_ocr_text_is_pushed_whichever_child_finishes_last(self):
        """`table` returns a spreadsheet's text without line numbers."""
        kv = {"record": {}, "_review_text": "L1:    Mug"}
        table = {"tables": [], "_review_text": "Mug"}

        for order in (("kv", "table"), ("table", "kv")):
            with self.subTest(order=order):
                resp = self.submit(hitl_queue_name="q1")
                _, children = self.parent_and_children(resp)
                self.stage(children["kv"], "document_processing", "done")
                with mock.patch.object(multi, "push_completed_job") as m_push:
                    for name in order:
                        self.finalize(
                            children[name], result=dict({"kv": kv, "table": table}[name])
                        )

                assert m_push.call_args.kwargs["review_text"] == "L1:    Mug"

    def test_an_unreadable_result_is_not_pushed_for_review(self):
        resp = self.submit(hitl_queue_name="q1")
        _, children = self.parent_and_children(resp)
        self.stage(children["kv"], "document_processing", "done")

        with (
            mock.patch.object(multi, "push_completed_job") as m_push,
            mock.patch.object(multi, "read_result", side_effect=OSError("gone")),
        ):
            self.finalize(children["kv"], result={"record": {}})
            self.finalize(children["table"], result={"tables": []})

        m_push.assert_not_called()

    def test_the_ocr_text_is_parked_before_the_child_reads_completed(self):
        """Otherwise the other child could finish in between and push without it."""
        resp = self.submit(hitl_queue_name="q1")
        _, children = self.parent_and_children(resp)
        seen = []

        def _park(org_id, job_id, text):
            seen.append(AgentKVJob.objects.get(id=children["kv"].id).status)
            self.storage.write_review_text(org_id, job_id, text)

        with mock.patch.object(multi, "write_review_text", side_effect=_park):
            self.finalize(children["kv"], result={"record": {}, "_review_text": "T"})

        assert seen == [JobStatus.DISPATCHED]

    def test_a_failed_job_is_not_pushed_and_leaves_no_parked_text(self):
        resp = self.submit(hitl_queue_name="q1")
        parent, children = self.parent_and_children(resp)

        with mock.patch.object(multi, "push_completed_job") as m_push:
            self.finalize(children["kv"], result={"record": {}, "_review_text": "T"})
            self.finalize(children["table"], success=False, error="no table")

        m_push.assert_not_called()
        assert self.storage.parked == {}


_PRESIGNED_URL = (
    "https://acme.s3.amazonaws.com/in/doc.pdf?X-Amz-Signature=deadbeef"
)


class TestAFetchedDocumentIsDropped(MultiExtractorTestCase):
    """`_accept_one_file` closes a fetched document in a `finally`; this path
    closed it only when a gate refused one, so an accepted submit held it to
    the end of the request -- which runs on into a sync wait of up to
    `AGENT_KV_MAX_TIMEOUT_SECONDS`.

    `TemporaryUploadedFile` unlinks on close and its `tempfile` finalizer
    unlinks again when the last reference dies, so this is about WHEN the
    space comes back, not whether.
    """

    def submit_presigned(self, fetched, **over):
        with (
            mock.patch.object(ev, "SubmitSerializer") as m_cls,
            mock.patch.object(ev.presigned, "fetch", return_value=fetched),
            mock.patch.object(ev, "validated_upload"),
            mock.patch.object(ev, "page_counts", return_value=(3, 3)),
        ):
            v = _validated(file=None, **over)
            m_cls.return_value.is_valid.return_value = True
            m_cls.return_value.validated_data = v
            m_cls.return_value.file_specs = [
                {
                    "upload": None,
                    "url": _PRESIGNED_URL,
                    "pages_total": None,
                    "pages_selected": None,
                }
            ]
            req = APIRequestFactory().post(
                "/api/v1/agentic-extract/", {}, format="multipart"
            )
            req.META["HTTP_AUTHORIZATION"] = f"Bearer {self.key.key}"
            return ev.SubmitView.as_view()(req)

    @staticmethod
    def _fetched():
        fetched = mock.Mock(name="fetched", size=1024)
        fetched.name = "doc.pdf"
        return fetched

    def test_it_is_dropped_once_every_child_is_staged(self):
        fetched = self._fetched()

        resp = self.submit_presigned(fetched)

        assert resp.status_code == 202, resp.data
        fetched.close.assert_called_once_with()

    def test_it_is_dropped_when_staging_fails(self):
        fetched = self._fetched()

        with mock.patch.object(ev, "stage_input", side_effect=RuntimeError("bucket")):
            resp = self.submit_presigned(fetched)

        assert resp.status_code == 500
        fetched.close.assert_called_once_with()

    def test_an_uploaded_document_is_left_to_the_request(self):
        """Django's upload handling owns it; closing one we did not fetch
        would take a file the request may still read."""
        upload = mock.Mock(name="upload", size=1024)
        upload.name = "doc.pdf"

        with mock.patch.object(ev, "SubmitSerializer") as m_cls:
            v = _validated(file=upload)
            m_cls.return_value.is_valid.return_value = True
            m_cls.return_value.validated_data = v
            m_cls.return_value.file_specs = [
                {"upload": upload, "url": None, "pages_total": 3, "pages_selected": 3}
            ]
            req = APIRequestFactory().post(
                "/api/v1/agentic-extract/", {}, format="multipart"
            )
            req.META["HTTP_AUTHORIZATION"] = f"Bearer {self.key.key}"
            resp = ev.SubmitView.as_view()(req)

        assert resp.status_code == 202, resp.data
        assert upload.close.call_count == 0
