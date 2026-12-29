"""The review-queue push: when it happens, when it does not, and what it never does.

The queue itself lives in a cloud app that is absent here, so the plugin is
mocked -- which is the point: these pin the SEAM's behaviour, including the
OSS-deployment case where the app genuinely is not installed.
"""

import logging
import os
import uuid
from unittest import mock

import django
import pytest
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from agent_kv import hitl  # noqa: E402


class _Org:
    organization_id = "org_abc123"


def _job(queue="high-value-invoices", **over):
    job = mock.MagicMock()
    job.id = "11111111-2222-3333-4444-555555555555"
    job.hitl_queue_name = queue
    job.organization = _Org()
    job.input_ref = "unstract/agent_kv/org_abc123/11111111/input.pdf"
    job.input_name = ""
    job.status = "COMPLETED"
    job.extractor = "kv"
    job.custom_data = {"vendor": "Acme"}
    job.tags = ["q4"]
    # Explicitly none, because a `MagicMock` attribute is TRUTHY: left to the
    # mock, every job here would carry "rules" and be routed through the
    # gate, and a key id that stringifies to `<MagicMock id=...>` on the
    # pushed record.
    job.hitl_rules = None
    # Same trap, same reason. Left to the mock, every job would carry a
    # configured review lifetime, `_ttl_kwarg` would probe the plugin for
    # `ttl_seconds` on every push, and `int(<MagicMock>)` would raise.
    job.hitl_ttl_hours = None
    # Same trap once more: a truthy attribute here makes EVERY job a packet
    # push, which bypasses the rules gate -- so the whole rules half of this
    # file would stop exercising the thing it names. `""` is the default a
    # real row carries.
    job.hitl_packet_id = ""
    job.api_key_id = None
    for k, v in over.items():
        setattr(job, k, v)
    return job


@pytest.fixture
def hitl_on(settings):
    """HITL enabled, the state a submit that named a queue was accepted under."""
    settings.AGENT_KV_HITL_ENABLED = True


#: What the review app actually returns. A `MagicMock` would satisfy
#: `.get("queue_class")` with a truthy mock and drive a row UPDATE with it,
#: so every plugin double here returns the real shape.
_RESERVED_CLASS = "9f1d7c3e-55aa-5e8b-9d21-6c4b0f2a7e13"


def _plugin(returns=None):
    plugin = mock.MagicMock()
    plugin.enqueue_api_record.return_value = (
        {
            "queue_name": f"review_queue_org_abc123_{_RESERVED_CLASS}:q",
            "queue_class": _RESERVED_CLASS,
        }
        if returns is None
        else returns
    )
    return plugin


def _without_ttl_seconds():
    """A review app whose `enqueue_api_record` takes only the original keywords.

    A bare `MagicMock` has signature `(*args, **kwargs)`, which `inspect`
    reports as taking no named `ttl_seconds` -- so it already stands in for
    the older app. This spells the real signature out so the probe is being
    tested against something recognisable rather than an accident of
    `MagicMock`.
    """

    def enqueue_api_record(
        *,
        organization_id,
        hitl_queue_name,
        queue_type,
        source_id,
        document_data,
        document_name="",
        job_status="completed",
        metadata=None,
    ):
        return {"queue_class": _RESERVED_CLASS}

    return mock.Mock(side_effect=enqueue_api_record, spec=enqueue_api_record)


@pytest.fixture(autouse=True)
def _rows():
    """Stands in for the job table, so the echo's UPDATE is observable."""
    with mock.patch.object(hitl, "AgentKVJob") as rows:
        yield rows


_STAGED_PDF = b"%PDF-1.4\n"


@pytest.fixture(autouse=True)
def _staged_input():
    """The staged upload, which finalize deletes right after the push."""
    with mock.patch.object(hitl, "read_input", return_value=_STAGED_PDF) as read:
        yield read


@pytest.fixture(autouse=True)
def _reset_once_per_process_log():
    # The missing-plugin message is deliberately once per process; without
    # this, whichever test ran first would be the only one that sees it.
    hitl._MISSING_LOGGED.clear()
    hitl._EVAL_FAILED_LOGGED.clear()
    hitl._NO_CLASS_LOGGED.clear()
    yield
    hitl._MISSING_LOGGED.clear()
    hitl._EVAL_FAILED_LOGGED.clear()
    hitl._NO_CLASS_LOGGED.clear()


@pytest.mark.usefixtures("hitl_on")
class TestPushHappens:
    def test_enqueues_with_the_queue_the_caller_named(self):
        plugin = _plugin()
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            assert hitl.push_completed_job(_job(), {"fields": {"total": 1}}) is True

        kw = plugin.enqueue_api_record.call_args.kwargs
        assert kw["hitl_queue_name"] == "high-value-invoices"
        assert kw["organization_id"] == "org_abc123"
        # Deliberately NOT passed. This seam naming the queue class is the
        # defect that made a read match any workflow's records in the org: the
        # class has to be a resolvable workflow id, which only the review app
        # can supply. Asserting its ABSENCE is the regression guard.
        assert "queue_class" not in kw
        assert kw["queue_type"] == "api"
        assert kw["source_id"] == "11111111-2222-3333-4444-555555555555"
        assert kw["document_data"] == {"fields": {"total": 1}}
        # `file` and `status` on the review side. The reader requires both and
        # validates only after dequeuing, so omitting them destroys the record.
        assert kw["document_name"] == "11111111-2222-3333-4444-555555555555.pdf"
        assert kw["job_status"] == "completed"

    def test_the_reviewer_gets_the_callers_context(self):
        plugin = _plugin()
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            hitl.push_completed_job(_job(), {})
        meta = plugin.enqueue_api_record.call_args.kwargs["metadata"]
        assert meta["source"] == "agentic-extract"
        assert meta["extractor"] == "kv"
        assert meta["custom_data"] == {"vendor": "Acme"}
        assert meta["tags"] == ["q4"]

    def test_an_empty_result_still_pushes(self):
        # A completed job with nothing extracted is exactly the case a human
        # should see, so this must not be optimised away.
        plugin = _plugin()
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            assert hitl.push_completed_job(_job(), {}) is True
        assert plugin.enqueue_api_record.call_args.kwargs["document_data"] == {}


@pytest.mark.usefixtures("hitl_on")
class TestTheDocumentGoesWithTheRecord:
    """Without it the reviewer's preview is empty, which is what QA saw."""

    def test_the_staged_input_is_sent_base64_encoded(self, _staged_input):
        plugin = _plugin()
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            hitl.push_completed_job(_job(), {})

        _staged_input.assert_called_once_with(
            "unstract/agent_kv/org_abc123/11111111/input.pdf"
        )
        assert plugin.enqueue_api_record.call_args.kwargs["file_content"] == (
            "JVBERi0xLjQK"
        )

    def test_an_unreadable_input_still_pushes_the_record(self, _staged_input, caplog):
        _staged_input.side_effect = OSError("object store unavailable")
        plugin = _plugin()
        with (
            mock.patch.object(hitl, "_review_plugin", return_value=plugin),
            caplog.at_level(logging.WARNING, logger="agent_kv.hitl"),
        ):
            assert hitl.push_completed_job(_job(), {}) is True

        assert plugin.enqueue_api_record.call_args.kwargs["file_content"] is None
        assert "without the document" in caplog.text

    def test_a_job_with_no_staged_input_sends_none(self, _staged_input):
        plugin = _plugin()
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            hitl.push_completed_job(_job(input_ref=""), {})

        _staged_input.assert_not_called()
        assert plugin.enqueue_api_record.call_args.kwargs["file_content"] is None

    def test_a_review_app_that_cannot_take_it_still_gets_the_push(
        self, _staged_input, caplog
    ):
        """Degrade, never drop -- the same rule the lifetime keyword follows.

        `file_content` arrives with a paired private change, so an OSS build
        can be newer than the review app it calls. Passed blindly it raises
        `TypeError` inside the push, which the guard around it reads as a
        failed push and drops the review copy: the reviewer loses the record,
        not just its preview.
        """
        older = mock.MagicMock()
        older.enqueue_api_record = _without_ttl_seconds()
        with (
            mock.patch.object(hitl, "_review_plugin", return_value=older),
            caplog.at_level(logging.WARNING, logger=hitl.logger.name),
        ):
            assert hitl.push_completed_job(_job(), {}) is True

        assert "file_content" not in older.enqueue_api_record.call_args.kwargs
        assert "does not accept the source document" in caplog.text
        # Not read at all: it is base64 of the whole input, and encoding it for
        # an app that cannot take it is wasted work on the request thread.
        _staged_input.assert_not_called()


@pytest.mark.usefixtures("hitl_on")
class TestPushDoesNotHappen:
    @pytest.mark.parametrize("queue", ["", None, "   "])
    def test_no_queue_named_is_a_silent_no_op(self, queue):
        plugin = mock.MagicMock()
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            assert hitl.push_completed_job(_job(queue=queue), {}) is False
        plugin.enqueue_api_record.assert_not_called()

    def test_flag_turned_off_between_submit_and_finalize_is_logged(
        self, caplog, settings
    ):
        settings.AGENT_KV_HITL_ENABLED = False
        plugin = mock.MagicMock()
        with (
            caplog.at_level(logging.WARNING),
            mock.patch.object(hitl, "_review_plugin", return_value=plugin),
        ):
            assert hitl.push_completed_job(_job(), {}) is False
        plugin.enqueue_api_record.assert_not_called()
        # The caller was promised a review by a 202 that validated, so a
        # silent drop here is the one thing this must not do.
        assert "no review record was created" in caplog.text

    def test_an_oss_deployment_without_the_app_logs_once_per_process(self, caplog):
        with (
            caplog.at_level(logging.ERROR),
            mock.patch.object(hitl, "_review_plugin", return_value=None),
        ):
            assert hitl.push_completed_job(_job(), {}) is False
            assert hitl.push_completed_job(_job(), {}) is False
            assert hitl.push_completed_job(_job(), {}) is False

        # Once, not three times: an unguarded line here is one ERROR per
        # request into Sentry, which is the fault `_CAPS_LOGGED` exists for.
        assert caplog.text.count("manual review app is not installed") == 1


@pytest.mark.usefixtures("hitl_on")
class TestPushNeverFailsTheJob:
    def test_an_enqueue_exception_is_swallowed_and_logged_with_the_queue(self, caplog):
        plugin = mock.MagicMock()
        plugin.enqueue_api_record.side_effect = RuntimeError("queue is down")

        with (
            caplog.at_level(logging.ERROR),
            mock.patch.object(hitl, "_review_plugin", return_value=plugin),
        ):
            # The extraction is stored and billed by now. Raising here would
            # turn a paid-for result into `success: false`.
            assert hitl.push_completed_job(_job(), {"fields": {}}) is False

        assert "failed to push job" in caplog.text
        # The queue name is what a manual requeue needs.
        assert "high-value-invoices" in caplog.text

    def test_a_failure_while_BUILDING_the_record_does_not_escape(self, caplog):
        """Not just a failing enqueue: everything that reads off the job is
        inside the same guard, so a surprise there is swallowed too.

        A real class rather than a MagicMock, because patching a property onto
        `type(MagicMock())` sets it on the shared class and the raise never
        reaches this call.
        """

        class _BrokenJob:
            id = "11111111-2222-3333-4444-555555555555"
            hitl_queue_name = "high-value-invoices"
            extractor = "kv"
            custom_data = None
            tags = None
            api_key_id = None

            @property
            def organization(self):
                raise AttributeError("organization is not loaded")

        plugin = mock.MagicMock()
        with (
            caplog.at_level(logging.ERROR),
            mock.patch.object(hitl, "_review_plugin", return_value=plugin),
        ):
            assert hitl.push_completed_job(_BrokenJob(), {}) is False
        plugin.enqueue_api_record.assert_not_called()
        assert "failed to push job" in caplog.text


class TestPluginProbe:
    """What the probe does, pinned WITHOUT depending on the deployment.

    An earlier version of this asserted `_review_plugin() is None` outright,
    reasoning that the review app is a cloud app and therefore absent. That
    holds in the OSS repo's own CI and is false in the merged tree the cloud
    repo's `ci-test.yaml` builds (OSS checkout + cloud plugins copied in),
    where `pluggable_apps.manual_review_v2` imports fine -- so the test
    asserted the test ENVIRONMENT, passed in one lane and failed in the other,
    and told you nothing about the probe either way.
    """

    def test_an_absent_app_resolves_to_none_rather_than_raising(self):
        # `None` in `sys.modules` makes `import` raise ImportError, which is
        # the OSS deployment's condition reproduced rather than assumed.
        with mock.patch.dict("sys.modules", {"pluggable_apps.manual_review_v2": None}):
            assert hitl._review_plugin() is None

    def test_a_present_app_resolves_to_the_push_module(self):
        # The other half, and the one that actually exercises the cross-repo
        # seam: a deployment WITH the review app must find
        # `agentic_extract_push`, by that exact name, or every push silently
        # does nothing (the caller swallows the failure by design).
        stub = mock.MagicMock()
        with mock.patch.dict(
            "sys.modules",
            {
                "pluggable_apps.manual_review_v2": mock.MagicMock(
                    agentic_extract_push=stub
                ),
                "pluggable_apps.manual_review_v2.agentic_extract_push": stub,
            },
        ):
            assert hitl._review_plugin() is stub


@pytest.mark.usefixtures("hitl_on")
class TestTheReadBackCoordinateIsRecorded:
    """The class the review app assigned is stored, because only it knows one.

    `hitl_queue_class` is the `{class}` segment of the approved-results
    endpoint. The API caller cannot derive it -- it is a workflow id the review
    app owns -- so if it is not echoed, the documented way to read reviewed
    data back has no address to call.
    """

    def test_the_class_the_app_returned_is_written_to_this_job_only(self, _rows):
        job = _job()
        with mock.patch.object(hitl, "_review_plugin", return_value=_plugin()):
            assert hitl.push_completed_job(job, {}) is True

        # A narrow UPDATE on this row, not `job.save()`: the finalize path has
        # already written the row through `mark_terminal` and holds a stale
        # copy, so a full save would write its other fields back.
        _rows.objects.filter.assert_called_once_with(id=job.id)
        _rows.objects.filter.return_value.update.assert_called_once_with(
            hitl_queue_class=_RESERVED_CLASS, hitl_pushed=True
        )
        # Also on the instance, so the response built from it in this same
        # request can echo the coordinate rather than waiting for a reload.
        assert job.hitl_queue_class == _RESERVED_CLASS

    def test_a_return_value_without_the_class_writes_nothing(self, _rows):
        """No guess, no placeholder, and still a successful push.

        An older review app that returns only the queue name must not produce
        an invented class -- a caller would send it and get someone else's
        records or none. The push itself still happened, so it still reports
        True.
        """
        plugin = _plugin(returns={"queue_name": "review_queue_org_abc123_x:q"})
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            assert hitl.push_completed_job(_job(), {}) is True

        _rows.objects.filter.return_value.update.assert_called_once_with(hitl_pushed=True)

    def test_a_push_that_failed_records_no_class(self, _rows):
        plugin = _plugin()
        plugin.enqueue_api_record.side_effect = RuntimeError("queue is down")
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            assert hitl.push_completed_job(_job(), {}) is False

        _rows.objects.filter.return_value.update.assert_called_once_with(
            hitl_pushed=False,
            hitl_push_decision=(
                "no review record: the push to review queue 'high-value-invoices' failed"
            ),
        )

    def test_a_failing_class_write_does_not_escape_and_still_reports_success(
        self, _rows, caplog
    ):
        """The webhook outranks the coordinate.

        `FinalizeView.post` queues the terminal webhook and drops the staged
        input only AFTER this returns, and a retried finalize reports
        `finalized: False` -- so an exception escaping here loses the
        customer's webhook permanently. The push already succeeded by this
        point, so the honest report is True with the failure logged.
        """
        _rows.objects.filter.return_value.update.side_effect = RuntimeError("db gone")

        with (
            caplog.at_level(logging.ERROR, logger=hitl.logger.name),
            mock.patch.object(hitl, "_review_plugin", return_value=_plugin()),
        ):
            assert hitl.push_completed_job(_job(), {}) is True

        assert "could not record" in caplog.text
        assert "hitl_queue_class" in caplog.text


_RULES = {"conditions": [{"key": "*", "metric": "found", "op": "eq", "value": False}]}


def _gated(plugin, *, selected, reason):
    plugin.should_push_record.return_value = (selected, reason)
    return plugin


@pytest.mark.usefixtures("hitl_on")
class TestRulesDecideWhetherThePushHappens:
    """`hitl_queue_name` says where; `hitl_rules` say which.

    The evaluation itself is the review app's -- one of its three forms is a
    query-builder tree only that engine can read -- so these pin what the SEAM
    does with the answer, which is the part that can lose a review copy.
    """

    def test_a_job_with_no_rules_is_pushed_and_asks_nothing(self):
        """The behaviour `hitl_queue_name` alone has always had."""
        plugin = _plugin()
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            assert hitl.push_completed_job(_job(), {}) is True

        plugin.should_push_record.assert_not_called()
        plugin.enqueue_api_record.assert_called_once()

    def test_rules_that_select_the_job_push_it(self):
        plugin = _gated(_plugin(), selected=True, reason="matched: a.found eq False")
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            assert hitl.push_completed_job(_job(hitl_rules=_RULES), {}) is True

        plugin.enqueue_api_record.assert_called_once()

    def test_the_review_header_gets_the_reason(self):
        plugin = _gated(_plugin(), selected=True, reason="matched: a.found eq False")
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            hitl.push_completed_job(_job(hitl_rules=_RULES), {})

        kw = plugin.enqueue_api_record.call_args.kwargs
        assert kw["hitl_reason"] == "matched: a.found eq False"

    def test_a_job_with_no_rules_says_so_in_the_header(self):
        plugin = _plugin()
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            hitl.push_completed_job(_job(), {})

        kw = plugin.enqueue_api_record.call_args.kwargs
        assert kw["hitl_reason"] == hitl.NO_RULES_REASON

    def test_an_older_review_app_gets_no_reason(self):
        older = mock.MagicMock()
        older.enqueue_api_record = _without_ttl_seconds()
        with mock.patch.object(hitl, "_review_plugin", return_value=older):
            assert hitl.push_completed_job(_job(), {}) is True

        assert "hitl_reason" not in older.enqueue_api_record.call_args.kwargs

    def test_rules_that_decline_the_job_enqueue_NOTHING(self):
        """The whole point: a job the rules passed over reaches no reviewer."""
        plugin = _gated(_plugin(), selected=False, reason="no match: *.found eq False")
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            assert hitl.push_completed_job(_job(hitl_rules=_RULES), {}) is False

        plugin.enqueue_api_record.assert_not_called()

    def test_the_job_and_its_result_are_what_is_judged(self):
        plugin = _gated(_plugin(), selected=True, reason="matched")
        job = _job(hitl_rules=_RULES)
        # ONE extractor's engine blob, which is what finalize carries -- not
        # the namespaced `{"extractors": {...}}` the result endpoint serves.
        # The cloud counterpart read the namespaced shape once and declined
        # every job; leaving it here would make this file the repo's record
        # of the wrong shape.
        result = {"success": True, "keys": [{"key_path": "invoice_total"}]}
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            hitl.push_completed_job(job, result)

        # Keyword-only on both sides, so `result` and `source_id` cannot be
        # transposed -- a swap would type-check and quietly judge the job id.
        plugin.should_push_record.assert_called_once_with(
            rules=_RULES, result=result, source_id=str(job.id)
        )

    def test_a_declined_job_is_still_not_a_failure(self, caplog):
        """INFO, not WARNING or ERROR: a rule declining a job is it working."""
        plugin = _gated(_plugin(), selected=False, reason="no match: *.found eq False")
        with (
            caplog.at_level(logging.INFO, logger=hitl.logger.name),
            mock.patch.object(hitl, "_review_plugin", return_value=plugin),
        ):
            hitl.push_completed_job(_job(hitl_rules=_RULES), {})

        assert "was not pushed" in caplog.text
        assert [r for r in caplog.records if r.levelno > logging.INFO] == []


@pytest.mark.usefixtures("hitl_on")
class TestTheDecisionIsRecorded:
    """Why this job was pushed, or was not, outlives the log line.

    A caller asking "why was my document not reviewed?" reads the decision
    TEXT, not which fields are present -- a push whose review app returns no
    queue class also stores a decision alone. See `docs/agent-kv-api.md` §3d.
    """

    def test_a_decline_records_the_reason_and_no_class(self, _rows):
        plugin = _gated(_plugin(), selected=False, reason="no match: *.found eq False")
        job = _job(hitl_rules=_RULES)
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            hitl.push_completed_job(job, {})

        _rows.objects.filter.return_value.update.assert_called_once_with(
            hitl_push_decision="no match: *.found eq False", hitl_pushed=False
        )
        assert job.hitl_push_decision == "no match: *.found eq False"

    def test_a_decline_with_no_reason_still_records_something(self, _rows):
        """`_record` drops falsy fields, so an empty reason would write NOTHING.

        The row would then carry neither field, which the API documents as
        "no rules were sent" -- the one thing it does not mean.
        """
        plugin = _gated(_plugin(), selected=False, reason="")
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            hitl.push_completed_job(_job(hitl_rules=_RULES), {})

        written = _rows.objects.filter.return_value.update.call_args.kwargs
        assert written["hitl_push_decision"]

    def test_a_push_records_the_reason_WITH_the_class(self, _rows):
        plugin = _gated(_plugin(), selected=True, reason="matched: a.found eq False")
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            hitl.push_completed_job(_job(hitl_rules=_RULES), {})

        _rows.objects.filter.return_value.update.assert_called_once_with(
            hitl_queue_class=_RESERVED_CLASS,
            hitl_push_decision="matched: a.found eq False",
            hitl_pushed=True,
        )

    def test_a_job_with_no_rules_records_no_decision(self, _rows):
        """A caller who named a queue and no rules sees what they saw before."""
        with mock.patch.object(hitl, "_review_plugin", return_value=_plugin()):
            hitl.push_completed_job(_job(), {})

        _rows.objects.filter.return_value.update.assert_called_once_with(
            hitl_queue_class=_RESERVED_CLASS, hitl_pushed=True
        )

    def test_the_truncation_tracks_the_column_not_a_constant(self):
        """Asserting `len == _DECISION_MAX` is true for ANY value of it.

        Raise the constant above `max_length` and the old assertion stayed
        green while production hit the `DataError` the truncation exists to
        avoid -- and because both columns are written in one `_record` call,
        that swallowed error loses `hitl_queue_class` too.
        """
        from agent_kv.models import AgentKVJob

        column = AgentKVJob._meta.get_field("hitl_push_decision").max_length
        assert hitl._DECISION_MAX == column

    def test_the_reason_is_truncated_to_the_column(self, _rows):
        """Its text is built from the caller's own rule values."""
        plugin = _gated(_plugin(), selected=False, reason="k" * 5000)
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            hitl.push_completed_job(_job(hitl_rules=_RULES), {})

        written = _rows.objects.filter.return_value.update.call_args.kwargs
        assert len(written["hitl_push_decision"]) == hitl._DECISION_MAX

    def test_a_failing_decision_write_does_not_escape(self, _rows, caplog):
        """Same rule as the class write: the terminal webhook outranks it."""
        _rows.objects.filter.return_value.update.side_effect = RuntimeError("db gone")
        plugin = _gated(_plugin(), selected=False, reason="no match")
        with (
            caplog.at_level(logging.ERROR, logger=hitl.logger.name),
            mock.patch.object(hitl, "_review_plugin", return_value=plugin),
        ):
            assert hitl.push_completed_job(_job(hitl_rules=_RULES), {}) is False

        assert "could not record" in caplog.text


@pytest.mark.usefixtures("hitl_on")
class TestTheGateFailsOpen:
    """A broken gate pushes the job rather than dropping the review copy.

    Recoverable in one direction only: a reviewer seeing a document they did
    not need to see costs them a click, and a document that needed review and
    never arrived is gone. (A malformed `rule_json` is NOT this case -- that is
    the caller's own input, and the evaluator answers for it on its own terms.)
    """

    @pytest.mark.parametrize("pair", ["bool", "str"], ids=["bool-raises", "str-raises"])
    def test_a_return_whose_coercion_RAISES_still_pushes(self, pair):
        """`bool()` and `str()` are not total, which is why they are guarded.

        The pair comes from the review app, so either half can be an object
        whose coercion raises -- a lazy proxy, a reason object over a broken
        translation. Hoisting either call out of the `try` lets that escape
        `push_completed_job`, and `FinalizeView.post` queues the terminal
        webhook only AFTER this returns: the caller's webhook is then lost
        for good, which is the one loss this module exists to prevent.

        Only ONE half is hostile per case, deliberately. With both hostile,
        `str(reason or "")` truth-tests the reason and re-enters the guard,
        so `bool(selected)` -> `selected` survives -- measured, it did.
        """

        class _RaisesOnBool:
            def __bool__(self):
                raise RuntimeError("cannot truth-test")

        class _RaisesOnStr:
            def __bool__(self):
                return True

            def __str__(self):
                raise RuntimeError("cannot render")

        returned = (
            (_RaisesOnBool(), "matched: a.found eq False")
            if pair == "bool"
            else (True, _RaisesOnStr())
        )
        plugin = _plugin()
        plugin.should_push_record.return_value = returned
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            assert hitl.push_completed_job(_job(hitl_rules=_RULES), {}) is True

        plugin.enqueue_api_record.assert_called_once()

    def test_a_non_string_reason_is_STRINGIFIED_not_stored_raw(self, _rows):
        """`str()` is not only there to be total; it also coerces.

        A truthy, sliceable non-string -- a list, a str subclass -- survives
        `(reason or "")[:512]` unchanged and reaches a `CharField` as itself.
        Dropping the `str()` call still fails open for the unsliceable case,
        so the push-happened assertion above cannot see it; the stored TYPE
        is what distinguishes the two.
        """
        plugin = _plugin()
        plugin.should_push_record.return_value = (True, ["matched: a.found eq False"])
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            assert hitl.push_completed_job(_job(hitl_rules=_RULES), {}) is True

        written = _rows.objects.filter.return_value.update.call_args.kwargs
        assert isinstance(written["hitl_push_decision"], str)

    def test_an_evaluator_that_raises_still_pushes(self, caplog):
        plugin = _plugin()
        plugin.should_push_record.side_effect = RuntimeError("engine is down")
        with (
            caplog.at_level(logging.ERROR, logger=hitl.logger.name),
            mock.patch.object(hitl, "_review_plugin", return_value=plugin),
        ):
            assert hitl.push_completed_job(_job(hitl_rules=_RULES), {}) is True

        plugin.enqueue_api_record.assert_called_once()
        assert "could not be evaluated" in caplog.text

    def test_the_fail_open_is_recorded_as_such(self, _rows):
        """So a reviewer is not left reading it as a rule that matched."""
        plugin = _plugin()
        plugin.should_push_record.side_effect = RuntimeError("engine is down")
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            hitl.push_completed_job(_job(hitl_rules=_RULES), {})

        written = _rows.objects.filter.return_value.update.call_args.kwargs
        assert written["hitl_push_decision"] == (
            "rules could not be evaluated; pushed anyway"
        )

    def test_reading_the_rules_off_the_job_is_inside_the_guard_too(self):
        """Not only the evaluator call: the attribute read is guarded as well.

        Moved outside the `try` it reads identically and passes every other
        test in this file -- and an exception from the row then escapes
        `push_completed_job`, past the terminal webhook the caller queues after
        it returns. `TestPushNeverFailsTheJob` makes the same point for the
        record build; this makes it for the gate.
        """

        class _JobWithABrokenRow:
            id = "11111111-2222-3333-4444-555555555555"
            hitl_queue_name = "high-value-invoices"
            organization = _Org()
            input_ref = "x/input.pdf"
            input_name = ""
            status = "COMPLETED"
            extractor = "kv"
            custom_data = None
            tags = None
            api_key_id = None

            @property
            def hitl_rules(self):
                raise RuntimeError("deferred field is not loaded")

        plugin = _plugin()
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            assert hitl.push_completed_job(_JobWithABrokenRow(), {}) is True

        plugin.enqueue_api_record.assert_called_once()

    def test_an_older_review_app_without_the_gate_still_pushes(self):
        """`should_push_record` is new. Its absence must not lose a push.

        The two sides ship in one image, so this is a safety net rather than a
        supported configuration -- but the net is one `AttributeError` wide.
        """
        plugin = _plugin()
        del plugin.should_push_record
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            assert hitl.push_completed_job(_job(hitl_rules=_RULES), {}) is True

        plugin.enqueue_api_record.assert_called_once()


@pytest.mark.usefixtures("hitl_on")
class TestWhatTheRecordCarries:
    """Two things the review app cannot work out for itself."""

    def test_the_submitting_key_is_recorded_on_the_pushed_record(self):
        """Every key in an organisation shares one reserved workflow.

        So the queue class cannot tell two keys apart, and per-key review
        rules make "which key sent this?" a question a reviewer will ask.
        """
        key_id = uuid.UUID("7c9e1a2b-3d4e-4f50-8a61-b2c3d4e5f607")
        plugin = _plugin()
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            hitl.push_completed_job(_job(api_key_id=key_id), {})

        metadata = plugin.enqueue_api_record.call_args.kwargs["metadata"]
        assert metadata["agent_kv_key_id"] == str(key_id)
        assert metadata["job_id"] == "11111111-2222-3333-4444-555555555555"

    def test_a_job_whose_key_was_deleted_carries_no_key_id(self):
        """`AgentKVJob.api_key` is SET_NULL, so this is a real row state."""
        plugin = _plugin()
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            hitl.push_completed_job(_job(), {})

        metadata = plugin.enqueue_api_record.call_args.kwargs["metadata"]
        assert metadata["agent_kv_key_id"] == ""


@pytest.mark.usefixtures("hitl_on")
class TestAPushWithNoReadBackCoordinate:
    """A successful push the caller cannot address, and could not detect.

    The review app may return a record without a `queue_class`. The push
    succeeded, so the job is in a reviewer's queue -- but the caller gets no
    coordinate, and before this there was no log line either: the previous
    revision's `if queue_class:` guard skipped the whole block, so this
    outcome was silent on both sides.
    """

    def test_it_is_logged_at_ERROR_ONCE_PER_PROCESS(self, caplog):
        """Once, not once per job.

        A review app that returns no class returns none for every job, so an
        unguarded line here is one Sentry event per finalize -- the fault
        `_MISSING_LOGGED` beside it exists for. Three pushes, one line.
        """
        plugin = _plugin(returns={"queue_name": "review_queue_org_abc123_x:q"})
        with (
            caplog.at_level(logging.ERROR, logger=hitl.logger.name),
            mock.patch.object(hitl, "_review_plugin", return_value=plugin),
        ):
            for _ in range(3):
                assert hitl.push_completed_job(_job(), {}) is True

        assert caplog.text.count("returned no queue class") == 1

    def test_a_normal_push_logs_no_such_error(self, caplog):
        with (
            caplog.at_level(logging.ERROR, logger=hitl.logger.name),
            mock.patch.object(hitl, "_review_plugin", return_value=_plugin()),
        ):
            hitl.push_completed_job(_job(), {})

        assert "returned no queue class" not in caplog.text


@pytest.mark.usefixtures("hitl_on")
class TestARepeatingEvaluatorFailureIsNotAnEventPerJob:
    """A broken evaluator breaks for every job, not one.

    `_MISSING_LOGGED` two functions away exists for exactly this: an
    unguarded `logger.exception` on a per-finalize path is one Sentry event
    per request.
    """

    def _push_failing(self, caplog, exc):
        plugin = _plugin()
        plugin.should_push_record.side_effect = exc
        with (
            caplog.at_level(logging.WARNING, logger=hitl.logger.name),
            mock.patch.object(hitl, "_review_plugin", return_value=plugin),
        ):
            hitl.push_completed_job(_job(hitl_rules=_RULES), {})

    def test_the_first_failure_is_an_ERROR_and_the_second_is_not(self, caplog):
        self._push_failing(caplog, RuntimeError("engine down"))
        self._push_failing(caplog, RuntimeError("engine down"))

        levels = [r.levelno for r in caplog.records]
        assert levels.count(logging.ERROR) == 1
        assert logging.WARNING in levels

    def test_a_DIFFERENT_fault_still_reports_at_ERROR(self, caplog):
        """A new fault must not hide behind an earlier one."""
        self._push_failing(caplog, RuntimeError("engine down"))
        self._push_failing(caplog, ValueError("something else entirely"))

        assert len([r for r in caplog.records if r.levelno == logging.ERROR]) == 2

    def test_a_SAME_TYPE_different_fault_still_reports_at_ERROR(self, caplog):
        """The property keying on a type name alone does NOT have.

        `AttributeError` from a plugin predating the gate and `AttributeError`
        from one job's odd result shape are different faults. Suppressing the
        second behind the first hides it for the process's life, and the
        earlier version of this test could not tell: it used two different
        TYPES, which type-name keying already distinguishes.
        """
        self._push_failing(caplog, AttributeError("no attribute 'should_push_record'"))
        self._push_failing(caplog, AttributeError("'NoneType' has no attribute 'get'"))

        assert len([r for r in caplog.records if r.levelno == logging.ERROR]) == 2

    def test_the_suppressed_line_still_carries_the_exception(self, caplog):
        """A repeat with no message and no traceback is not diagnosable."""
        self._push_failing(caplog, RuntimeError("engine down"))
        self._push_failing(caplog, RuntimeError("engine down"))

        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert warnings and "engine down" in warnings[-1].getMessage()


@pytest.mark.usefixtures("hitl_on")
class TestAStrangeReturnFromTheReviewApp:
    """The argument is built in `push_completed_job`'s frame, not `_record`'s.

    So a truthy non-dict return would raise OUTSIDE every guard, past the
    terminal webhook the caller queues after this returns. The guard is one
    `isinstance`; reverting it to the previous `(pushed or {}).get(...)` is
    the plausible future simplification, and nothing caught that.
    """

    @pytest.mark.parametrize("weird", [["queue_class"], "queue_class", 1, True])
    def test_a_truthy_non_dict_return_does_not_escape(self, weird):
        plugin = _plugin(returns=weird)
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            assert hitl.push_completed_job(_job(), {}) is True


@pytest.mark.usefixtures("hitl_on")
class TestEmptyReasonFallbacks:
    """An evaluator that selects or declines without saying why.

    The paired evaluator always prefixes its reason, so these cover a review
    app older than the gate -- the configuration
    `test_an_older_review_app_without_the_gate_still_pushes` covers for the
    missing-attribute case.
    """

    def test_a_selected_job_with_no_reason_records_the_matched_prefix(self, _rows):
        plugin = _plugin()
        _gated(plugin, selected=True, reason="")
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            assert (
                hitl.push_completed_job(_job(hitl_rules={"rule_json": {"id": "r"}}), {})
                is True
            )

        written = _rows.objects.filter.return_value.update.call_args.kwargs
        assert written["hitl_push_decision"] == "matched: no reason given"

    def test_a_declined_job_with_no_reason_records_the_no_match_prefix(self, _rows):
        plugin = _plugin()
        _gated(plugin, selected=False, reason="")
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            assert (
                hitl.push_completed_job(_job(hitl_rules={"rule_json": {"id": "r"}}), {})
                is False
            )

        written = _rows.objects.filter.return_value.update.call_args.kwargs
        assert written["hitl_push_decision"] == "no match: no reason given"

    def test_a_job_that_sent_no_rules_still_records_nothing(self, _rows):
        """The fallback must not fire here.

        An absent decision is what the API documents as "no rules were sent",
        so a job that sent none must leave the field alone rather than
        claiming a match.
        """
        plugin = _plugin()
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            assert hitl.push_completed_job(_job(), {}) is True

        written = _rows.objects.filter.return_value.update.call_args.kwargs
        assert "hitl_push_decision" not in written


@pytest.mark.usefixtures("hitl_on")
class TestSuppressionCeilings:
    def test_the_eval_failure_set_stops_growing(self, caplog):
        """Its key is an evaluator's message -- not a vocabulary we control.

        Past the ceiling the set stops admitting keys and every further
        failure logs at WARNING, so the fault is still visible but the set
        cannot be grown without bound from outside.
        """
        plugin = _plugin()
        with (
            mock.patch.object(hitl, "_review_plugin", return_value=plugin),
            mock.patch.object(hitl, "_SUPPRESS_MAX", 3),
            caplog.at_level(logging.WARNING, logger=hitl.logger.name),
        ):
            for n in range(10):
                plugin.should_push_record.side_effect = RuntimeError(f"fault {n}")
                hitl.push_completed_job(_job(hitl_rules={"rule_json": {"id": "r"}}), {})

        assert len(hitl._EVAL_FAILED_LOGGED) == 3
        assert len([r for r in caplog.records if r.levelno == logging.ERROR]) == 3
        assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 7

    def test_the_no_class_set_stops_growing(self, caplog):
        """Keyed on the caller's own queue name, so the same applies."""
        plugin = _plugin(returns={"queue_name": "q"})
        with (
            mock.patch.object(hitl, "_review_plugin", return_value=plugin),
            mock.patch.object(hitl, "_SUPPRESS_MAX", 2),
            caplog.at_level(logging.WARNING, logger=hitl.logger.name),
        ):
            for n in range(6):
                hitl.push_completed_job(_job(queue=f"queue-{n}"), {})

        assert len(hitl._NO_CLASS_LOGGED) == 2

    def test_a_repeat_no_class_still_names_the_job(self, caplog):
        """Downgraded, not dropped.

        The missing-plugin line carries no per-job payload, so suppressing it
        outright loses nothing. This one names the job, and dropping it would
        leave jobs 2..N with no record of the outcome anywhere -- the class is
        absent from the row too, because `_record` filters falsy fields.
        """
        plugin = _plugin(returns={"queue_name": "q"})
        with (
            mock.patch.object(hitl, "_review_plugin", return_value=plugin),
            caplog.at_level(logging.WARNING, logger=hitl.logger.name),
        ):
            hitl.push_completed_job(_job(), {})
            hitl.push_completed_job(_job(), {})

        levels = [r.levelno for r in caplog.records if "no queue class" in r.message]
        assert levels == [logging.ERROR, logging.WARNING]
        assert all("job %s" in r.msg for r in caplog.records if "no queue" in r.message)


@pytest.mark.usefixtures("hitl_on")
class TestRulesGateAvailable:
    def test_it_is_false_without_the_review_app(self):
        with mock.patch.object(hitl, "_review_plugin", return_value=None):
            assert hitl.rules_gate_available() is False

    def test_it_is_false_for_an_app_that_predates_the_gate(self):
        older = mock.MagicMock(spec=["enqueue_api_record"])
        with mock.patch.object(hitl, "_review_plugin", return_value=older):
            assert hitl.rules_gate_available() is False

    def test_it_is_true_for_the_paired_app(self):
        with mock.patch.object(hitl, "_review_plugin", return_value=_plugin()):
            assert hitl.rules_gate_available() is True


@pytest.mark.usefixtures("hitl_on")
class TestTheResolvedTtlReachesThePush:
    """The whole `ttl_hours` chain was inert, and nothing noticed.

    The endpoint accepted it, the screen saved it, `resolve()` returned it and
    the job row recorded it -- and the push passed no TTL, so every review
    record took the organisation-wide default. A retention control that
    reports success and has no effect is worse than an absent one.
    """

    def test_a_configured_lifetime_is_passed_in_SECONDS(self):
        """The row stores HOURS; the review app's parameter is SECONDS.

        The obvious one-line wiring (`ttl_seconds=job.hitl_ttl_hours`) turns
        48 hours into 48 seconds, and the clamp on the other side cannot
        catch it -- 48 is inside the valid range. The review copy would
        expire within a minute.
        """
        plugin = _plugin()
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            hitl.push_completed_job(_job(hitl_ttl_hours=48), {})

        assert plugin.enqueue_api_record.call_args.kwargs["ttl_seconds"] == 48 * 3600

    def test_no_configured_lifetime_passes_nothing(self):
        """So the review app applies its own org-wide setting, as it did."""
        plugin = _plugin()
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            hitl.push_completed_job(_job(), {})

        assert "ttl_seconds" not in plugin.enqueue_api_record.call_args.kwargs

    def test_a_review_app_that_cannot_take_one_still_gets_the_push(self, caplog):
        """Degrade, never drop.

        Handing an unexpected keyword to an older review app raises
        `TypeError` inside the push, which the guard around it would read as
        a failed push and DROP the review copy. A longer-lived record is
        recoverable; a missing one is not.
        """
        older = mock.MagicMock()
        older.enqueue_api_record = _without_ttl_seconds()
        with (
            mock.patch.object(hitl, "_review_plugin", return_value=older),
            caplog.at_level(logging.WARNING, logger=hitl.logger.name),
        ):
            assert hitl.push_completed_job(_job(hitl_ttl_hours=48), {}) is True

        assert "ttl_seconds" not in older.enqueue_api_record.call_args.kwargs
        assert "does not accept one" in caplog.text


@pytest.mark.usefixtures("hitl_on")
class TestRawViewGetsTheOcrText:
    """The OCR text reaches the push as `extracted_text`, for Raw View."""

    def test_the_text_goes_as_extracted_text(self):
        plugin = _plugin()
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            hitl.push_completed_job(_job(), {}, review_text="L1:    Pasta COA")

        assert (
            plugin.enqueue_api_record.call_args.kwargs["extracted_text"]
            == "L1:    Pasta COA"
        )

    def test_no_text_means_no_keyword(self):
        plugin = _plugin()
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            hitl.push_completed_job(_job(), {})

        assert "extracted_text" not in plugin.enqueue_api_record.call_args.kwargs

    def test_no_text_is_logged_for_each_job(self, caplog):
        plugin = _plugin()
        first, second = _job(), _job()
        second.id = "99999999-2222-3333-4444-555555555555"
        with (
            mock.patch.object(hitl, "_review_plugin", return_value=plugin),
            caplog.at_level(logging.INFO, logger=hitl.logger.name),
        ):
            hitl.push_completed_job(first, {})
            hitl.push_completed_job(second, {})

        logged = [
            r.getMessage() for r in caplog.records if "has no OCR text" in r.getMessage()
        ]
        assert logged == [
            f"agentic-extract: job {first.id} has no OCR text; its review record "
            "opens without Raw View",
            f"agentic-extract: job {second.id} has no OCR text; its review record "
            "opens without Raw View",
        ]

    def test_a_review_app_that_cannot_take_it_still_gets_the_push(self):
        older = mock.MagicMock()
        older.enqueue_api_record = _without_ttl_seconds()
        with mock.patch.object(hitl, "_review_plugin", return_value=older):
            assert hitl.push_completed_job(_job(), {}, review_text="L1:    a") is True

        assert "extracted_text" not in older.enqueue_api_record.call_args.kwargs

    def test_a_review_app_that_cannot_take_it_is_logged(self, caplog):
        older = mock.MagicMock()
        older.enqueue_api_record = _without_ttl_seconds()
        hitl._MISSING_LOGGED.discard("text")
        hitl._MISSING_LOGGED.add(
            "file"
        )  # the file_content warning must not silence this one
        with (
            mock.patch.object(hitl, "_review_plugin", return_value=older),
            caplog.at_level(logging.WARNING, logger=hitl.logger.name),
        ):
            hitl.push_completed_job(_job(), {}, review_text="L1:    a")
            hitl.push_completed_job(_job(), {}, review_text="L1:    a")

        assert caplog.text.count("opens without Raw View") == 1


class TestPopReviewText:
    def test_it_is_removed_from_the_result_and_returned(self):
        result = {"record": {}, "_review_text": "L1:    a"}

        assert hitl.pop_review_text(result) == "L1:    a"
        assert result == {"record": {}}

    @pytest.mark.parametrize(
        "result", [{}, None, {"_review_text": "  "}, {"_review_text": 3}]
    )
    def test_nothing_usable_is_none(self, result):
        assert hitl.pop_review_text(result) is None
        assert "_review_text" not in (result or {})

    def test_a_value_that_is_not_text_is_logged_by_type(self, caplog):
        with caplog.at_level(logging.WARNING, logger=hitl.logger.name):
            assert hitl.pop_review_text({"_review_text": ["L1:    a"]}, "job-7") is None

        assert "job job-7 review text arrived as list" in caplog.text
        assert "L1:" not in caplog.text

    def test_nul_is_removed(self):
        assert hitl.pop_review_text({"_review_text": "L1:    a\x00b"}) == "L1:    ab"

    def test_a_lone_surrogate_is_replaced(self):
        text = hitl.pop_review_text({"_review_text": "L1:    a\ud800b"})

        assert text == "L1:    a?b"
        text.encode("utf-8")


# The app that predates `hitl_packet_id` is the same spelled-out original
# signature `_without_ttl_seconds` already builds -- one entry point that takes
# neither parameter -- so this is an alias rather than a second copy. The name
# is kept because it says which probe the test below is about; the fake also
# lacks `ttl_seconds`, which these tests do not exercise (`hitl_ttl_hours` is
# None on `_job`).
_without_packet_id = _without_ttl_seconds


@pytest.mark.usefixtures("hitl_on")
class TestANamedPacketIsAnUnconditionalPush:
    """`hitl_packet_id` beats the queue name and the rules.

    The same precedence the API-deployment endpoint enforces, whose first
    branch is "packet_id takes precedence - always push to packet queue".
    """

    def test_a_packet_reaches_the_review_app(self):
        plugin = _plugin()
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            assert hitl.push_completed_job(_job(hitl_packet_id="pkt_4f2a"), {}) is True

        assert plugin.enqueue_api_record.call_args.kwargs["hitl_packet_id"] == "pkt_4f2a"

    def test_a_packet_with_no_queue_still_pushes(self):
        # The gate at the top of the push used to be "no queue name, no push".
        plugin = _plugin()
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            job = _job(queue="", hitl_packet_id="pkt_4f2a")
            assert hitl.push_completed_job(job, {}) is True

        kwargs = plugin.enqueue_api_record.call_args.kwargs
        assert kwargs["hitl_packet_id"] == "pkt_4f2a"
        # Sent empty rather than omitted: it is a required parameter of the
        # entry point, and omitting it would be a `TypeError` inside the push.
        assert kwargs["hitl_queue_name"] == ""

    def test_neither_a_queue_nor_a_packet_is_still_a_silent_no_op(self):
        plugin = _plugin()
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            assert hitl.push_completed_job(_job(queue="", hitl_packet_id=""), {}) is False

        assert not plugin.enqueue_api_record.called

    def test_the_rules_gate_is_not_consulted_at_all(self):
        # Rules beside a packet are refused at submit and dropped by the
        # resolver, so a row carrying both is already a defect -- the packet
        # must still win rather than letting a stale rule decline the push.
        plugin = _plugin()
        plugin.should_push_record.return_value = (False, "no match: never")
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            job = _job(hitl_packet_id="pkt_4f2a", hitl_rules={"mode": "all"})
            assert hitl.push_completed_job(job, {}) is True

        assert not plugin.should_push_record.called

    def test_the_recorded_reason_says_why_it_was_reviewed(self, _rows):
        plugin = _plugin()
        with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
            hitl.push_completed_job(_job(hitl_packet_id="pkt_4f2a"), {})

        written = _rows.objects.filter.return_value.update.call_args.kwargs
        # Not empty: `_record` drops falsy fields, and an absent decision is
        # documented as "no rules were sent" -- true here, and useless.
        assert written["hitl_push_decision"] == hitl.PACKET_REASON
        assert written["hitl_pushed"] is True

    def test_a_packet_push_with_no_queue_class_is_not_an_error(self, caplog):
        # The packet IS the read-back coordinate and the caller already holds
        # it, so complaining would be one ERROR per packet push.
        plugin = _plugin(returns={"ok": True})
        with (
            mock.patch.object(hitl, "_review_plugin", return_value=plugin),
            caplog.at_level(logging.ERROR, logger=hitl.logger.name),
        ):
            assert hitl.push_completed_job(_job(hitl_packet_id="pkt_4f2a"), {}) is True

        assert "returned no queue class" not in caplog.text


@pytest.mark.usefixtures("hitl_on")
class TestAFailedPushSaysWhy:
    """`hitl_pushed: false` alone gives the caller nothing to act on."""

    def test_a_packet_that_did_not_take_the_document(self, _rows):
        plugin = _plugin()
        plugin.enqueue_api_record.side_effect = RuntimeError("internal detail")
        with (
            mock.patch.object(hitl, "_review_plugin", return_value=plugin),
            mock.patch.object(hitl.transaction, "atomic"),
            mock.patch.object(hitl, "AgentKVJobLog") as log,
        ):
            job = _job(hitl_packet_id="pkt_missing")
            assert hitl.push_completed_job(job, {}) is False

        written = _rows.objects.filter.return_value.update.call_args.kwargs
        assert written["hitl_pushed"] is False
        assert "packet 'pkt_missing' did not take" in written["hitl_push_decision"]
        assert "internal detail" not in written["hitl_push_decision"]
        line = log.objects.create.call_args.kwargs
        assert line["message"] == written["hitl_push_decision"]
        assert line["level"] == "WARN"

    def test_review_turned_off_since_the_submit(self, _rows, settings):
        settings.AGENT_KV_HITL_ENABLED = False
        assert hitl.push_completed_job(_job(), {}) is False
        written = _rows.objects.filter.return_value.update.call_args.kwargs
        assert "turned off" in written["hitl_push_decision"]

    def test_no_review_app(self, _rows):
        with mock.patch.object(hitl, "_review_plugin", return_value=None):
            assert hitl.push_completed_job(_job(), {}) is False
        written = _rows.objects.filter.return_value.update.call_args.kwargs
        assert "not installed" in written["hitl_push_decision"]

    def test_a_log_that_cannot_be_written_does_not_escape(self, _rows):
        plugin = _plugin()
        plugin.enqueue_api_record.side_effect = RuntimeError("queue is down")
        with (
            mock.patch.object(hitl, "_review_plugin", return_value=plugin),
            mock.patch.object(hitl.transaction, "atomic", side_effect=RuntimeError),
        ):
            assert hitl.push_completed_job(_job(), {}) is False


@pytest.mark.usefixtures("hitl_on")
class TestAReviewAppThatCannotRouteAPacket:
    """Degrading a packet away is NOT like degrading a TTL away.

    A dropped TTL leaves a longer-lived record; a dropped packet leaves the
    record in the wrong place, or nowhere at all.
    """

    def test_it_falls_back_to_the_queue_when_there_is_one(self, caplog, _rows):
        older = mock.MagicMock()
        older.enqueue_api_record = _without_packet_id()
        with (
            mock.patch.object(hitl, "_review_plugin", return_value=older),
            caplog.at_level(logging.WARNING, logger=hitl.logger.name),
        ):
            job = _job(queue="high-value-invoices", hitl_packet_id="pkt_4f2a")
            assert hitl.push_completed_job(job, {}) is True

        kwargs = older.enqueue_api_record.call_args.kwargs
        assert "hitl_packet_id" not in kwargs
        assert kwargs["hitl_queue_name"] == "high-value-invoices"
        assert "cannot route" in caplog.text

        # THE DURABLE RECORD, not just the log line. This is the success branch,
        # so the caller got `hitl_pushed: true` and has no other way to learn
        # their packet was dropped and the job routed elsewhere -- and the log
        # line is gone by the time they ask. The sibling test below asserts this
        # for the refusal branch; asserting it only there left the silently
        # succeeding path, which is the one a caller actually hits, uncovered.
        written = _rows.objects.filter.return_value.update.call_args.kwargs
        assert written["hitl_pushed"] is True
        decision = written["hitl_push_decision"]
        assert "pkt_4f2a" in decision, "the dropped packet is not named"
        assert "could not be routed" in decision
        assert "high-value-invoices" in decision, "the queue used instead"
        assert len(decision) <= 512, "the column is CharField(max_length=512)"

    def test_it_refuses_to_push_when_the_packet_was_the_only_destination(
        self, caplog, _rows
    ):
        older = mock.MagicMock()
        older.enqueue_api_record = _without_packet_id()
        with (
            mock.patch.object(hitl, "_review_plugin", return_value=older),
            caplog.at_level(logging.ERROR, logger=hitl.logger.name),
        ):
            job = _job(queue="", hitl_packet_id="pkt_4f2a")
            assert hitl.push_completed_job(job, {}) is False

        assert not older.enqueue_api_record.called
        assert "no review record was created" in caplog.text
        # The outcome is on the row, because the log line is gone by the time
        # a caller asks why their document was not reviewed.
        written = _rows.objects.filter.return_value.update.call_args.kwargs
        assert written["hitl_pushed"] is False
        # And the REASON, not just the outcome. A validated 202 promised this
        # caller a review; `hitl_pushed=False` alone is indistinguishable from
        # rules having declined the job, so the text is the only thing that
        # tells them a packet could not be routed and no queue was named.
        decision = written["hitl_push_decision"]
        assert "no review record" in decision
        assert "could not be routed" in decision
        assert "no queue was named" in decision
        assert len(decision) <= 512, "the column is CharField(max_length=512)"

    def test_a_long_rules_reason_under_the_prefix_still_fits_the_column(self, _rows):
        """The fallback prefix and a full-length rules reason must fit together.

        Both are present at once because dropping the packet clears
        `packet_kwarg`, so the rules gate runs after all. The sibling above
        carries no rules, so its length assertion covers the prefix alone.
        """
        older = mock.MagicMock()
        older.enqueue_api_record = _without_packet_id()
        older.should_push_record.return_value = (True, "matched: " + "x" * 600)
        with mock.patch.object(hitl, "_review_plugin", return_value=older):
            job = _job(
                queue="high-value-invoices",
                hitl_packet_id="pkt_4f2a",
                hitl_rules={"mode": "all"},
            )
            assert hitl.push_completed_job(job, {}) is True

        written = _rows.objects.filter.return_value.update.call_args.kwargs
        assert written["hitl_pushed"] is True
        decision = written["hitl_push_decision"]
        assert len(decision) <= 512, "the column is CharField(max_length=512)"
        assert decision.startswith("packet 'pkt_4f2a' could not be routed")

@pytest.mark.parametrize(
    ("input_name", "shown"),
    [
        ("COA 42.pdf", "COA 42.pdf"),
        ("", "11111111-2222-3333-4444-555555555555.pdf"),
    ],
    ids=["named", "stored-before-the-column"],
)
def test_the_review_record_shows_the_callers_file_name(hitl_on, input_name, shown):
    plugin = _plugin()
    with mock.patch.object(hitl, "_review_plugin", return_value=plugin):
        hitl.push_completed_job(_job(input_name=input_name), {})

    assert plugin.enqueue_api_record.call_args.kwargs["document_name"] == shown
