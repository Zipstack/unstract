"""Who paid for a job's models and OCR, and the pages it is billable for."""

import os

import django
from django.apps import apps

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend.settings.test")
if not apps.ready:
    django.setup()

from agent_kv.models import AgentKVJob, Funding  # noqa: E402
from agent_kv.page_ledger import (  # noqa: E402
    billable_pages,
    funding_of,
    is_platform_funded,
    reservation_pages,
)

_OWN_LLMS = {
    "llm": "11111111-1111-1111-1111-111111111111",
    "lite_llm": "22222222-2222-2222-2222-222222222222",
    "ink_llm": "33333333-3333-3333-3333-333333333333",
}
_OWN_OCR = "44444444-4444-4444-4444-444444444444"


def test_funding_platform_ids():
    adapters = {
        "llm": "platform:llm",
        "lite_llm": "platform:lite_llm",
        "ink_llm": "platform:ink_llm",
        "x2text": "platform:x2text",
    }

    assert funding_of(adapters, set()) == ("platform", "platform")


def test_funding_own_llm_with_platform_ocr():
    adapters = {**_OWN_LLMS, "x2text": "platform:x2text"}

    assert funding_of(adapters, set()) == ("own", "platform")


def test_funding_free_trial_adapter():
    adapters = {**_OWN_LLMS, "x2text": _OWN_OCR}

    assert funding_of(adapters, {_OWN_LLMS["llm"]}) == ("free_trial", "own")


def test_funding_platform_outranks_free_trial():
    adapters = {**_OWN_LLMS, "ink_llm": "platform:ink_llm", "x2text": _OWN_OCR}

    assert funding_of(adapters, {_OWN_LLMS["llm"]}) == ("platform", "own")


def test_funding_free_trial_ocr():
    adapters = {**_OWN_LLMS, "x2text": _OWN_OCR}

    assert funding_of(adapters, {_OWN_OCR}) == ("own", "free_trial")


def test_funding_values_are_the_enum():
    assert Funding.PLATFORM == "platform"
    assert Funding.FREE_TRIAL == "free_trial"
    assert Funding.OWN == "own"


def test_billable_pages_prefers_reported_pages():
    assert billable_pages({"pages": 7}, 9) == 7


def test_billable_pages_falls_back():
    assert billable_pages(None, 9) == 9
    assert billable_pages({"pages": "x"}, None) == 1
    assert billable_pages({"pages": -1}, None) == 1


def test_billable_pages_zero_reported_is_kept():
    assert billable_pages({"pages": 0}, 9) == 0


def test_billable_pages_bool_is_not_a_count():
    assert billable_pages({"pages": True}, 9) == 9


def test_is_platform_funded():
    assert is_platform_funded("own", "own") is False
    assert is_platform_funded("own", "platform") is True
    assert is_platform_funded("free_trial", "own") is True


def test_reservation_is_the_whole_document():
    assert reservation_pages(7) == 7


def test_reservation_of_an_unknown_or_zero_page_count_is_one():
    # Never 0, so every platform-funded job is checked and counted.
    assert reservation_pages(None) == 1
    assert reservation_pages(0) == 1


def test_the_page_count_has_a_full_organisation_created_index():
    """`platform_pages_used` reads one organisation's jobs since a date,
    multi-extractor children included, under the organisation's lock on every
    platform-funded submit. The dashboard's (organization, created_at) index is
    partial on ``parent IS NULL``, so it cannot serve that count.
    """
    index = next(
        (i for i in AgentKVJob._meta.indexes if i.name == "agent_kv_job_org_created_all"),
        None,
    )

    assert index is not None
    assert index.fields == ["organization", "created_at"]
    assert index.condition is None
