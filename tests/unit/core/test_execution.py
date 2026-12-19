from __future__ import annotations

import math

import pytest
from pydantic import ValidationError

from shadowdesk.core.execution import ExecutionConfig
from shadowdesk.core.types import FillTiming, Side
from shadowdesk.settings import CostDefaults


def test_defaults_are_the_spec_defaults_and_costs_are_on() -> None:
    cfg = ExecutionConfig()
    assert cfg.fill_timing is FillTiming.NEXT_OPEN
    assert (cfg.commission_bps, cfg.commission_min, cfg.half_spread_bps, cfg.impact_k) == (
        5.0,
        1.0,
        2.0,
        0.0,
    )
    assert cfg.rebalance_band == 0.02 and not cfg.fractional_shares and not cfg.allow_short
    assert cfg.borrow_cost_bps_per_year == 50 and cfg.cash_rate_annual == 0
    assert not cfg.frictionless
    assert ExecutionConfig.from_costs(CostDefaults()) == cfg


def test_frictionless_only_when_every_cost_is_zero() -> None:
    free = ExecutionConfig(commission_bps=0, commission_min=0, half_spread_bps=0)
    assert free.frictionless
    assert not free.model_copy(update={"impact_k": 0.1}).frictionless


def test_overrides_are_validated() -> None:
    with pytest.raises(ValidationError):
        ExecutionConfig.from_costs(CostDefaults(), gross_cap=3.0)
    assert ExecutionConfig.from_costs(CostDefaults(), commission_bps=1).commission_bps == 1


def test_commission_is_bps_with_a_minimum() -> None:
    cfg = ExecutionConfig()
    assert cfg.commission_cents(9899.98) == 495  # 0.0005 x 9899.98 = 4.94999
    assert cfg.commission_cents(1000.0) == 100  # 0.50 < 1.00 minimum
    assert cfg.commission_cents(0.0) == 0


def test_slippage_half_spread_plus_square_root_impact() -> None:
    cfg = ExecutionConfig(impact_k=0.5)
    # 2 bps + 0.5 x 1 % daily vol x sqrt(4 % of ADV) = 2 + 0.5 x 0.01 x 0.2 x 1e4 = 12 bps
    assert cfg.slippage_bps(0.01, 0.04) == pytest.approx(12.0)
    assert cfg.slippage_bps(math.nan, 0.04) == 2.0
    assert ExecutionConfig().slippage_bps(0.01, 0.04) == 2.0


def test_fill_price_moves_against_the_trader() -> None:
    assert ExecutionConfig.fill_price(101.0, Side.BUY, 2.0) == pytest.approx(101.0202)
    assert ExecutionConfig.fill_price(54.0, Side.SELL, 2.0) == pytest.approx(53.9892)


def test_daily_rates() -> None:
    cfg = ExecutionConfig(cash_rate_annual=0.0252)
    assert cfg.daily_borrow_rate() == pytest.approx(0.005 / 252)
    assert cfg.daily_cash_rate() == pytest.approx(0.0001)
