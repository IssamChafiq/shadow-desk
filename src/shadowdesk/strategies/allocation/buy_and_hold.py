"""Buy and hold: the mandatory benchmark of every run."""

from __future__ import annotations

from typing import ClassVar

from pydantic import BaseModel, ConfigDict

from shadowdesk.core.dataview import DataView
from shadowdesk.core.types import TargetPortfolio
from shadowdesk.strategies.sdk import (
    Reference,
    StrategyMeta,
    StrategyState,
    register_strategy,
)

RATIONALE = """\
Buy and hold invests the capital once, in equal parts across the symbols that
have prices on the first day, and then never trades again. Positions drift with
the market: winners grow into larger weights and losers shrink. Dividends are
reinvested implicitly on the adjusted basis, or accumulate as cash on the raw
basis.

It is the yardstick for everything else. Before costs, the average actively
managed dollar must earn the market return, because together all investors are
the market; after costs it must earn less. Sharpe called this the arithmetic of
active management. A strategy that trades is therefore only interesting if it
beats this passive alternative after fees, slippage and taxes, or if it delivers
similar returns with clearly smaller drawdowns.

Running the same benchmark through the same engine, costs and price basis
removes excuses: any difference comes from the decisions, not from the
accounting. Symbols without data on the first decision are never bought, which
keeps the benchmark free of look-ahead. Shadow Desk runs it beside every
backtest, on SPY by default.
"""


class BuyAndHoldParams(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


@register_strategy
class BuyAndHold:
    meta: ClassVar[StrategyMeta] = StrategyMeta(
        id="buy_and_hold",
        name="Buy and Hold",
        family="allocation",
        summary="Invest equally across the symbols with data at the start, then never trade.",
        rationale_md=RATIONALE,
        references=[
            Reference(
                authors="Sharpe, W. F.",
                year=1991,
                title="The Arithmetic of Active Management",
            ),
        ],
        data_requirements=["daily_ohlcv"],
        default_universe="core_etf_us",
        rules_md=(
            "At the first decision, invest equally in every symbol that has a price that "
            "day. Never trade again. Symbols without a price on that day are never bought."
        ),
        failure_modes=[
            "Takes the full drawdown of every bear market.",
            "Positions drift: winners grow into concentrated weights.",
        ],
    )
    Params: ClassVar[type[BaseModel]] = BuyAndHoldParams

    def warmup_sessions(self, params: BaseModel) -> int:
        return 0

    def init_state(self, params: BaseModel) -> StrategyState:
        return StrategyState({"invested_on": None})

    def on_session_close(
        self, view: DataView, state: StrategyState, params: BaseModel
    ) -> TargetPortfolio:
        if state.values["invested_on"] is not None:
            return TargetPortfolio.keep(view.as_of)
        available = [s for s in view.symbols if view.has_bar(s)]
        if not available:
            return TargetPortfolio.keep(
                view.as_of, reasons={s: "no price yet: waiting to invest" for s in view.symbols}
            )
        state.values["invested_on"] = view.as_of
        weight = 1.0 / len(available)
        skipped = sorted(set(view.symbols) - set(available))
        reasons = {
            s: f"buy and hold: {weight:.1%} at inception (1 of {len(available)})" for s in available
        }
        reasons |= {s: "no price at inception: never bought" for s in skipped}
        return TargetPortfolio(
            as_of=view.as_of,
            weights={s: weight for s in available},
            reasons=reasons,
            diagnostics={s: {"close": view.latest(s)} for s in available},
        )
