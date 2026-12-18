"""Notifications owned by a SuperExtract API key, against real rows."""

import json
import logging
import os
import threading
import time
from unittest import mock

import django
import pytest
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from account_v2.models import Organization, User  # noqa: E402
from api_v2.models import APIDeployment  # noqa: E402
from django.conf import settings  # noqa: E402
from django.db import DatabaseError, connection, transaction  # noqa: E402
from django.test import (  # noqa: E402
    RequestFactory,
    TestCase,
    TransactionTestCase,
    override_settings,
)
from django.test.utils import CaptureQueriesContext  # noqa: E402
from django.urls import resolve  # noqa: E402
from django.utils import timezone  # noqa: E402
from notification_v2 import internal_api_views as buffer_views  # noqa: E402
from notification_v2.models import Notification, NotificationBuffer  # noqa: E402
from notification_v2.serializers import NotificationSerializer  # noqa: E402
from notification_v2.views import NotificationViewSet  # noqa: E402
from rest_framework.test import APIRequestFactory, force_authenticate  # noqa: E402
from utils.user_context import UserContext  # noqa: E402
from workflow_manager.workflow_v2.models.workflow import Workflow  # noqa: E402

from agent_kv import execution_views as ev  # noqa: E402
from agent_kv import internal_views as iv  # noqa: E402
from agent_kv import job_log, maintenance  # noqa: E402
from agent_kv.job_serializers import AgentKVJobLogSerializer  # noqa: E402
from agent_kv.models import AgentKVJob, AgentKVJobLog, AgentKVKey, JobStatus  # noqa: E402
from agent_kv.notification_views import AgentKVKeyNotificationViewSet  # noqa: E402
from agent_kv.tests.test_multi_extractor import MultiExtractorTestCase  # noqa: E402

URL = "https://hook.example/akv"
TOKEN = "tok-5up3r-s3cret"  # gitleaks:allow
BEARER = {
    "name": "hook",
    "url": URL,
    "notification_type": "WEBHOOK",
    "platform": "API",
    "authorization_type": "BEARER",
    "authorization_key": TOKEN,
    "is_active": True,
}
SAVED = {k: v for k, v in BEARER.items() if k != "authorization_key"}

LIST = AgentKVKeyNotificationViewSet.as_view({"get": "list", "post": "create"})
DETAIL = AgentKVKeyNotificationViewSet.as_view(
    {
        "get": "retrieve",
        "put": "update",
        "patch": "partial_update",
        "delete": "destroy",
    }
)


def _raw_row(notification_id) -> tuple:
    """The credential columns as stored, past the field's decryption."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT authorization_key, authorization_secret FROM notification "
            "WHERE id = %s",
            [str(notification_id)],
        )
        plain, secret = cursor.fetchone()
    return plain, None if secret is None else bytes(secret)


def _refused(response) -> list[str]:
    """The fields a 400 names."""
    return [error["attr"] for error in response.data["errors"]]


class KeyNotificationTestCase(TestCase):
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

    def call(self, method, data=None, *, pk=None, key=None, user=True):
        request = getattr(APIRequestFactory(), method)("/x", data, format="json")
        if user:
            force_authenticate(request, user=self.user)
        key_id = (key or self.key).id
        if pk is None:
            return LIST(request, key_id=key_id)
        return DETAIL(request, key_id=key_id, pk=pk)

    def create(self, **over):
        out = self.call("post", {**BEARER, **over})
        assert out.status_code == 201, out.data
        return Notification.objects.get(id=out.data["id"])


class TestTheSetting(KeyNotificationTestCase):
    def test_the_token_is_never_returned_or_logged(self):
        created = self.call("post", BEARER)
        pk = created.data["id"]
        responses = [
            created,
            self.call("get"),
            self.call("get", pk=pk),
            self.call("put", BEARER, pk=pk),
            self.call("patch", {"is_active": False}, pk=pk),
            self.call("put", {**BEARER, "url": "http://10.0.0.1/x"}, pk=pk),
            self.call("post", {**BEARER, "authorization_key": f"Bearer {TOKEN}"}),
            self.call("post", BEARER),
        ]

        assert [r.status_code for r in responses] == [
            201,
            200,
            200,
            200,
            200,
            400,
            400,
            400,
        ]
        for response in responses:
            assert TOKEN not in str(response.data)
        assert responses[1].data[0]["authorization_key_masked"] == "****-cret"
        assert not {"authorization_key", "authorization_secret"} & set(responses[2].data)
        assert TOKEN not in self.caplog.text

    def test_a_short_token_shows_no_characters(self):
        for token, shown in (("a" * 11, "****"), ("a" * 12, "****-aaaa")):
            out = self.call("post", {**BEARER, "name": token, "authorization_key": token})

            assert out.data["authorization_key_masked"] == shown

    def test_the_token_is_encrypted_at_rest(self):
        notification = self.create()

        plain, secret = _raw_row(notification.id)
        assert plain is None
        assert secret
        assert TOKEN.encode() not in secret
        assert notification.credential == TOKEN

    def test_saving_without_the_token_keeps_it_for_the_same_url(self):
        pk = self.create().id

        for method, data in (
            ("put", {**SAVED, "authorization_type": "API_KEY"}),
            ("put", {**SAVED, "authorization_key": ""}),
            ("patch", {"is_active": False}),
        ):
            assert self.call(method, data, pk=pk).status_code == 200
            assert Notification.objects.get(id=pk).credential == TOKEN
        assert Notification.objects.get(id=pk).is_active is False

    def test_a_new_url_needs_the_token_again(self):
        pk = self.create().id

        for url in ("https://other.example/akv", f"{URL}/other"):
            for method, data in (("put", {**SAVED, "url": url}), ("patch", {"url": url})):
                out = self.call(method, data, pk=pk)

                assert out.status_code == 400
                assert _refused(out) == ["authorization_key"]
                assert Notification.objects.get(id=pk).url == URL

        new = {"url": "https://other.example/akv", "authorization_key": "new"}
        assert self.call("put", {**BEARER, **new}, pk=pk).status_code == 200
        assert Notification.objects.get(id=pk).credential == "new"

    def test_switching_to_none_forgets_the_token(self):
        pk = self.create().id

        out = self.call("put", {**SAVED, "authorization_type": "NONE"}, pk=pk)

        assert out.data["authorization_key_masked"] is None
        assert _raw_row(pk) == (None, None)
        # And it does not come back on switching to a type that needs one.
        assert self.call("put", SAVED, pk=pk).status_code == 400

    def test_a_first_save_needs_a_token(self):
        out = self.call("post", SAVED)

        assert out.status_code == 400
        assert _refused(out) == ["authorization_key"]

    def test_the_url_rules_are_the_submit_requests(self):
        for url in (
            "http://hook.example/x",
            "https://localhost/x",
            "https://10.0.0.1/x",
            "https://user:pw@hook.example/x",
            "",
        ):
            out = self.call("post", {**BEARER, "url": url})
            assert out.status_code == 400, url
            assert _refused(out) == ["url"]

    def test_values_that_cannot_be_a_header_are_refused(self):
        custom = {"authorization_type": "CUSTOM_HEADER"}
        for over, field in (
            ({"authorization_key": "a\r\nX-Evil: 1"}, "authorization_key"),
            ({"authorization_key": "tök"}, "authorization_key"),
            (
                {"authorization_type": "API_KEY", "authorization_key": "a\nb"},
                "authorization_key",
            ),
            ({**custom, "authorization_header": ""}, "authorization_header"),
            ({**custom, "authorization_header": "a: b"}, "authorization_header"),
            ({**custom, "authorization_header": "Host"}, "authorization_header"),
            ({**custom, "authorization_header": "content-type"}, "authorization_header"),
        ):
            out = self.call("post", {**BEARER, **over})
            assert out.status_code == 400, over
            assert _refused(out) == [field]

    def test_a_secret_that_no_longer_decrypts_can_be_replaced(self):
        """After a change of `ENCRYPTION_KEY`, re-entering the token must work."""
        pk = self.create().id

        with override_settings(
            ENCRYPTION_KEY="BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBA="
        ):
            assert self.call("get").status_code == 200
            out = self.call("put", SAVED, pk=pk)
            assert _refused(out) == ["authorization_key"]
            assert self.call("patch", {"is_active": False}, pk=pk).status_code == 200
            assert self.call("put", BEARER, pk=pk).status_code == 200
            assert Notification.objects.get(id=pk).credential == TOKEN

    def test_a_kept_token_must_suit_a_new_type(self):
        pk = self.create(authorization_type="API_KEY", authorization_key="Bearer abc").id

        out = self.call("put", SAVED, pk=pk)

        assert _refused(out) == ["authorization_key"]
        assert Notification.objects.get(id=pk).authorization_type == "API_KEY"

    def test_an_edit_locks_the_row(self):
        pk = self.create().id

        for method in ("put", "patch"):
            with CaptureQueriesContext(connection) as queries:
                assert self.call(method, SAVED, pk=pk).status_code == 200
            assert any("FOR UPDATE" in q["sql"] for q in queries), method

    def test_names_are_unique_per_key(self):
        self.create()
        other = AgentKVKey.objects.create(name="k2", organization=self.org)

        assert _refused(self.call("post", BEARER)) == ["name"]
        assert self.call("post", BEARER, key=other).status_code == 201

    def test_deleting_the_key_deletes_them(self):
        self.create()
        self.key.delete()

        assert not Notification.objects.exists()


class TestWhoMayTouchIt(KeyNotificationTestCase):
    def requests(self, pk):
        return (
            ("get", None, None),
            ("post", {**BEARER, "name": "two"}, None),
            ("get", None, pk),
            ("put", BEARER, pk),
            ("patch", {"is_active": False}, pk),
            ("delete", None, pk),
        )

    def test_only_an_organisation_admin(self):
        pk = self.create().id
        self.role = "member"

        for method, data, target in self.requests(pk):
            assert self.call(method, data, pk=target).status_code == 403
            out = self.call(method, data, pk=target, user=False)
            assert out.status_code in (401, 403)

    def test_only_within_the_keys_organisation(self):
        pk = self.create().id
        other = Organization.objects.create(
            display_name="Other", organization_id="org_other", name="other"
        )
        self._as_org(other)

        for method, data, target in self.requests(pk):
            assert self.call(method, data, pk=target).status_code == 404
        assert Notification.objects.get().is_active is True

    def test_only_through_its_own_key(self):
        pk = self.create().id
        other = AgentKVKey.objects.create(name="k2", organization=self.org)

        assert self.call("get", pk=pk, key=other).status_code == 404
        assert self.call("get", key=other).data == []

    def test_the_general_endpoint_neither_shows_nor_accepts_them(self):
        pk = self.create().id
        request = APIRequestFactory().get("/x")
        force_authenticate(request, user=self.user)

        assert NotificationViewSet.as_view({"get": "list"})(request).data == []
        assert not NotificationViewSet(kwargs={}).get_queryset().exists()
        fields = set(NotificationSerializer().fields)
        assert not {"agent_kv_key", "authorization_secret"} & fields
        for method in ("get", "patch", "delete"):
            request = getattr(APIRequestFactory(), method)("/x", {}, format="json")
            force_authenticate(request, user=self.user)
            view = NotificationViewSet.as_view(
                {
                    "get": "retrieve",
                    "patch": "partial_update",
                    "delete": "destroy",
                }
            )
            assert view(request, pk=pk).status_code == 404

        request = APIRequestFactory().post(
            "/x",
            {**BEARER, "name": "two", "agent_kv_key": str(self.key.id)},
            format="json",
        )
        force_authenticate(request, user=self.user)
        out = NotificationViewSet.as_view({"post": "create"})(request)
        assert out.status_code == 400
        assert Notification.objects.count() == 1


class TestDelivery(KeyNotificationTestCase):
    """From a buffered event to what the worker is told just before it sends."""

    def buffer(self, notification):
        from notification_v2.helper import enqueue

        row = enqueue(notification, {"type": "API", "status": "COMPLETED"})
        NotificationBuffer.objects.filter(id=row.id).update(flush_after=timezone.now())
        return row

    def flush(self):
        """The messages one flush queues, as ``dispatch_webhook_notification`` calls."""
        with (
            mock.patch.object(buffer_views, "dispatch_webhook_notification") as queue,
            self.captureOnCommitCallbacks(execute=True),
        ):
            out = buffer_views.process_notification_buffer(RequestFactory().post("/x"))
        assert out.status_code == 200
        return [call.kwargs for call in queue.call_args_list]

    def target(self, ids, org_id=None):
        request = RequestFactory().post(
            "/x",
            {
                "buffer_row_ids": [str(i) for i in ids],
                "organization_id": org_id or self.org.id,
            },
            content_type="application/json",
        )
        return buffer_views.get_buffer_target(request)

    def test_the_token_is_not_in_the_queue_message_or_the_buffer(self):
        row = self.buffer(self.create())

        [message] = self.flush()

        assert TOKEN not in str(message)
        assert message["kwargs"]["fetch_target"] is True
        assert message["kwargs"]["buffer_row_ids"] == [str(row.id)]
        row.refresh_from_db()
        assert TOKEN not in str(row.__dict__)
        assert TOKEN not in self.caplog.text

    def test_the_worker_is_given_the_headers(self):
        expected = {
            "BEARER": {"Authorization": f"Bearer {TOKEN}"},
            "API_KEY": {"Authorization": TOKEN},
            "CUSTOM_HEADER": {"X-Hook-Key": TOKEN},
            "NONE": {},
        }
        for auth_type, headers in expected.items():
            notification = self.create(
                name=auth_type,
                authorization_type=auth_type,
                authorization_header="X-Hook-Key",
            )
            row = self.buffer(notification)
            self.flush()

            out = self.target([row.id])

            assert json.loads(out.content) == {
                "url": URL,
                "headers": {"Content-Type": "application/json", **headers},
            }
        assert TOKEN not in self.caplog.text

    def test_a_deployments_notification_is_sent_with_its_own_header(self):
        workflow = Workflow.objects.create(workflow_name="w", organization=self.org)
        api = APIDeployment.objects.create(
            api_name="d", workflow=workflow, organization=self.org
        )
        self.buffer(
            Notification.objects.create(
                api=api,
                url=URL,
                platform="API",
                authorization_type="BEARER",
                authorization_key=TOKEN,
            )
        )

        [message] = self.flush()

        assert message["args"][2]["Authorization"] == f"Bearer {TOKEN}"
        assert "fetch_target" not in message["kwargs"]

    def test_an_unreadable_token_does_not_stop_the_others(self):
        self.create()
        self.create(name="open", authorization_type="NONE")
        job = AgentKVJob.objects.create(api_key=self.key, organization=self.org)

        with override_settings(
            ENCRYPTION_KEY="BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBA="
        ):
            with self.captureOnCommitCallbacks(execute=True):
                AgentKVJob.mark_terminal(job.id, self.org.id, JobStatus.COMPLETED)
            NotificationBuffer.objects.update(flush_after=timezone.now())
            assert len(self.flush()) == 2

    def test_the_routes(self):
        target = resolve("/internal/v1/webhook/buffer/target/")
        assert target.func == buffer_views.get_buffer_target
        base = f"/{settings.PATH_PREFIX}/unstract/agent-kv/keys/{self.key.id}"
        for path in ("notifications/", f"notifications/{self.key.id}/"):
            assert (
                resolve(f"{base}/{path}").func.cls is AgentKVKeyNotificationViewSet
            )

    @override_settings(INTERNAL_SERVICE_API_KEY="service-key")
    def test_the_target_needs_the_service_key(self):
        row = self.buffer(self.create())
        self.flush()

        def post(**headers):
            return self.client.post(
                "/internal/v1/webhook/buffer/target/",
                {"buffer_row_ids": [str(row.id)], "organization_id": self.org.id},
                content_type="application/json",
                **headers,
            )

        for headers in ({}, {"HTTP_AUTHORIZATION": "Bearer wrong"}):
            out = post(**headers)
            assert out.status_code == 401
            assert TOKEN not in out.content.decode()
        out = post(HTTP_AUTHORIZATION="Bearer service-key")
        assert out.json()["headers"]["Authorization"] == f"Bearer {TOKEN}"
        # Through every middleware, with nothing filtered by level.
        assert "/buffer/target/" in self.caplog.text
        for secret in (TOKEN, "service-key"):
            assert secret not in self.caplog.text

    def test_two_notifications_on_one_url_are_not_sent_together(self):
        for name in ("one", "two"):
            self.buffer(self.create(name=name))

        assert len(self.flush()) == 2

    def test_there_is_no_target_once_it_should_not_be_sent(self):
        notification = self.create()
        row = self.buffer(notification)
        assert self.target([row.id]).status_code == 410  # not claimed yet
        self.flush()
        assert self.target([row.id]).status_code == 200

        assert self.target([row.id], org_id=self.org.id + 1).status_code == 410
        Notification.objects.update(is_active=False)
        assert self.target([row.id]).status_code == 410

    def test_an_undelivered_one_is_in_the_jobs_log(self):
        from notification_v2.helper import enqueue

        job = AgentKVJob.objects.create(
            api_key=self.key, organization=self.org, extractor="multi"
        )
        row = enqueue(self.create(), {"execution_id": str(job.id)})
        NotificationBuffer.objects.update(flush_after=timezone.now())
        self.flush()
        body = {"buffer_row_ids": [str(row.id)], "organization_id": self.org.id}

        for _ in range(2):  # a repeated report adds nothing
            buffer_views.mark_buffer_dead_letter(
                RequestFactory().post("/x", body, content_type="application/json")
            )

        [line] = job_log.read(job, after=0, min_level="WARN", limit=10)
        assert line["message"] == 'Notification "hook" could not be delivered.'
        assert line["extractor"] is None
        [row] = AgentKVJobLogSerializer(job_log.lines_of(job), many=True).data
        assert row["extractor"] is None

    def test_what_is_not_logged_as_undelivered(self):
        from agent_kv.notifications import log_undelivered
        from notification_v2.helper import enqueue

        purged, switched_off, wanted = (
            AgentKVJob.objects.create(
                api_key=self.key, organization=self.org, files_purged=purged
            )
            for purged in (True, False, False)
        )
        on, off = self.create(), self.create(name="off", is_active=False)
        ids = [
            enqueue(notification, {"execution_id": str(job.id)}).id
            for notification, job in ((on, purged), (off, switched_off), (on, wanted))
        ]

        with CaptureQueriesContext(connection) as queries:
            log_undelivered(ids)

        [line] = AgentKVJobLog.objects.all()
        assert line.job_id == wanted.id
        assert any("FOR UPDATE" in q["sql"] for q in queries)

    def test_undelivered_is_logged_only_for_the_keys_own_organization(self):
        from agent_kv.notifications import log_undelivered
        from notification_v2.helper import enqueue

        job = AgentKVJob.objects.create(api_key=self.key, organization=self.org)
        payload = {"execution_id": str(job.id)}
        other = Organization.objects.create(
            name="undelivered", display_name="u", organization_id="undelivered"
        )
        other_key = AgentKVKey.objects.create(name="other", organization=other)
        elsewhere = Notification.objects.create(
            name="elsewhere", agent_kv_key=other_key, url=URL, is_active=True
        )
        workflow = Workflow.objects.create(workflow_name="w", organization=self.org)
        deployment = Notification.objects.create(
            name="deployment",
            api=APIDeployment.objects.create(
                api_name="d", workflow=workflow, organization=self.org
            ),
            url=URL,
            is_active=True,
        )

        log_undelivered([enqueue(n, payload).id for n in (elsewhere, deployment)])

        assert not AgentKVJobLog.objects.exists()

    def test_one_that_cannot_be_logged_does_not_stop_the_others(self):
        from agent_kv import notifications
        from notification_v2.helper import enqueue

        jobs = [
            AgentKVJob.objects.create(api_key=self.key, organization=self.org)
            for _ in range(2)
        ]
        notification = self.create()
        ids = [enqueue(notification, {"execution_id": str(job.id)}).id for job in jobs]
        original = notifications._log_undelivered_to_job
        calls = []

        def first_one_fails(job_id, *args):
            calls.append(job_id)
            if len(calls) == 1:
                raise RuntimeError
            original(job_id, *args)

        with mock.patch.object(
            notifications, "_log_undelivered_to_job", first_one_fails
        ):
            notifications.log_undelivered(ids)

        assert set(calls) == {str(job.id) for job in jobs}
        [line] = AgentKVJobLog.objects.all()
        assert str(line.job_id) == calls[1]

    def test_a_delivered_one_is_not(self):
        from notification_v2.helper import enqueue

        job = AgentKVJob.objects.create(
            api_key=self.key, organization=self.org, extractor="kv"
        )
        row = enqueue(self.create(), {"execution_id": str(job.id)})
        NotificationBuffer.objects.update(flush_after=timezone.now())
        self.flush()
        body = {"buffer_row_ids": [str(row.id)], "organization_id": self.org.id}

        buffer_views.mark_buffer_dispatched(
            RequestFactory().post("/x", body, content_type="application/json")
        )

        row.refresh_from_db()
        assert row.status == "DISPATCHED"
        assert job_log.read(job, after=0, min_level=None, limit=10) == []

    def test_giving_up_after_too_many_attempts_is_logged_too(self):
        from notification_v2.helper import enqueue

        job = AgentKVJob.objects.create(
            api_key=self.key, organization=self.org, extractor="kv"
        )
        enqueue(self.create(), {"execution_id": str(job.id)})
        NotificationBuffer.objects.update(
            flush_after=timezone.now(), dispatch_attempts=1000
        )

        assert self.flush() == []

        assert len(job_log.read(job, after=0, min_level="WARN", limit=10)) == 1

    def test_a_deployments_notification_has_no_target(self):
        """Its credential is already in its message; this endpoint is not a way in."""
        row = self.buffer(self.create())
        self.flush()
        Notification.objects.update(agent_kv_key=None)

        assert self.target([row.id]).status_code == 410


class TestEveryTerminalPath(MultiExtractorTestCase):
    """One event per job the caller submitted, on every path that can end it."""

    def setUp(self):
        super().setUp()
        self.notification = self.notify("every")

    def notify(self, name, **over):
        return Notification.objects.create(
            **{
                "name": name,
                "agent_kv_key": self.key,
                "url": URL,
                "platform": "API",
                "is_active": True,
                **over,
            }
        )

    def submit_one(self, **over):
        """A job running a single extractor."""
        return AgentKVJob.objects.create(
            **{
                "api_key": self.key,
                "organization": self.org,
                "extractor": "kv",
                "status": JobStatus.RUNNING,
                "dispatched_at": "2000-01-01T00:00:00Z",
                **over,
            }
        )

    def events(self, act):
        with self.captureOnCommitCallbacks(execute=True):
            act()
        return list(NotificationBuffer.objects.order_by("created_at"))

    def assert_one(self, act, job, status):
        [row] = self.events(act)
        assert row.notification_id == self.notification.id
        assert row.organization_id == self.org.id
        job.refresh_from_db()
        payload = dict(row.payload)
        payload.pop("timestamp")
        assert payload == {
            "type": "API",
            "pipeline_id": str(self.key.id),
            "pipeline_name": self.key.name,
            "execution_id": str(job.id),
            "status": status,
            "is_failure": status != "COMPLETED",
            "additional_data": {
                "total_files": 1,
                "successful_files": int(status == "COMPLETED"),
                "failed_files": int(status == "ERROR"),
            },
            **({"error_message": job.error} if job.error else {}),
        }

    def test_finalize(self):
        for success, status in ((True, "COMPLETED"), (False, "ERROR")):
            with self.subTest(status):
                NotificationBuffer.objects.all().delete()
                job = self.submit_one()

                def act(job=job, success=success):
                    with mock.patch.object(iv, "push_completed_job"):
                        for _ in range(2):  # a redelivered callback
                            self.finalize(job, success=success, result={}, error="x")

                self.assert_one(act, job, status)

    def test_cancel(self):
        job = self.submit_one()
        self.assert_one(
            lambda: ev.JobCancelView.as_view()(self._authed("post"), job_id=job.id),
            job,
            "STOPPED",
        )

    def test_delete_of_a_running_job(self):
        job = self.submit_one()
        self.assert_one(
            lambda: ev.JobStatusView.as_view()(self._authed("delete"), job_id=job.id),
            job,
            "STOPPED",
        )

    def test_the_sweep_of_a_stuck_job(self):
        job = self.submit_one()
        self.assert_one(maintenance.run_sweep, job, "ERROR")

    def test_a_job_that_could_not_be_dispatched(self):
        job = self.submit_one(status=JobStatus.PENDING)
        self.assert_one(
            lambda: ev._fail_job_response(job, str(self.org.id), "no", job_saved=True),
            job,
            "ERROR",
        )

    def test_a_job_with_two_extractors(self):
        parent, children = self.parent_and_children(self.submit())
        self.stage(children["kv"], "document_processing", "done")

        assert (
            self.events(lambda: self.finalize(children["kv"], result={"record": {}}))
            == []
        )
        self.assert_one(
            lambda: self.finalize(children["table"], result={"tables": []}),
            parent,
            "COMPLETED",
        )

    def test_cancelling_a_job_with_two_extractors(self):
        parent, _ = self.parent_and_children(self.submit())
        self.assert_one(
            lambda: ev.JobCancelView.as_view()(self._authed("post"), job_id=parent.id),
            parent,
            "STOPPED",
        )

    def test_the_sweep_of_a_job_with_two_extractors(self):
        parent, _ = self.parent_and_children(self.submit())
        AgentKVJob.objects.filter(parent=parent).update(
            status=JobStatus.RUNNING, dispatched_at="2000-01-01T00:00:00Z"
        )
        self.assert_one(maintenance.run_sweep, parent, "ERROR")

    def end(self, status, **over):
        job = self.submit_one(**over)
        return self.events(lambda: AgentKVJob.mark_terminal(job.id, self.org.id, status))

    def test_only_active_and_wanted_notifications(self):
        self.notify("off", is_active=False)
        failures = self.notify("failures", notify_on_failures=True)

        assert [r.notification_id for r in self.end(JobStatus.COMPLETED)] == [
            self.notification.id
        ]
        NotificationBuffer.objects.all().delete()
        for status in (JobStatus.FAILED, JobStatus.CANCELLED):
            assert {r.notification_id for r in self.end(status)} == {
                self.notification.id,
                failures.id,
            }
            NotificationBuffer.objects.all().delete()

    def test_only_the_jobs_own_key(self):
        other = AgentKVKey.objects.create(name="other", organization=self.org)

        assert self.end(JobStatus.COMPLETED, api_key=other) == []
        assert self.end(JobStatus.COMPLETED, api_key=None) == []

    def test_a_failure_to_notify_does_not_reach_the_caller(self):
        with mock.patch(
            "agent_kv.notifications.dispatch_notifications", side_effect=RuntimeError
        ):
            assert self.end(JobStatus.COMPLETED) == []

    def test_one_the_database_refuses_costs_neither_the_job_nor_the_others(self):
        from notification_v2 import helper

        refused = self.notify("refused")
        original = helper.enqueue

        def enqueue(notification, payload):
            if notification.id == refused.id:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT 1/0")
            return original(notification, payload)

        job = self.submit_one()
        with mock.patch.object(helper, "enqueue", enqueue):
            assert AgentKVJob.mark_terminal(job.id, self.org.id, JobStatus.COMPLETED)

        job.refresh_from_db()
        assert job.status == JobStatus.COMPLETED
        [row] = NotificationBuffer.objects.all()
        assert row.notification_id == self.notification.id

    def test_the_job_and_its_notifications_are_saved_together(self):
        from agent_kv import notifications

        original = notifications.notify_terminal

        def connection_lost_after(job_id):
            original(job_id)
            assert NotificationBuffer.objects.count() == 1
            transaction.set_rollback(True)

        job = self.submit_one()
        with (
            mock.patch.object(notifications, "notify_terminal", connection_lost_after),
            pytest.raises(DatabaseError),
        ):
            AgentKVJob.mark_terminal(job.id, self.org.id, JobStatus.COMPLETED)

        job.refresh_from_db()
        assert job.status == JobStatus.RUNNING
        assert not NotificationBuffer.objects.exists()


class TestTwoConnections(TransactionTestCase):
    def setUp(self):
        self.org = Organization.objects.create(
            display_name="Acme", organization_id="org_race", name="race"
        )
        self.key = AgentKVKey.objects.create(name="k", organization=self.org)
        self.job = AgentKVJob.objects.create(api_key=self.key, organization=self.org)

    def notify(self, name):
        return Notification.objects.create(
            name=name, agent_kv_key=self.key, url=URL, platform="API", is_active=True
        )

    def test_a_notification_deleted_meanwhile_does_not_cost_the_job(self):
        from notification_v2 import helper

        deleted, kept = self.notify("deleted"), self.notify("kept")
        original = helper.enqueue

        def delete():
            try:
                Notification.objects.filter(id=deleted.id).delete()
            finally:
                connection.close()

        def enqueue(notification, payload):
            if notification.id == deleted.id:
                other = threading.Thread(target=delete)
                other.start()
                other.join(timeout=10)
            return original(notification, payload)

        with mock.patch.object(helper, "enqueue", enqueue):
            assert AgentKVJob.mark_terminal(
                self.job.id, self.org.id, JobStatus.COMPLETED
            )

        self.job.refresh_from_db()
        assert self.job.status == JobStatus.COMPLETED
        assert not Notification.objects.filter(id=deleted.id).exists()
        [row] = NotificationBuffer.objects.all()
        assert row.notification_id == kept.id

    def test_a_failure_report_that_loses_to_a_success_logs_nothing(self):
        org, job, notification = self.org, self.job, self.notify("n")
        row = NotificationBuffer.objects.create(
            notification=notification,
            organization=org,
            webhook_url=URL,
            payload={"execution_id": str(job.id)},
            platform="API",
            auth_sig="s",
            flush_after=timezone.now(),
            status="SENDING",
        )
        body = {"buffer_row_ids": [str(row.id)], "organization_id": org.id}
        answers = []

        def report_failure():
            try:
                out = buffer_views.mark_buffer_dead_letter(
                    RequestFactory().post("/x", body, content_type="application/json")
                )
                answers.append(json.loads(out.content))
            finally:
                connection.close()

        failure = threading.Thread(target=report_failure)
        with transaction.atomic():
            NotificationBuffer.objects.filter(id=row.id).update(status="DISPATCHED")
            failure.start()
            self._until_a_query_waits_for_a_lock()
        failure.join(timeout=10)

        assert answers == [{"status": "success", "updated": 0}]
        assert not AgentKVJobLog.objects.exists()

    @staticmethod
    def _until_a_query_waits_for_a_lock():
        for _ in range(100):
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT count(*) FROM pg_locks WHERE NOT granted "
                    "AND pg_backend_pid() = ANY(pg_blocking_pids(pid))"
                )
                if cursor.fetchone()[0]:
                    return
            time.sleep(0.05)
        raise AssertionError("the failure report never waited")
