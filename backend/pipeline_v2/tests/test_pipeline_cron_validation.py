import pytest
from pipeline_v2.serializers.crud import PipelineSerializer
from rest_framework.exceptions import ValidationError


@pytest.mark.parametrize("expression", ["0 9 * *", "0 0 9 * * *"])
def test_rejects_cron_with_wrong_field_count(expression: str) -> None:
    with pytest.raises(ValidationError, match="five fields"):
        PipelineSerializer().validate_cron_string(expression)


def test_accepts_five_field_daily_cron() -> None:
    expression = "0 9 * * *"

    assert PipelineSerializer().validate_cron_string(expression) == expression
