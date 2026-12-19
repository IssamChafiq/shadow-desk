from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from shadowdesk.core.money import from_cents, scale_cents, to_cents


@pytest.mark.parametrize(
    ("amount", "cents"),
    [
        (4.94999, 495),
        (0.005, 1),
        (0.004999, 0),
        (-0.005, -1),
        (9899.9796, 989998),
        (10581.8832, 1058188),
        (1.005, 101),  # the float is 1.00499999..., the decimal repr is 1.005: half up
        (123456789.125, 12345678913),
        (0.0, 0),
    ],
)
def test_to_cents_rounds_half_up_on_the_decimal_repr(amount: float, cents: int) -> None:
    assert to_cents(amount) == cents


def test_to_cents_rejects_non_finite() -> None:
    with pytest.raises(ValueError, match="cents"):
        to_cents(float("nan"))


@given(st.floats(min_value=-1e10, max_value=1e10, allow_nan=False))
def test_fast_path_matches_the_decimal_path(amount: float) -> None:
    from decimal import ROUND_HALF_UP, Decimal

    expected = int((Decimal(repr(amount)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    assert to_cents(amount) == expected


def test_scale_cents_and_back() -> None:
    assert scale_cents(989800, 98, 196) == 494900
    assert scale_cents(1000, 1, 3) == 333
    assert scale_cents(-1000, 2, 3) == -667
    assert from_cents(1050) == 10.5
    with pytest.raises(ZeroDivisionError):
        scale_cents(1, 1, 0)
