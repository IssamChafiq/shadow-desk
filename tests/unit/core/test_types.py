from __future__ import annotations

import datetime as dt

import pytest

from shadowdesk.core.types import Fill, Side, TargetPortfolio, TargetPortfolioError

D = dt.date(2024, 1, 2)


def test_target_requires_reasons_for_non_zero_weights() -> None:
    with pytest.raises(TargetPortfolioError, match="no reason"):
        TargetPortfolio(D, {"FAKEA": 0.5})
    with pytest.raises(TargetPortfolioError, match="no reason"):
        TargetPortfolio(D, {"FAKEA": 0.5}, {"FAKEA": "   "})
    ok = TargetPortfolio(D, {"FAKEA": 0.5, "FAKEB": 0.0}, {"FAKEA": "trend up"})
    assert ok.gross == 0.5 and ok.rebalance


@pytest.mark.parametrize("weight", [1.01, -1.5, float("nan"), float("inf")])
def test_target_rejects_weights_outside_unit_interval(weight: float) -> None:
    with pytest.raises(TargetPortfolioError, match="outside"):
        TargetPortfolio(D, {"FAKEA": weight}, {"FAKEA": "x"})


def test_target_is_immutable_and_keep_means_no_rebalance() -> None:
    weights = {"FAKEA": 0.5}
    target = TargetPortfolio(D, weights, {"FAKEA": "x"}, {"FAKEA": {"z": 1.0}})
    weights["FAKEA"] = 0.9
    assert target.weights["FAKEA"] == 0.5
    with pytest.raises(TypeError):
        target.weights["FAKEA"] = 1.0  # type: ignore[index]
    keep = TargetPortfolio.keep(D)
    assert not keep.rebalance and dict(keep.weights) == {}


def test_fill_signed_quantity_and_notional() -> None:
    fill = Fill(D, "FAKEA", Side.SELL, 10, 100.0, 99.98, 1.0, 0.2, "exit", D)
    assert fill.signed_quantity == -10
    assert fill.notional == pytest.approx(999.8)
