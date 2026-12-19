"""Execution model: timing, sizing rules and trading costs.

Every engine applies the same model. It is stored in full on every run, so a
result can always be traced back to the frictions that produced it.
"""

from __future__ import annotations

import math

from pydantic import BaseModel, ConfigDict, Field

from shadowdesk.core.money import to_cents
from shadowdesk.core.types import FillTiming, Side
from shadowdesk.settings import CostDefaults

TRADING_DAYS_PER_YEAR = 252
"""Sessions per year used for daily accruals and annualisation."""

VOLATILITY_LOOKBACK = 20
"""Sessions of returns and volumes behind the impact model's sigma and ADV."""


class ExecutionConfig(BaseModel):
    """How orders are timed, sized and charged. Costs are on by default.

    Defaults equal ``config/settings.yaml``; :meth:`from_costs`
    builds one from the configured defaults.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    fill_timing: FillTiming = FillTiming.NEXT_OPEN
    rebalance_band: float = Field(default=0.02, ge=0, le=1)
    """Skip a trade when ``|target weight - current weight|`` is below this. A target of
    exactly zero (a full exit) is always executed."""
    fractional_shares: bool = False
    commission_bps: float = Field(default=5.0, ge=0, le=500)
    commission_min: float = Field(default=1.0, ge=0)
    """Minimum commission per order, in the account currency."""
    half_spread_bps: float = Field(default=2.0, ge=0, le=500)
    impact_k: float = Field(default=0.0, ge=0, le=10)
    allow_short: bool = False
    borrow_cost_bps_per_year: float = Field(default=50.0, ge=0, le=10_000)
    cash_rate_annual: float = Field(default=0.0, ge=0, le=0.25)
    """Interest earned on positive cash (the risk-free rate). Off by default."""
    gross_cap: float = Field(default=1.0, gt=0, le=1.0)
    """Maximum gross exposure (sum of |weights|). Leverage up to 2.0 arrives with the
    vol-target overlay; until then targets above the cap are scaled down."""

    @classmethod
    def from_costs(cls, costs: CostDefaults, **overrides: object) -> ExecutionConfig:
        base = cls(
            rebalance_band=costs.rebalance_band,
            commission_bps=costs.commission_bps,
            commission_min=costs.commission_min_usd,
            half_spread_bps=costs.half_spread_bps,
            impact_k=costs.impact_k,
            borrow_cost_bps_per_year=costs.borrow_cost_bps_per_year,
        )
        return cls.model_validate({**base.model_dump(), **overrides}) if overrides else base

    @property
    def frictionless(self) -> bool:
        """True when no trading cost applies: such runs are labelled "frictionless"."""
        return (
            self.commission_bps == 0
            and self.commission_min == 0
            and self.half_spread_bps == 0
            and self.impact_k == 0
        )

    # ------------------------------------------------------------------ costs

    def commission_cents(self, notional: float) -> int:
        """``max(min_fee, bps x notional)``: brokers charge a percentage with a floor."""
        if notional <= 0:
            return 0
        return max(to_cents(self.commission_min), to_cents(notional * self.commission_bps / 1e4))

    def slippage_bps(self, sigma_daily: float, participation: float) -> float:
        """``half_spread + impact_k x sigma_daily x sqrt(participation)``, in basis points.

        Buying lifts the offer and selling hits the bid, so each trade loses half
        the spread versus the mid price. Large orders also move the price: the
        square-root impact law says the cost grows with daily volatility and with
        the square root of the share of daily volume traded. When sigma or volume
        is unknown, only the half-spread applies.
        """
        impact = 0.0
        if self.impact_k > 0 and math.isfinite(sigma_daily) and math.isfinite(participation):
            impact = self.impact_k * sigma_daily * math.sqrt(max(participation, 0.0)) * 1e4
        return self.half_spread_bps + impact

    @staticmethod
    def fill_price(reference: float, side: Side, slippage_bps: float) -> float:
        """The reference price moved against us by the slippage."""
        sign = 1.0 if side is Side.BUY else -1.0
        return reference * (1.0 + sign * slippage_bps / 1e4)

    def daily_borrow_rate(self) -> float:
        """Borrow fee per session on the market value of a short position."""
        return self.borrow_cost_bps_per_year / 1e4 / TRADING_DAYS_PER_YEAR

    def daily_cash_rate(self) -> float:
        return self.cash_rate_annual / TRADING_DAYS_PER_YEAR
