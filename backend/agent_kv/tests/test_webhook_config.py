"""The per-key webhook setting, against real rows.

DB-backed, so ``TestCase`` and the integration tier: what is encrypted, what
reaches the queue table and which jobs have a webhook are all properties of
stored rows.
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

from account_v2.models import Organization, User  # noqa: E402
from django.db import connection  # noqa: E402
from django.test import TestCase, override_settings  # noqa: E402
from pg_queue.models import PgQueueMessage  # noqa: E402
from rest_framework.test import APIRequestFactory, force_authenticate  # noqa: E402
from utils.user_context import UserContext  # noqa: E402

from agent_kv import dispatch, maintenance, multi  # noqa: E402
from agent_kv import execution_views as ev  # noqa: E402
from agent_kv import internal_views as iv  # noqa: E402
from agent_kv.models import (  # noqa: E402
    AgentKVJob,
    AgentKVKey,
    AgentKVWebhookConfig,
    JobStatus,
)
from agent_kv.tests.test_multi_extractor import MultiExtractorTestCase  # noqa: E402
from agent_kv.webhook_config_views import AgentKVWebhookConfigView  # noqa: E402

URL = "https://hook.example/akv"
TOKEN = "tok-5up3r-s3cret"  # gitleaks:allow
BEARER = {"url": URL, "authorization_type": "BEARER", "authorization_key": TOKEN}


def _raw_secret(config_id) -> bytes | None:
    """The column as stored, past the field's decryption."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT authorization_secret FROM agent_kv_webhook_config WHERE id = %s",
            [str(config_id)],
        )
        value = cursor.fetchone()[0]
    return None if value is None else bytes(value)


def _refused(response) -> list[str]:
    """The fields a 400 names."""
    return [error["attr"] for error in response.data["errors"]]


class WebhookConfigTestCase(TestCase):
    @pytest.fixture(autouse=True)
    def _capture_logs(self, caplog):
        caplog.set_level(logging.DEBUG)
        self.caplog = caplog

    def setUp(self):
        self.org = Organization.objects.create(
            display_name="Acme", organization_id="org_acme", name="acme"
        )
        self.user = User.objects.create(username="u", email="u@example.com", user_id="u")
        self.key = AgentKVKey.objects.create(name="k", organization=self.org)
        self._as_org(self.org)
        self.role = "admin"
        controller = mock.patch(
            "platform_api.permissions.AuthenticationController"
        ).start()
        controller.return_value.is_admin_by_role.side_effect = lambda _: (
            self.role == "admin"
        )
        self.addCleanup(mock.patch.stopall)
        self.addCleanup(UserContext.set_organization_identifier, None)

    @staticmethod
    def _as_org(org):
        UserContext.set_organization_identifier(org.organization_id)

    def call(self, method, data=None, *, key=None, user=True):
        request = getattr(APIRequestFactory(), method)("/x", data, format="json")
        if user:
            force_authenticate(request, user=self.user)
        return AgentKVWebhookConfigView.as_view()(request, pk=(key or self.key).id)

    def saved(self):
        return AgentKVWebhookConfig.objects.get(key=self.key)

    def target(self, job, org_id=None):
        request = APIRequestFactory().post(
            "/x", {"org_id": str(org_id or self.org.id)}, format="json"
        )
        return iv.WebhookTargetView.as_view()(request, job_id=job.id)

    def job(self, **over):
        return AgentKVJob.objects.create(
            **{
                "api_key": self.key,
                "organization": self.org,
                "extractor": "kv",
                "status": JobStatus.RUNNING,
                **over,
            }
        )


class TestTheSetting(WebhookConfigTestCase):
    def test_a_key_without_one_reads_as_empty(self):
        out = self.call("get")

        assert out.status_code == 200
        assert out.data == {
            "url": "",
            "authorization_type": "BEARER",
            "authorization_header": "",
            "authorization_key_set": False,
        }

    def test_the_token_is_never_returned_or_logged(self):
        """Every response the setting has, and everything logged on the way."""
        responses = [
            self.call("put", BEARER),
            self.call("get"),
            self.call("put", {**BEARER, "url": "http://10.0.0.1/x"}),
            self.call("put", {**BEARER, "authorization_key": f"Bearer {TOKEN}"}),
            self.call("put", {**BEARER, "authorization_type": "NOPE"}),
            self.call("delete"),
        ]

        assert [r.status_code for r in responses] == [200, 200, 400, 400, 400, 204]
        for response in responses:
            assert TOKEN not in str(response.data)
        assert responses[1].data["authorization_key_set"] is True
        assert TOKEN not in self.caplog.text

    def test_the_token_is_encrypted_at_rest(self):
        self.call("put", BEARER)

        raw = _raw_secret(self.saved().id)
        assert raw
        assert TOKEN.encode() not in raw
        assert self.saved().authorization_secret == {"authorization_key": TOKEN}

    def test_the_key_list_and_detail_do_not_mention_it(self):
        from agent_kv.serializers import (
            AgentKVKeyDetailSerializer,
            AgentKVKeyListSerializer,
        )

        self.call("put", BEARER)
        self.key.refresh_from_db()

        for serializer in (AgentKVKeyDetailSerializer, AgentKVKeyListSerializer):
            assert TOKEN not in str(serializer(self.key).data)

    def test_saving_without_the_token_keeps_it_for_the_same_url(self):
        self.call("put", BEARER)

        out = self.call("put", {"url": URL, "authorization_type": "API_KEY"})

        assert out.status_code == 200
        assert self.saved().authorization_type == "API_KEY"
        assert self.saved().authorization_secret == {"authorization_key": TOKEN}

    def test_a_new_url_needs_the_token_again(self):
        self.call("put", BEARER)

        for url in ("https://other.example/akv", f"{URL}/other"):
            out = self.call("put", {"url": url, "authorization_type": "BEARER"})

            assert out.status_code == 400
            assert _refused(out) == ["authorization_key"]
            assert self.saved().url == URL

        out = self.call(
            "put",
            {**BEARER, "url": "https://other.example/akv", "authorization_key": "new"},
        )
        assert out.status_code == 200
        assert self.saved().authorization_secret == {"authorization_key": "new"}

    def test_switching_to_none_forgets_the_token(self):
        self.call("put", BEARER)

        out = self.call("put", {"url": URL, "authorization_type": "NONE"})

        assert out.data["authorization_key_set"] is False
        assert _raw_secret(self.saved().id) is None
        # And it does not come back on switching to a type that needs one.
        out = self.call("put", {"url": URL, "authorization_type": "BEARER"})
        assert out.status_code == 400

    def test_a_first_save_needs_a_token(self):
        out = self.call("put", {"url": URL, "authorization_type": "BEARER"})

        assert out.status_code == 400
        assert _refused(out) == ["authorization_key"]
        assert not AgentKVWebhookConfig.objects.exists()

    def test_the_url_rules_are_the_submit_requests(self):
        for url in (
            "http://hook.example/x",
            "https://localhost/x",
            "https://10.0.0.1/x",
            "https://user:pw@hook.example/x",
            "",
        ):
            out = self.call("put", {**BEARER, "url": url})
            assert out.status_code == 400, url
            assert _refused(out) == ["url"]

    def test_values_that_cannot_be_a_header_are_refused(self):
        for over, field in (
            ({"authorization_key": "a\r\nX-Evil: 1"}, "authorization_key"),
            ({"authorization_key": "tök"}, "authorization_key"),
            (
                {"authorization_type": "API_KEY", "authorization_key": "a\nb"},
                "authorization_key",
            ),
            (
                {"authorization_type": "CUSTOM_HEADER", "authorization_header": ""},
                "authorization_header",
            ),
            (
                {"authorization_type": "CUSTOM_HEADER", "authorization_header": "a: b"},
                "authorization_header",
            ),
            (
                {"authorization_type": "CUSTOM_HEADER", "authorization_header": "Host"},
                "authorization_header",
            ),
        ):
            out = self.call("put", {**BEARER, **over})
            assert out.status_code == 400, over
            assert _refused(out) == [field]

    def test_a_secret_that_no_longer_decrypts_can_be_replaced(self):
        """After a change of `ENCRYPTION_KEY`, re-entering the token must work."""
        self.call("put", BEARER)

        with override_settings(
            ENCRYPTION_KEY="BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBA="
        ):
            assert self.call("get").status_code == 200
            assert self.call("put", BEARER).status_code == 200
            assert self.saved().authorization_secret == {"authorization_key": TOKEN}

    def test_deleting_is_idempotent(self):
        self.call("put", BEARER)

        assert self.call("delete").status_code == 204
        assert self.call("delete").status_code == 204
        assert self.call("get").data["url"] == ""


class TestWhoMayTouchIt(WebhookConfigTestCase):
    METHODS = (("get", None), ("put", BEARER), ("delete", None))

    def test_only_an_organisation_admin(self):
        self.role = "member"
        for method, data in self.METHODS:
            assert self.call(method, data).status_code == 403
            assert self.call(method, data, user=False).status_code in (401, 403)

    def test_only_within_the_keys_organisation(self):
        self.call("put", BEARER)
        other = Organization.objects.create(
            display_name="Other", organization_id="org_other", name="other"
        )
        self._as_org(other)

        for method, data in self.METHODS:
            assert self.call(method, data).status_code == 404
        assert self.saved().url == URL


class TestTheDeliveryTarget(WebhookConfigTestCase):
    """What the worker is told just before it sends."""

    def test_the_keys_setting_with_its_headers(self):
        expected = {
            "BEARER": {"Authorization": f"Bearer {TOKEN}"},
            "API_KEY": {"Authorization": TOKEN},
            "CUSTOM_HEADER": {"X-Hook-Key": TOKEN},
            "NONE": {},
        }
        job = self.job()
        for auth_type, headers in expected.items():
            self.call(
                "put",
                {
                    **BEARER,
                    "authorization_type": auth_type,
                    "authorization_header": "X-Hook-Key",
                },
            )

            out = self.target(job)

            assert out.data == {
                "webhook_url": URL,
                "headers": {"Content-Type": "application/json", **headers},
            }

    def test_a_request_url_gets_no_headers(self):
        """A caller must not be able to have the saved token sent elsewhere."""
        self.call("put", BEARER)

        out = self.target(self.job(webhook_url="https://elsewhere.example/x"))

        assert out.data == {"webhook_url": "https://elsewhere.example/x", "headers": {}}

    def test_a_request_naming_the_same_url_gets_no_headers_either(self):
        self.call("put", BEARER)

        assert self.target(self.job(webhook_url=URL)).data["headers"] == {}

    def test_a_child_job_has_none(self):
        self.call("put", BEARER)
        child = self.job(parent=self.job(extractor="multi"))

        assert self.target(child).data == {"webhook_url": "", "headers": {}}

    def test_a_deleted_key_has_none(self):
        self.call("put", BEARER)
        job = self.job()
        self.key.delete()

        assert self.target(job).data == {"webhook_url": "", "headers": {}}

    def test_another_organisation_cannot_read_it(self):
        self.call("put", BEARER)

        out = self.target(self.job(), org_id=uuid.uuid4().int % 10**6)

        assert out.status_code == 404
        assert TOKEN not in str(out.data)


class TestEveryTerminalPath(MultiExtractorTestCase):
    """One queued webhook per job the caller submitted, on every path.

    The real `dispatch_*_webhook` functions and the real queue table, over
    rows the real submit created with no `webhook_url`.
    """

    @pytest.fixture(autouse=True)
    def _capture_logs(self, caplog):
        caplog.set_level(logging.DEBUG)
        self.caplog = caplog

    def setUp(self):
        super().setUp()
        AgentKVWebhookConfig.objects.create(
            key=self.key,
            organization=self.org,
            url=URL,
            authorization_type="BEARER",
            authorization_secret={"authorization_key": TOKEN},
        )
        for module, name in (
            (ev, "dispatch_cancelled_webhook"),
            (iv, "dispatch_terminal_webhook"),
            (multi, "dispatch_terminal_webhook"),
        ):
            patch = mock.patch.object(module, name, getattr(dispatch, name))
            patch.start()
            self.addCleanup(patch.stop)

    def submit(self, **over):
        return super().submit(webhook_url="", **over)

    def submit_one(self):
        """A job running a single extractor."""
        job = AgentKVJob.objects.create(
            api_key=self.key,
            organization=self.org,
            extractor="kv",
            status=JobStatus.RUNNING,
            dispatched_at="2000-01-01T00:00:00Z",
        )
        return job

    def assert_queued_once(self, job, status, task="agent_kv_finalized"):
        rows = list(PgQueueMessage.objects.filter(queue_name=dispatch.CALLBACK_QUEUE))
        assert [
            (r.message["task_name"], r.message["kwargs"]["callback_kwargs"]) for r in rows
        ] == [
            (
                task,
                {
                    "job_id": str(job.id),
                    "org_id": str(self.org.id),
                    "webhook_url": URL,
                    "webhook_source": "key",
                    "status": status,
                },
            )
        ]
        assert TOKEN not in str(rows[0].message)
        assert TOKEN not in self.caplog.text

    def test_finalize(self):
        for success, status in ((True, "completed"), (False, "failed")):
            with self.subTest(status):
                PgQueueMessage.objects.all().delete()
                job = self.submit_one()

                with mock.patch.object(iv, "push_completed_job"):
                    out = self.finalize(job, success=success, result={}, error="x")
                    self.finalize(job, success=success, result={}, error="x")

                assert out.data["webhook_enqueued"] is True
                self.assert_queued_once(job, status)

    def test_cancel(self):
        job = self.submit_one()

        ev.JobCancelView.as_view()(self._authed("post"), job_id=job.id)

        self.assert_queued_once(job, "cancelled", "agent_kv_cancelled")

    def test_delete_of_a_running_job(self):
        job = self.submit_one()

        ev.JobStatusView.as_view()(self._authed("delete"), job_id=job.id)

        self.assert_queued_once(job, "cancelled", "agent_kv_cancelled")

    def test_the_sweep_of_a_stuck_job(self):
        job = self.submit_one()

        maintenance.run_sweep()

        self.assert_queued_once(job, "failed")

    def test_a_job_with_two_extractors(self):
        parent, children = self.parent_and_children(self.submit())
        self.stage(children["kv"], "document_processing", "done")

        out = self.finalize(children["kv"], result={"record": {}})
        assert not PgQueueMessage.objects.exists()
        assert out.data["webhook_url"] == ""

        self.finalize(children["table"], result={"tables": []})
        self.assert_queued_once(parent, "completed")

    def test_cancelling_a_job_with_two_extractors(self):
        parent, _ = self.parent_and_children(self.submit())

        ev.JobCancelView.as_view()(self._authed("post"), job_id=parent.id)

        self.assert_queued_once(parent, "cancelled", "agent_kv_cancelled")

    def test_the_sweep_of_a_job_with_two_extractors(self):
        parent, _ = self.parent_and_children(self.submit())
        AgentKVJob.objects.filter(parent=parent).update(
            status=JobStatus.RUNNING, dispatched_at="2000-01-01T00:00:00Z"
        )

        maintenance.run_sweep()

        self.assert_queued_once(parent, "failed")

    def test_a_queue_that_is_down_hands_the_worker_the_source(self):
        parent, children = self.parent_and_children(self.submit())
        self.stage(children["kv"], "document_processing", "done")
        self.finalize(children["kv"], result={"record": {}})

        with mock.patch(
            "pg_queue.producer.enqueue_task", side_effect=RuntimeError("down")
        ):
            out = self.finalize(children["table"], result={"tables": []})

        assert out.data["webhook_enqueued"] is False
        assert out.data["webhook_url"] == URL
        assert out.data["webhook_source"] == "key"
        assert out.data["webhook_job_id"] == str(parent.id)
        assert TOKEN not in str(out.data)

    def test_a_result_kept_after_cancel(self):
        parent, children = self.parent_and_children(self.submit())
        ev.JobCancelView.as_view()(self._authed("post"), job_id=parent.id)

        with mock.patch.object(
            AgentKVJob, "attach_result_to_cancelled", return_value=True
        ):
            out = self.finalize(children["kv"], result={"record": {}})

        assert out.data["webhook_url"] == URL
        assert out.data["webhook_source"] == "key"
        assert out.data["webhook_job_id"] == str(parent.id)

    def test_a_request_url_wins(self):
        job = self.submit_one()
        AgentKVJob.objects.filter(id=job.id).update(webhook_url="https://mine.example/x")

        ev.JobCancelView.as_view()(self._authed("post"), job_id=job.id)

        [row] = PgQueueMessage.objects.filter(queue_name=dispatch.CALLBACK_QUEUE)
        sent = row.message["kwargs"]["callback_kwargs"]
        assert sent["webhook_url"] == "https://mine.example/x"
        assert sent["webhook_source"] == "request"
