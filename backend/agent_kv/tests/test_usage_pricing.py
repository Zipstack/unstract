"""`priced_usage`: a platform-funded job reports the deployment's price as cost."""

import logging
import os
from unittest import mock

import django
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from agent_kv import usage_pricing  # noqa: E402
from agent_kv.models import AgentKVJob, Funding  # noqa: E402

_PLUGIN = "agent_kv.usage_pricing.get_plugin"
_USAGE = {"pages": 2, "total_cost": 0.004, "llm_calls": 3}


def _job(funding):
    return AgentKVJob(llm_funding=funding, ocr_funding=Funding.OWN)


def test_own_job_unchanged():
    pricer = mock.Mock()
    with mock.patch(_PLUGIN, return_value={"usage_pricer": pricer}):
        out = usage_pricing.priced_usage(_job(Funding.OWN), _USAGE)
    assert out is _USAGE
    assert out == {"pages": 2, "total_cost": 0.004, "llm_calls": 3}
    pricer.assert_not_called()


def test_non_dict_summary_unchanged():
    assert usage_pricing.priced_usage(_job(Funding.PLATFORM), None) is None
    assert usage_pricing.priced_usage(_job(Funding.PLATFORM), "x") == "x"


def test_platform_job_without_pricer_hides_cost():
    for plugin in (None, {}, {"usage_reporter": None}):
        with mock.patch(_PLUGIN, return_value=plugin):
            out = usage_pricing.priced_usage(_job(Funding.PLATFORM), _USAGE)
        assert out == {"pages": 2, "total_cost": None, "llm_calls": 3}
    assert _USAGE["total_cost"] == 0.004  # the input is not mutated


def test_platform_job_uses_pricer():
    pricer = mock.Mock(return_value={"total_cost": 0.5})
    job = _job(Funding.PLATFORM)
    with mock.patch(_PLUGIN, return_value={"usage_pricer": pricer}):
        out = usage_pricing.priced_usage(job, _USAGE)
    assert out == {"pages": 2, "total_cost": 0.5, "llm_calls": 3}
    assert pricer.call_args.args[0] is job


def test_free_trial_job_is_priced():
    pricer = mock.Mock(return_value={"total_cost": 0.0})
    with mock.patch(_PLUGIN, return_value={"usage_pricer": pricer}):
        out = usage_pricing.priced_usage(_job(Funding.FREE_TRIAL), _USAGE)
    assert out["total_cost"] == 0.0


def test_pricer_error_hides_cost(caplog):
    pricer = mock.Mock(side_effect=RuntimeError("boom"))
    job = _job(Funding.PLATFORM)
    with mock.patch(_PLUGIN, return_value={"usage_pricer": pricer}):
        with caplog.at_level(logging.WARNING):
            out = usage_pricing.priced_usage(job, _USAGE)
    assert out == {"pages": 2, "total_cost": None, "llm_calls": 3}
    assert str(job.id) in caplog.text


def test_plugin_lookup_error_hides_cost():
    with mock.patch(_PLUGIN, side_effect=RuntimeError("boom")):
        out = usage_pricing.priced_usage(_job(Funding.PLATFORM), _USAGE)
    assert out["total_cost"] is None


def test_non_numeric_price_hides_cost():
    for bad in (
        {},
        {"total_cost": "0.5"},
        {"total_cost": True},
        "x",
        None,
        {"total_cost": float("nan")},
    ):
        pricer = mock.Mock(return_value=bad)
        with mock.patch(_PLUGIN, return_value={"usage_pricer": pricer}):
            out = usage_pricing.priced_usage(_job(Funding.PLATFORM), _USAGE)
        assert out["total_cost"] is None


def test_pricer_cannot_change_pages():
    def pricer(job, usage):
        return {"pages": 99, "total_cost": 0.5, "extra": 1}

    with mock.patch(_PLUGIN, return_value={"usage_pricer": pricer}):
        out = usage_pricing.priced_usage(_job(Funding.PLATFORM), _USAGE)
    assert out == {"pages": 2, "total_cost": 0.5, "llm_calls": 3}


def test_pricer_cannot_mutate_the_executors_summary():
    def pricer(job, usage):
        usage["pages"] = 99
        return {"total_cost": 0.5}

    usage = dict(_USAGE)
    with mock.patch(_PLUGIN, return_value={"usage_pricer": pricer}):
        out = usage_pricing.priced_usage(_job(Funding.PLATFORM), usage)
    assert out["pages"] == 2


def test_a_parents_cost_is_the_sum_of_its_childrens_priced_costs():
    from types import SimpleNamespace

    from agent_kv import multi

    job = _job(Funding.PLATFORM)
    with mock.patch(
        _PLUGIN, return_value={"usage_pricer": lambda j, u: {"total_cost": 0.25}}
    ):
        children = [
            SimpleNamespace(
                usage_summary=usage_pricing.priced_usage(
                    job, {"pages": 2, "total_cost": 0.001}
                ),
                pages_total=2,
            )
            for _ in range(2)
        ]
    assert multi.summed_usage(children)["total_cost"] == 0.5
