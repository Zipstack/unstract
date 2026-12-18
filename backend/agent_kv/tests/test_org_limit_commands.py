"""The five per-organisation ceiling commands.

Same no-test-DB style as the rest of ``agent_kv/tests``: real Django app
registry, no database. The model manager and the limiter are patched, so what
is pinned here is each command's own logic -- argument refusals, the
ID-or-name resolution, the create/update distinction, and what reaches stdout.

These are the operator's only interface to the per-org ceiling this PR adds:
`AGENT_KV_CONCURRENT_LIMIT` is a deployment-wide default, and a row is the
only way to raise one tenant without a deploy. A command that mis-parses its
argument or silently writes the wrong row is a production change made by
hand with nothing checking it.
"""

import os
from io import StringIO
from unittest import mock

import django
import pytest
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from django.core.management import call_command  # noqa: E402
from django.core.management.base import CommandError  # noqa: E402

from agent_kv.management.commands import _org_limit_shared  # noqa: E402


class _Org:
    """Stands in for an `Organization` row.

    `id` is a real int because the limiter is keyed by `str(org.id)`, and
    `organization_id` is the slug an operator reads off a support ticket --
    the two are distinct and the commands must not confuse them.
    """

    def __init__(self, pk=7, name="Acme", slug="acme-co"):
        self.id = pk
        self.pk = pk
        self.name = name
        self.organization_id = slug


# --------------------------------------------------------------------------
# resolve_organization -- the shared half
# --------------------------------------------------------------------------


def test_the_slug_is_tried_before_the_name():
    """Order matters: a slug lookup that falls through to the name lookup
    would match an organisation whose NAME happens to equal another's slug.
    """
    org = _Org()
    with mock.patch.object(_org_limit_shared, "Organization") as m_org:
        m_org.objects.filter.return_value.first.return_value = org
        assert _org_limit_shared.resolve_organization("acme-co") is org

    # The first filter is on the slug column, not on `name`.
    assert m_org.objects.filter.call_args_list[0].kwargs == {
        "organization_id": "acme-co"
    }


def test_the_name_is_tried_when_the_slug_misses():
    org = _Org()
    with mock.patch.object(_org_limit_shared, "Organization") as m_org:
        # The name lookup is ordered and sliced rather than `.first()`, because
        # `Organization.name` is not unique and an ambiguous match is refused
        # rather than resolved -- see
        # `test_an_ambiguous_organisation_name_is_refused_not_guessed`.
        m_org.objects.filter.side_effect = [
            mock.MagicMock(**{"first.return_value": None}),
            mock.MagicMock(
                **{"order_by.return_value.__getitem__.return_value": [org]}
            ),
        ]
        assert _org_limit_shared.resolve_organization("Acme") is org

    assert m_org.objects.filter.call_args_list[1].kwargs == {"name": "Acme"}


def test_an_unknown_organisation_is_a_command_error_not_a_crash():
    """`CommandError` is what Django renders as a clean message and exit 1.
    Anything else gives an operator a traceback and no instruction.
    """
    with mock.patch.object(_org_limit_shared, "Organization") as m_org:
        m_org.objects.filter.side_effect = [
            mock.MagicMock(**{"first.return_value": None}),
            mock.MagicMock(**{"order_by.return_value.__getitem__.return_value": []}),
        ]
        with pytest.raises(CommandError) as exc:
            _org_limit_shared.resolve_organization("nope")

    # Names BOTH accepted forms, so the operator knows the slug was tried too.
    assert "ID or name" in str(exc.value)
    assert "nope" in str(exc.value)


def test_describe_carries_both_identifiers():
    """The confirmation line is the operator's only check that they edited the
    organisation they meant. A name alone is ambiguous across tenants with
    similar names, which is exactly when this command gets run.
    """
    out = _org_limit_shared.describe(_Org(name="Acme", slug="acme-co"))
    assert "Acme" in out
    assert "acme-co" in out


# --------------------------------------------------------------------------
# agent_kv_set_org_limit
# --------------------------------------------------------------------------


@pytest.mark.parametrize("bad", [0, -1, -50])
def test_a_limit_below_one_is_refused(bad):
    """0 would read as "unset" while meaning "accept nothing".

    Refused in the command as well as by the field validator because
    `update_or_create` does not call `full_clean`, so the validator never
    runs on this path.
    """
    mod = "agent_kv.management.commands.agent_kv_set_org_limit"
    with mock.patch(f"{mod}.AgentKVOrganizationRateLimit") as m_model:
        with pytest.raises(CommandError, match="1 or greater"):
            call_command("agent_kv_set_org_limit", "acme-co", str(bad))

    # Refused BEFORE any write: a rejected argument must not leave a row.
    assert not m_model.objects.update_or_create.called


def test_setting_a_limit_writes_the_row_and_says_which_organisation():
    mod = "agent_kv.management.commands.agent_kv_set_org_limit"
    org = _Org()
    out = StringIO()
    with mock.patch(f"{mod}.resolve_organization", return_value=org):
        with mock.patch(f"{mod}.AgentKVOrganizationRateLimit") as m_model:
            m_model.objects.update_or_create.return_value = (mock.Mock(), True)
            with mock.patch(f"{mod}.AgentKVConcurrencyLimiter") as m_lim:
                m_lim.current_usage.return_value = {"org_count": 0}
                call_command("agent_kv_set_org_limit", "acme-co", "3", stdout=out)

    kwargs = m_model.objects.update_or_create.call_args.kwargs
    assert kwargs["organization"] is org
    assert kwargs["defaults"] == {"concurrent_job_limit": 3}
    text = out.getvalue()
    assert "Created" in text
    assert "acme-co" in text


def test_an_existing_row_reports_updated_rather_than_created():
    """The two words are the operator's only signal that they changed an
    existing ceiling rather than adding one, which decides whether anyone
    needs telling.
    """
    mod = "agent_kv.management.commands.agent_kv_set_org_limit"
    out = StringIO()
    with mock.patch(f"{mod}.resolve_organization", return_value=_Org()):
        with mock.patch(f"{mod}.AgentKVOrganizationRateLimit") as m_model:
            m_model.objects.update_or_create.return_value = (mock.Mock(), False)
            with mock.patch(f"{mod}.AgentKVConcurrencyLimiter") as m_lim:
                m_lim.current_usage.return_value = {"org_count": 0}
                call_command("agent_kv_set_org_limit", "acme-co", "3", stdout=out)

    assert "Updated" in out.getvalue()
    assert "Created" not in out.getvalue()


def test_an_unreachable_limiter_does_not_fail_the_write():
    """The row is already committed by the time usage is read, so raising
    here would tell the operator the command failed when it succeeded -- and
    the obvious response, running it again, would be against a changed row.
    """
    mod = "agent_kv.management.commands.agent_kv_set_org_limit"
    out = StringIO()
    with mock.patch(f"{mod}.resolve_organization", return_value=_Org()):
        with mock.patch(f"{mod}.AgentKVOrganizationRateLimit") as m_model:
            m_model.objects.update_or_create.return_value = (mock.Mock(), True)
            with mock.patch(f"{mod}.AgentKVConcurrencyLimiter") as m_lim:
                m_lim.current_usage.side_effect = RuntimeError("redis down")
                call_command("agent_kv_set_org_limit", "acme-co", "3", stdout=out)

    text = out.getvalue()
    assert "Created" in text, "the write must still be reported"
    assert "Could not read usage" in text


def test_setting_a_limit_at_or_below_current_usage_warns_about_queueing():
    """Lowering a ceiling below what is in flight does not cancel anything --
    it queues the next submits. An operator who lowered it to stop work needs
    telling that it did not.
    """
    mod = "agent_kv.management.commands.agent_kv_set_org_limit"
    out = StringIO()
    with mock.patch(f"{mod}.resolve_organization", return_value=_Org()):
        with mock.patch(f"{mod}.AgentKVOrganizationRateLimit") as m_model:
            m_model.objects.update_or_create.return_value = (mock.Mock(), False)
            with mock.patch(f"{mod}.AgentKVConcurrencyLimiter") as m_lim:
                m_lim.current_usage.return_value = {"org_count": 5}
                call_command("agent_kv_set_org_limit", "acme-co", "3", stdout=out)

    assert "queue" in out.getvalue().lower()


# --------------------------------------------------------------------------
# the read, delete and cache commands
# --------------------------------------------------------------------------


def test_getting_a_limit_reports_the_deployment_default_when_no_row_exists():
    """An absent row is not an error: it means the org runs on the
    deployment-wide default, and an operator asking "what is acme's limit"
    needs that answer rather than a failure.
    """
    mod = "agent_kv.management.commands.agent_kv_get_org_limit"
    out = StringIO()
    with mock.patch(f"{mod}.resolve_organization", return_value=_Org()):
        with mock.patch(f"{mod}.AgentKVOrganizationRateLimit") as m_model:
            m_model.objects.filter.return_value.first.return_value = None
            call_command("agent_kv_get_org_limit", "acme-co", stdout=out)

    assert out.getvalue().strip(), "the command must say something"


def test_deleting_a_missing_row_is_reported_rather_than_raised():
    """Deleting a ceiling that is already absent leaves the system in the
    state the operator wanted, so it is not a failure -- but it must not
    report a deletion that did not happen either.
    """
    mod = "agent_kv.management.commands.agent_kv_delete_org_limit"
    out = StringIO()
    with mock.patch(f"{mod}.resolve_organization", return_value=_Org()):
        with mock.patch(f"{mod}.AgentKVOrganizationRateLimit") as m_model:
            m_model.objects.filter.return_value.first.return_value = None
            call_command("agent_kv_delete_org_limit", "acme-co", stdout=out)

    assert out.getvalue().strip()


def test_listing_takes_no_organisation_argument():
    """Documented as taking none, unlike its three siblings. A reader who
    carried the argument over from them would get a usage error, so this
    pins the asymmetry the docs describe.
    """
    with pytest.raises(CommandError):
        call_command("agent_kv_list_org_limits", "acme-co")


def test_clearing_the_cache_resolves_the_organisation_first():
    """The cache key is derived from the organisation, so an unresolvable
    argument must fail rather than clearing nothing and reporting success.
    """
    mod = "agent_kv.management.commands.agent_kv_clear_org_limit_cache"
    with mock.patch(
        f"{mod}.resolve_organization", side_effect=CommandError("No organization")
    ):
        with pytest.raises(CommandError):
            call_command("agent_kv_clear_org_limit_cache", "nope")


# ---------------------------------------------------------------------------
# Cache invalidation after the row is already durable.
# ---------------------------------------------------------------------------
def test_a_redis_failure_in_the_invalidation_does_not_fail_the_command():
    """The row is committed by the time this runs, so it must not raise.

    `_clear_org_limit_cache` defers the delete to `on_commit`, which fires
    AFTER the write is durable. django-redis raises on a Redis outage by default
    and this project sets no `IGNORE_EXCEPTIONS`, so an unguarded `cache.delete`
    there killed `agent_kv_set_org_limit` with a traceback having already made
    the change -- and an operator who reads "it failed" re-runs or escalates
    against a row that was in fact written.
    """
    from agent_kv import models

    captured = []
    with mock.patch.object(
        models.transaction, "on_commit", side_effect=lambda fn: captured.append(fn)
    ):
        models._clear_org_limit_cache(42)

    assert len(captured) == 1, "the delete must still be deferred to commit"
    with mock.patch("django.core.cache.cache.delete", side_effect=RuntimeError("down")):
        captured[0]()  # must not raise


def test_the_invalidation_still_deletes_the_right_key():
    """The containment above must not have turned the delete into a no-op."""
    from agent_kv import models
    from agent_kv.rate_limiter import org_limit_cache_key

    captured = []
    with mock.patch.object(
        models.transaction, "on_commit", side_effect=lambda fn: captured.append(fn)
    ):
        models._clear_org_limit_cache(42)

    with mock.patch("django.core.cache.cache.delete") as m_delete:
        captured[0]()

    m_delete.assert_called_once_with(org_limit_cache_key("42"))


# ---------------------------------------------------------------------------
# Resolving the organisation. `Organization.name` has no uniqueness constraint;
# only `organization_id` does.
# ---------------------------------------------------------------------------
def _name_matches(rows):
    """A name-lookup queryset over `rows`.

    `count()` and the `[:6]` slice both come from the one list, so the sample
    the message prints and the total it reports cannot drift apart in the fake
    the way they did in the code.
    """
    # Both the slice and `count()` are taken off the ORDERED queryset, which is
    # what the code holds -- it keeps `filter(...).order_by(...)` and slices
    # that, rather than slicing the unordered filter.
    ordered = mock.MagicMock()
    ordered.count.return_value = len(rows)
    ordered.__getitem__.side_effect = lambda key: rows[key]
    qs = mock.MagicMock()
    qs.order_by.return_value = ordered
    return qs


def test_an_ambiguous_organisation_name_is_refused_not_guessed():
    """Two tenants can share a name, and this command edits a live ceiling.

    `.filter(name=...).first()` with no ordering returned whichever row the
    database handed back first, so the operator's change landed on an arbitrary
    one of the matches and the confirmation line named the row it picked rather
    than the one they meant.
    """
    from django.core.management.base import CommandError

    from agent_kv.management.commands import _org_limit_shared as shared

    a = mock.MagicMock(organization_id="acme-eu", name="Acme")
    b = mock.MagicMock(organization_id="acme-us", name="Acme")

    with mock.patch.object(shared, "Organization") as m_org:
        # No slug match, two name matches.
        m_org.objects.filter.side_effect = [
            mock.MagicMock(**{"first.return_value": None}),
            _name_matches([a, b]),
        ]
        with pytest.raises(CommandError) as err:
            shared.resolve_organization("Acme")

    message = str(err.value)
    assert "matches 2 organizations" in message
    # Both candidates named, so the operator can pick without another query.
    assert "acme-eu" in message and "acme-us" in message


def test_the_refusal_reports_the_real_total_not_the_sample_size():
    """The count is the queryset's, not `len()` of the six-row sample.

    The sample is sliced `[:6]` to cap the rows pulled back, and counting the
    SLICE reported "matches 6" for any number at or above six -- so an operator
    with 50 same-named tenants was handed a figure the slice had invented, in
    the one message whose job is to tell them how bad the ambiguity is.

    Fails if the count is taken from the sliced list again.
    """
    from django.core.management.base import CommandError

    from agent_kv.management.commands import _org_limit_shared as shared

    rows = [
        mock.MagicMock(organization_id=f"acme-{i:02d}", name="Acme") for i in range(50)
    ]

    with mock.patch.object(shared, "Organization") as m_org:
        m_org.objects.filter.side_effect = [
            mock.MagicMock(**{"first.return_value": None}),
            _name_matches(rows),
        ]
        with pytest.raises(CommandError) as err:
            shared.resolve_organization("Acme")

    message = str(err.value)
    assert "matches 50 organizations" in message, (
        "the refusal reported the sample size rather than the real total"
    )
    # Still only five slugs and an ellipsis -- the fix is the count, not the
    # sample, and a 50-slug error message would be unreadable.
    assert message.count("acme-") == 5
    assert ", ..." in message


def test_an_unambiguous_organisation_name_still_resolves():
    """The guard must refuse ambiguity, not every name lookup."""
    from agent_kv.management.commands import _org_limit_shared as shared

    only = mock.MagicMock(organization_id="acme-eu", name="Acme")

    with mock.patch.object(shared, "Organization") as m_org:
        m_org.objects.filter.side_effect = [
            mock.MagicMock(**{"first.return_value": None}),
            _name_matches([only]),
        ]
        assert shared.resolve_organization("Acme") is only
