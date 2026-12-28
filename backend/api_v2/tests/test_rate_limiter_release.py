"""`release_slot` builds its Redis key from the org id, however it is passed.

Redis is patched at the module binding, so no server is needed.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from account_v2.models import Organization
from django.test import SimpleTestCase

from api_v2.rate_limiter import APIDeploymentRateLimiter


class ReleaseSlotKeyTest(SimpleTestCase):
    def _release(self, org_arg) -> list:
        """Release against a stubbed pipeline; return its zrem calls."""
        pipe = MagicMock()
        with patch("api_v2.rate_limiter.redis_cache") as redis:
            redis.pipeline.return_value = pipe
            APIDeploymentRateLimiter.release_slot(org_arg, "exec-1")
        return pipe.zrem.call_args_list

    def test_an_id_string_targets_that_org_s_zset(self) -> None:
        calls = self._release("org-uuid-9")

        self.assertEqual(
            calls[0].args,
            ("api_deployment:rate_limit:org:org-uuid-9", "exec-1"),
        )

    def test_an_organization_instance_targets_the_same_key(self) -> None:
        """The instance must not reach the key template."""
        calls = self._release(Organization(organization_id="org-uuid-9"))

        self.assertEqual(
            calls[0].args,
            ("api_deployment:rate_limit:org:org-uuid-9", "exec-1"),
        )

    def test_the_global_zset_is_released_either_way(self) -> None:
        """The second ZREM keys off a constant, so it is org-independent."""
        for arg in ("org-uuid-9", Organization(organization_id="org-uuid-9")):
            with self.subTest(arg=type(arg).__name__):
                calls = self._release(arg)

                self.assertEqual(
                    calls[1].args,
                    ("api_deployment:rate_limit:global", "exec-1"),
                )
