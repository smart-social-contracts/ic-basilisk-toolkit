"""The vendored sandbox host refuses a non-finite number in a field with
declared limits, as basilisk.sandbox does since 0.15.2."""

import pytest

from ic_basilisk_toolkit.basilisk_sandbox_host import ResultRejected, validate_result

CAP = {"classes": {"Order": "read_write"}}
SCHEMAS = {"Order": {"amount": {"type": (int, float), "min": 0, "max": 100}}}


def _write(value):
    return {"writes": [{"cls": "Order", "id": "1", "fields": {"amount": value}}]}


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_number_is_refused(value):
    with pytest.raises(ResultRejected, match="not a finite number"):
        validate_result(_write(value), CAP, SCHEMAS)


@pytest.mark.parametrize("value", [0, 50.5, 100])
def test_numbers_within_the_limits_pass(value):
    validate_result(_write(value), CAP, SCHEMAS)


def test_a_field_with_no_limits_takes_any_float():
    schemas = {"Order": {"amount": {"type": float}}}
    validate_result(_write(float("inf")), CAP, schemas)
