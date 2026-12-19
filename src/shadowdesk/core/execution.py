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

    fill_timing: FillTiming = Field(
        default=FillTiming.NEXT_OPEN,
        title="Fill timing",
        description="next_open: decide at the close, fill at the next open (honest). "
        "same_close: fill at the decision close (optimistic).",
    )
    rebalance_band: float = Field(
        default=0.02,
        ge=0,
        le=1,
        title="Rebalance band",
        description="Skip trades smaller than this weight change (0.02 = 2 % of equity).",
    )
    """Skip a trade when ``|target weight - current weight|`` is below this. A target of
    exactly zero (a full exit) is always executed."""
    fractional_shares: bool = Field(
        default=False,
        title="Fractional shares",
        description="Allow buying fractions of a share.",
    )
    commission_bps: float = Field(
        default=5.0,
        ge=0,
        le=500,
        title="Commission (bps)",
        description="Commission as basis points of the traded value (5 = 0.05 %).",
    )
    commission_min: float = Field(
        default=1.0,
        ge=0,
        title="Minimum commission",
        description="Floor per order, in the account currency.",
    )
    """Minimum commission per order, in the account currency."""
    half_spread_bps: float = Field(
        default=2.0,
        ge=0,
        le=500,
        title="Half spread (bps)",
        description="Paid on every trade: buys lift the offer, sells hit the bid.",
    )
    impact_k: float = Field(
        default=0.0,
        ge=0,
        le=10,
        title="Market impact k",
        description="Extra slippage of k x daily volatility x sqrt(participation).",
    )
    allow_short: bool = Field(
        default=False,
        title="Allow shorting",
        description="Let negative target weights open short positions.",
    )
    borrow_cost_bps_per_year: float = Field(
        default=50.0,
        ge=0,
        le=10_000,
        title="Borrow cost (bps per year)",
        description="Yearly fee on the value of short positions.",
    )
    cash_rate_annual: float = Field(
        default=0.0,
        ge=0,
        le=0.25,
        title="Cash rate (annual)",
        description="Interest on positive cash, also the Sharpe risk-free rate (0.04 = 4 %).",
    )
    """Interest earned on positive cash (the risk-free rate). Off by default."""
    gross_cap: float = Field(
        default=1.0,
        gt=0,
        le=2.0,
        title="Gross exposure cap",
        description="Maximum sum of |weights|; larger targets are scaled down. Above 1 "
        "(leverage, up to 2) only with a vol_target overlay.",
    )
    """Maximum gross exposure (sum of |weights|). Above 1.0 the account borrows cash on
    margin (up to 2.0, only when a vol-target overlay asks for it)."""
    margin_spread_bps_per_year: float = Field(
        default=100.0,
        ge=0,
        le=2_000,
        title="Margin spread (bps per year)",
        description="Borrowed cash pays the cash rate plus this spread (100 = 1 %).",
    )
    """Leverage is not free: negative cash is a loan from the broker. It is charged
    ``cash_rate_annual`` plus this spread, accrued daily."""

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

    def daily_margin_rate(self) -> float:
        """Interest per session on borrowed cash: the cash rate plus the margin spread."""
        return (
            self.cash_rate_annual + self.margin_spread_bps_per_year / 1e4
        ) / TRADING_DAYS_PER_YEAR

    def buying_power_cents(self, cash_cents: int, equity_cents: int) -> int:
        """Cash available for buys: the cash, plus a margin loan when the cap exceeds 1.

        With a gross cap of 1.5 the account may borrow up to half its equity, so its
        long positions can reach 150 % of equity. With a cap of 1 or less nothing is
        borrowed and buys are limited to the cash.
        """
        loan = max(0.0, self.gross_cap - 1.0) * max(equity_cents, 0)
        return cash_cents + int(loan)
