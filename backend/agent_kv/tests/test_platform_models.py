"""Which model runs each role of a `kv` job: the caller's own, or Unstract's."""

import pytest
from rest_framework import serializers

from agent_kv.platform_models import echo_adapters, is_platform_id, resolve_kv_adapters
from unstract.sdk1.constants import PlatformModelIds

A = "11111111-1111-1111-1111-111111111111"
B = "22222222-2222-2222-2222-222222222222"
X = "33333333-3333-3333-3333-333333333333"
ALL_PLATFORM = {role: f"platform:{role}" for role in PlatformModelIds.ROLES}


def _message(exc_info) -> str:
    return str(exc_info.value.detail)


def test_nothing_sent_runs_every_role_on_platform_models():
    assert resolve_kv_adapters({}, platform_enabled=True) == ALL_PLATFORM


def test_nothing_sent_is_refused_when_platform_models_are_off():
    with pytest.raises(serializers.ValidationError) as e:
        resolve_kv_adapters({}, platform_enabled=False)
    for role in ("llm", "lite_llm", "x2text"):
        assert role in _message(e)
    assert "ink_llm" not in _message(e)


def test_llm_alone_covers_the_other_llm_roles_and_uses_platform_ocr():
    assert resolve_kv_adapters({"llm": A}, platform_enabled=True) == {
        "llm": A,
        "lite_llm": A,
        "ink_llm": A,
        "x2text": "platform:x2text",
    }


def test_llm_with_lite_llm_and_x2text_uses_each():
    assert resolve_kv_adapters(
        {"llm": A, "lite_llm": B, "x2text": X}, platform_enabled=True
    ) == {"llm": A, "lite_llm": B, "ink_llm": A, "x2text": X}


def test_only_x2text_keeps_platform_llm_roles():
    assert resolve_kv_adapters({"x2text": X}, platform_enabled=True) == {
        "llm": "platform:llm",
        "lite_llm": "platform:lite_llm",
        "ink_llm": "platform:ink_llm",
        "x2text": X,
    }


def test_lite_llm_without_llm_is_refused():
    with pytest.raises(serializers.ValidationError) as e:
        resolve_kv_adapters({"lite_llm": B}, platform_enabled=True)
    assert "lite_llm needs llm" in _message(e)


def test_caller_ocr_refused_when_not_allowed():
    with pytest.raises(serializers.ValidationError) as e:
        resolve_kv_adapters(
            {"llm": A, "x2text": X}, platform_enabled=True, caller_ocr_allowed=False
        )
    assert "x2text: OCR is provided by this service" in _message(e)
    assert "adapters" in e.value.detail


def test_caller_ocr_allowed_by_default():
    out = resolve_kv_adapters({"llm": A, "x2text": X}, platform_enabled=True)
    assert out["x2text"] == X


def test_platform_ocr_fills_in_when_not_allowed():
    out = resolve_kv_adapters({"llm": A}, platform_enabled=True, caller_ocr_allowed=False)
    assert out["x2text"] == "platform:x2text"


def test_ocr_setting_ignored_when_platform_models_off():
    out = resolve_kv_adapters(
        {"llm": A, "lite_llm": B, "x2text": X},
        platform_enabled=False,
        caller_ocr_allowed=False,
    )
    assert out["x2text"] == X


def test_off_requires_all_three_roles_and_names_the_missing_ones():
    with pytest.raises(serializers.ValidationError) as e:
        resolve_kv_adapters({"llm": A, "x2text": X}, platform_enabled=False)
    assert "lite_llm" in _message(e)


def test_off_with_all_three_roles_sets_ink_llm_to_llm():
    assert resolve_kv_adapters(
        {"llm": A, "lite_llm": B, "x2text": X}, platform_enabled=False
    ) == {"llm": A, "lite_llm": B, "ink_llm": A, "x2text": X}


def test_own_llm_moves_every_llm_role_off_platform():
    m = resolve_kv_adapters({"llm": A}, platform_enabled=True)
    assert m == {"llm": A, "lite_llm": A, "ink_llm": A, "x2text": "platform:x2text"}
    assert not any(is_platform_id(m[r]) for r in ("llm", "lite_llm", "ink_llm"))


def test_the_result_has_exactly_the_four_roles():
    for sent in ({}, {"llm": A}, {"x2text": X}):
        assert set(resolve_kv_adapters(sent, platform_enabled=True)) == set(
            PlatformModelIds.ROLES
        )


@pytest.mark.parametrize("role", PlatformModelIds.ROLES)
def test_is_platform_id_accepts_the_four_ids(role):
    assert is_platform_id(f"platform:{role}")


@pytest.mark.parametrize(
    "value", ["platform:", "platform:embedding", A, "", None, 3, ["platform:llm"]]
)
def test_is_platform_id_refuses_everything_else(value):
    assert not is_platform_id(value)


def test_echo_shows_labels_for_platform_roles_only():
    assert echo_adapters({"llm": "platform:llm", "x2text": X}, {"llm": "Model A"}) == {
        "llm": "Model A",
        "x2text": X,
    }
    assert echo_adapters({"ink_llm": "platform:ink_llm"}, {}) == {"ink_llm": "platform"}


def test_echo_leaves_a_callers_own_id_alone_even_when_a_label_exists():
    assert echo_adapters({"llm": A}, {"llm": "Model A"}) == {"llm": A}
