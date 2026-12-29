"""The sandbox's Postgres role can do its queue work and nothing else (UN-4218).

Each test runs the command, then switches to the new role with ``SET ROLE`` and
runs the statements the sandbox's queue consumer runs (same shapes as
``workers/queue_backend/pg_queue/client.py`` and ``result_backend.py``). Roles,
grants and policies are transactional in Postgres, so ``TestCase``'s rollback
removes them.
"""

import io
import os
import uuid
from unittest import mock

from django.conf import settings
from django.core.management import CommandError, call_command
from django.db import connection
from django.db.utils import ProgrammingError
from django.test import TestCase
from pg_queue.models import PgQueueMessage

SANDBOX_QUEUE = "sandbox_codegen"


def _q(table: str) -> str:
    return f'"{settings.DB_SCHEMA}".{table}'


class _RoleTest(TestCase):
    def setUp(self) -> None:
        self.role = f"t_sandbox_{uuid.uuid4().hex[:8]}"
        self.mine = self._enqueue(SANDBOX_QUEUE)
        self.theirs = self._enqueue("executor")

    def _enqueue(self, queue: str) -> int:
        return PgQueueMessage.objects.create(
            queue_name=queue, message={"reply_key": f"reply-{queue}"}
        ).msg_id

    def _provision(self, *args: str, password: str | None = "s3cret") -> str:
        out = io.StringIO()
        env = {"SANDBOX_DB_PASSWORD": password} if password else {}
        with mock.patch.dict(os.environ, env, clear=False):
            if not password:
                os.environ.pop("SANDBOX_DB_PASSWORD", None)
            call_command(
                "provision_sandbox_db_role",
                "--role",
                self.role,
                *args,
                stdout=out,
            )
        return out.getvalue()

    def _as_role(self, statement: str, params=()):
        """Run ``statement`` as the sandbox role; rows if it returns any."""
        with connection.cursor() as cur:
            cur.execute("SAVEPOINT as_role")
            cur.execute(f'SET ROLE "{self.role}"')
            try:
                cur.execute(statement, params)
                rows = cur.fetchall() if cur.description else cur.rowcount
            except Exception:
                cur.execute("ROLLBACK TO SAVEPOINT as_role")
                cur.execute("RESET ROLE")
                raise
            cur.execute("RESET ROLE")
            cur.execute("RELEASE SAVEPOINT as_role")
            return rows


class TestTheSandboxCanDoItsQueueWork(_RoleTest):
    def setUp(self) -> None:
        super().setUp()
        self._provision()

    def test_claims_only_its_own_queue(self) -> None:
        msg = _q("pg_queue_message")
        claimed = self._as_role(
            f"""
            WITH locked AS (
                SELECT msg_id FROM {msg}
                 WHERE queue_name = %s AND state = 'ready'
                 ORDER BY priority DESC, msg_id
                   FOR UPDATE SKIP LOCKED LIMIT 10
            ), claimed AS (
                UPDATE {msg} q SET state = 'claimed',
                       vt = now() + make_interval(secs => 30),
                       read_ct = read_ct + 1
                  FROM locked WHERE q.msg_id = locked.msg_id
                RETURNING q.msg_id
            ) SELECT msg_id FROM claimed
            """,
            [SANDBOX_QUEUE],
        )
        assert [r[0] for r in claimed] == [self.mine]

    def test_renews_and_acks_its_message(self) -> None:
        msg = _q("pg_queue_message")
        renewed = self._as_role(
            f"UPDATE {msg} SET vt = now() + make_interval(secs => 30) "
            "WHERE msg_id = %s",
            [self.mine],
        )
        acked = self._as_role(f"DELETE FROM {msg} WHERE msg_id = %s", [self.mine])
        assert (renewed, acked) == (1, 1)

    def test_writes_a_task_result(self) -> None:
        inserted = self._as_role(
            f"INSERT INTO {_q('pg_task_result')} "
            "(task_id, status, result, error, created_at) "
            "VALUES (%s, 'SUCCESS', '{}', '', now()) "
            "ON CONFLICT (task_id) DO NOTHING",
            [str(uuid.uuid4())],
        )
        assert inserted == 1


class TestTheSandboxCannotReachAnythingElse(_RoleTest):
    def setUp(self) -> None:
        super().setUp()
        self._provision()

    def test_cannot_see_another_queues_messages_or_their_reply_keys(self) -> None:
        rows = self._as_role(f"SELECT msg_id, message FROM {_q('pg_queue_message')}")
        assert [r[0] for r in rows] == [self.mine]

    def test_cannot_change_or_delete_another_queues_message(self) -> None:
        msg = _q("pg_queue_message")
        assert self._as_role(f"DELETE FROM {msg} WHERE msg_id = %s", [self.theirs]) == 0
        assert (
            self._as_role(
                f"UPDATE {msg} SET state = 'claimed' WHERE msg_id = %s", [self.theirs]
            )
            == 0
        )

    def test_cannot_move_its_message_into_another_queue(self) -> None:
        with self.assertRaises(ProgrammingError):
            self._as_role(
                f"UPDATE {_q('pg_queue_message')} SET queue_name = 'executor' "
                "WHERE msg_id = %s",
                [self.mine],
            )

    def test_cannot_enqueue(self) -> None:
        with self.assertRaises(ProgrammingError):
            self._as_role(
                f"INSERT INTO {_q('pg_queue_message')} (queue_name, message) "
                "VALUES ('executor', '{}')"
            )

    def test_cannot_read_task_results(self) -> None:
        """Results are other tasks' extraction output."""
        with self.assertRaises(ProgrammingError):
            self._as_role(f"SELECT * FROM {_q('pg_task_result')}")

    def test_cannot_touch_any_other_table(self) -> None:
        with self.assertRaises(ProgrammingError):
            self._as_role(f"SELECT * FROM {_q('pg_barrier_state')}")


class TestProvisioning(_RoleTest):
    def test_is_idempotent_and_drops_a_grant_added_by_hand(self) -> None:
        self._provision()
        with connection.cursor() as cur:
            cur.execute(f'GRANT SELECT ON {_q("pg_task_result")} TO "{self.role}"')
        self._provision()
        with self.assertRaises(ProgrammingError):
            self._as_role(f"SELECT * FROM {_q('pg_task_result')}")

    def test_a_new_role_needs_a_password(self) -> None:
        with self.assertRaisesRegex(CommandError, "SANDBOX_DB_PASSWORD"):
            self._provision(password=None)

    def test_an_existing_role_keeps_its_password_without_one(self) -> None:
        self._provision()
        assert "password unchanged" in self._provision(password=None)

    def test_print_sql_changes_nothing_and_never_shows_the_password(self) -> None:
        out = self._provision("--print-sql", password="do-not-print-me")
        assert "do-not-print-me" not in out
        assert "<redacted>" in out
        assert "CREATE POLICY" in out
        with connection.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [self.role])
            assert cur.fetchone() is None

    def test_refuses_when_rls_would_lock_another_role_out(self) -> None:
        other = f"t_reader_{uuid.uuid4().hex[:8]}"
        with connection.cursor() as cur:
            cur.execute(f'CREATE ROLE "{other}" NOLOGIN')
            cur.execute(f'GRANT SELECT ON {_q("pg_queue_message")} TO "{other}"')
        with self.assertRaisesRegex(CommandError, other):
            self._provision()

    def test_refuses_when_rls_is_forced_on_the_owner(self) -> None:
        with connection.cursor() as cur:
            cur.execute(f"ALTER TABLE {_q('pg_queue_message')} FORCE ROW LEVEL SECURITY")
        with self.assertRaisesRegex(CommandError, "FORCE ROW LEVEL SECURITY"):
            self._provision()
