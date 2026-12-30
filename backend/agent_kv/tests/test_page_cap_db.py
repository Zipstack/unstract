"""The page cap's lock and count against real rows and real transactions.

``TransactionTestCase``, not ``TestCase``: the advisory lock is held until a
transaction COMMITS, and the second submit's count has to see the first one's
committed row. ``TestCase`` wraps the test in one transaction that never
commits, so neither property can be observed through it. Each thread opens
its own connection, as two requests do, and closes it when done.
"""

import os
import threading
import time
from datetime import UTC, datetime
from unittest import mock

import django
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from account_v2.models import Organization  # noqa: E402
from django.db import connection, transaction  # noqa: E402
from django.db.transaction import TransactionManagementError  # noqa: E402
from django.test import TransactionTestCase  # noqa: E402
from django.utils import timezone  # noqa: E402
from utils.user_context import UserContext  # noqa: E402

from agent_kv import page_ledger  # noqa: E402
from agent_kv.exceptions import (  # noqa: E402
    PlatformModelsUnavailable,
    PlatformPagesExhausted,
)
from agent_kv.models import (  # noqa: E402
    AgentKVJob,
    AgentKVOrganizationPageLimit,
    Funding,
    JobExtractor,
    JobStatus,
)
from agent_kv.page_cap import PagePolicy, admit, org_lock  # noqa: E402

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_CODE = PlatformPagesExhausted.ALLOWANCE_EXHAUSTED
#: Long enough that, without the lock, the other thread's count would run
#: while this one's row is still uncommitted.
_HOLD_SECONDS = 0.5


def _plugin(limit):
    return {"page_policy": lambda org: PagePolicy(limit=limit, since=_EPOCH, code=_CODE)}


class TestConcurrentSubmits(TransactionTestCase):
    def setUp(self):
        UserContext.set_organization_identifier(None)
        self.org = Organization.objects.create(
            display_name="Acme", organization_id="org_acme", name="acme"
        )

    def _submit(self, pages, limit, outcomes, start):
        """What the view does for one platform-funded document."""
        try:
            start.wait(timeout=10)
            with transaction.atomic():
                org_lock(self.org.id)
                admit(self.org, pages, _plugin(limit))
                # Hold the transaction open past the count, as a slow save
                # would: the other submit must wait here, not count past it.
                time.sleep(_HOLD_SECONDS)
                AgentKVJob(
                    organization_id=self.org.id,
                    extractor=JobExtractor.TABLE,
                    status=JobStatus.RUNNING,
                    pages_total=pages,
                    llm_funding=Funding.PLATFORM,
                    ocr_funding=Funding.PLATFORM,
                ).save()
            outcomes.append("saved")
        except PlatformPagesExhausted as refusal:
            outcomes.append(refusal.detail.code)
        except Exception as error:  # surfaced by the assertion below
            outcomes.append(repr(error))
        finally:
            connection.close()

    def _race(self, pages, limit):
        outcomes = []
        start = threading.Barrier(2)
        threads = [
            threading.Thread(target=self._submit, args=(pages, limit, outcomes, start))
            for _ in range(2)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        return outcomes

    def test_concurrent_submits_at_the_edge(self):
        outcomes = self._race(pages=6, limit=10)

        assert sorted(outcomes) == sorted(["saved", _CODE]), outcomes
        assert AgentKVJob.objects.filter(organization_id=self.org.id).count() == 1
        assert page_ledger.platform_pages_used(self.org.id, _EPOCH) == 6

    def test_both_admitted_when_both_fit(self):
        outcomes = self._race(pages=5, limit=10)

        assert outcomes == ["saved", "saved"], outcomes
        assert page_ledger.platform_pages_used(self.org.id, _EPOCH) == 10

    def test_other_organisations_do_not_wait_on_the_lock(self):
        other = Organization.objects.create(
            display_name="Other", organization_id="org_other", name="other"
        )
        held = threading.Event()
        release = threading.Event()

        def _hold():
            try:
                with transaction.atomic():
                    org_lock(self.org.id)
                    held.set()
                    release.wait(timeout=10)
            finally:
                connection.close()

        holder = threading.Thread(target=_hold)
        holder.start()
        try:
            assert held.wait(timeout=10)
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_try_advisory_xact_lock("
                    "hashtext('agent_kv_page_cap'), hashtext(%s))",
                    [str(other.id)],
                )
                assert cursor.fetchone()[0] is True
                cursor.execute(
                    "SELECT pg_try_advisory_xact_lock("
                    "hashtext('agent_kv_page_cap'), hashtext(%s))",
                    [str(self.org.id)],
                )
                # Taken by the holder; a second submit for the same org waits.
                assert cursor.fetchone()[0] is False
        finally:
            release.set()
            holder.join(timeout=10)


class TestAdmitAgainstRows(TransactionTestCase):
    def setUp(self):
        UserContext.set_organization_identifier(None)
        self.org = Organization.objects.create(
            display_name="Acme", organization_id="org_acme", name="acme"
        )

    def _row(self, **kwargs):
        kwargs.setdefault("llm_funding", Funding.PLATFORM)
        kwargs.setdefault("extractor", JobExtractor.TABLE)
        AgentKVJob(organization_id=self.org.id, **kwargs).save()

    def test_the_override_row_is_read_on_the_submit_route(self):
        # The organisation thread-local is unset here, as on the submit route.
        # 95 used + 10 is over the policy's 100, so only the row admits it.
        self._row(
            status=JobStatus.COMPLETED, pages_total=95, dispatched_at=timezone.now()
        )
        AgentKVOrganizationPageLimit.objects.create(
            organization=self.org, platform_page_limit=200
        )

        with transaction.atomic():
            org_lock(self.org.id)
            admit(self.org, 10, _plugin(limit=100))

    def test_completed_and_in_flight_rows_count_towards_the_cap(self):
        self._row(status=JobStatus.COMPLETED, pages_total=4, dispatched_at=timezone.now())
        self._row(status=JobStatus.PENDING, pages_total=None)
        # Never dispatched: nothing was spent on it.
        self._row(status=JobStatus.FAILED, pages_total=50)

        with self.assertRaises(PlatformPagesExhausted), transaction.atomic():
            org_lock(self.org.id)
            admit(self.org, 6, _plugin(limit=10))

        with transaction.atomic():
            org_lock(self.org.id)
            admit(self.org, 5, _plugin(limit=10))

    def test_a_database_error_in_the_count_rolls_back_as_503(self):
        def _broken_count(organization_id, since):
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1 / 0")

        with mock.patch.object(page_ledger, "platform_pages_used", _broken_count):
            with self.assertRaises(PlatformModelsUnavailable), transaction.atomic():
                org_lock(self.org.id)
                # Written in the same block, so its absence below is the proof
                # that the block was left as an exception and rolled back.
                self._row(status=JobStatus.RUNNING, pages_total=1)
                admit(self.org, 1, _plugin(limit=10))

        # Nothing kept, and the connection is usable again with the lock gone.
        assert not AgentKVJob.objects.exists()
        with transaction.atomic():
            org_lock(self.org.id)
            admit(self.org, 1, _plugin(limit=10))
            self._row(status=JobStatus.RUNNING, pages_total=1)
        assert AgentKVJob.objects.count() == 1


class TestOrgLockRequiresATransaction(TransactionTestCase):
    def test_org_lock_outside_atomic_is_refused(self):
        # In autocommit the xact lock would be released as the statement ends.
        with self.assertRaises(TransactionManagementError):
            org_lock(1)
