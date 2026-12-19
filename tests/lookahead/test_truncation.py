"""Truncation invariance: the single most important test in the project.

For every registered strategy, cutting the data after session ``t`` must not
change any decision made at or before ``t``. Decisions are compared on both
price bases. On ``raw_with_actions`` the whole book is compared too: fills,
equity, positions and every ledger entry up to ``t``. On ``adjusted`` the engine
fills at prices back-adjusted to the run's end, so share counts legitimately
depend on later dividends; only the decisions are compared there.
"""

from __future__ import annotations

import datetime as dt
from typing import Any, ClassVar

import numpy as np
import pytest
from pydantic import BaseModel

from _support.panels import synthetic_market, truncate
from _support.strategies import SCRIPTED_META, no_params
from shadowdesk.core.dataview import DataView, LookAheadError, MarketPanel
from shadowdesk.core.execution import ExecutionConfig
from shadowdesk.core.types import TargetPortfolio
from shadowdesk.data.schema import PriceBasis
from shadowdesk.engines.base import EngineRequest, RunResult
from shadowdesk.engines.reference import ReferenceEngine
from shadowdesk.strategies import indicators
from shadowdesk.strategies.sdk import (
    Strategy,
    StrategyMeta,
    StrategyState,
    get_strategy,
    list_strategies,
    parse_params,
)

#: Parameters that make each strategy trade often inside three synthetic years.
ACTIVE_PARAMS: dict[str, dict[str, Any]] = {"sma_cross": {"fast": 10, "slow": 40}}
CUTS = (0.35, 0.55, 0.8)


def _run(
    panel: MarketPanel, strategy: Strategy, params: BaseModel, basis: PriceBasis, start: int
) -> RunResult:
    return ReferenceEngine().run(
        EngineRequest(
            panel=panel,
            strategy=strategy,
            params=params,
            execution=ExecutionConfig(impact_k=0.3),  # exercise the causal sigma/ADV path
            price_basis=basis,
            initial_capital_cents=10_000_000,
            start_index=start,
        )
    )


def _decisions(result: RunResult, last: dt.date) -> list[tuple[object, ...]]:
    return [
        (t.as_of, t.symbol, t.weight, t.reason, tuple(sorted(t.diagnostics.items())))
        for t in result.targets
        if t.as_of <= last
    ]


def _book(result: RunResult, last: dt.date) -> dict[str, list[object]]:
    return {
        "intents": [o.intent for o in result.orders if o.intent.decided_on <= last],
        "fills": [f for f in result.fills if f.session <= last],
        "equity": [p for p in result.equity if p.session <= last],
        "positions": [p for p in result.positions if p.session <= last],
        "actions": [a for a in result.actions if a.session <= last],
        "ledger": [
            (e.session, e.memo, e.postings) for e in result.ledger.entries if e.session <= last
        ],
    }


def assert_truncation_invariant(
    make: type[Strategy] | Any, params: BaseModel, basis: PriceBasis
) -> int:
    bars, actions, days = synthetic_market()
    full_panel = MarketPanel.from_frames(bars, actions, days)
    strategy = make()
    start = min(strategy.warmup_sessions(params), len(days) // 4)
    full = _run(full_panel, strategy, params, basis, start)
    compared = 0
    for fraction in CUTS:
        cut = int(len(days) * fraction)
        last = days[cut]
        tb, ta = truncate(bars, actions, last)
        panel = MarketPanel.from_frames(tb, ta, days[: cut + 1])
        part = _run(panel, make(), params, basis, start)
        decisions = _decisions(full, last)
        assert decisions == _decisions(part, last), f"decisions changed when cutting at {last}"
        compared += len(decisions)
        if basis is PriceBasis.RAW_WITH_ACTIONS:
            full_book, part_book = _book(full, last), _book(part, last)
            for name in full_book:
                assert full_book[name] == part_book[name], f"{name} changed when cutting at {last}"
    return compared


@pytest.mark.parametrize("basis", list(PriceBasis))
@pytest.mark.parametrize("meta", list_strategies(), ids=lambda m: m.id)
def test_every_registered_strategy_is_truncation_invariant(
    meta: StrategyMeta, basis: PriceBasis
) -> None:
    for raw_params in ({}, ACTIVE_PARAMS.get(meta.id, {})):
        strategy = get_strategy(meta.id)
        params = parse_params(strategy, raw_params)
        compared = assert_truncation_invariant(lambda: get_strategy(meta.id), params, basis)
        assert compared > 0, "nothing was compared"


def test_active_sma_cross_actually_trades_on_the_fixture() -> None:
    bars, actions, days = synthetic_market()
    strategy = get_strategy("sma_cross")
    params = parse_params(strategy, ACTIVE_PARAMS["sma_cross"])
    result = _run(
        MarketPanel.from_frames(bars, actions, days), strategy, params, PriceBasis.ADJUSTED, 40
    )
    assert len(result.fills) > 20 and {a.kind for a in result.actions} == set()
    holder = get_strategy("buy_and_hold")
    raw = _run(
        MarketPanel.from_frames(bars, actions, days),
        holder,
        parse_params(holder, {}),
        PriceBasis.RAW_WITH_ACTIONS,
        0,
    )
    assert {a.kind for a in raw.actions} == {"dividend", "split"}
    assert any("cash in lieu" in a.detail for a in raw.actions)  # the 1-for-4 reverse split


class _Peeking:
    """A cheating strategy: it reads tomorrow's close through the panel internals."""

    meta: ClassVar[StrategyMeta] = SCRIPTED_META
    Params: ClassVar[type[BaseModel]] = type(no_params())

    def warmup_sessions(self, params: BaseModel) -> int:
        return 0

    def init_state(self, params: BaseModel) -> StrategyState:
        return StrategyState()

    def on_session_close(
        self, view: DataView, state: StrategyState, params: BaseModel
    ) -> TargetPortfolio:
        panel = view._panel
        i = panel.session_index(view.as_of)
        nxt = panel.raw["close"][min(i + 1, len(panel) - 1), 0]
        up = bool(np.isfinite(nxt) and nxt > panel.raw["close"][i, 0])
        symbol = panel.symbols[0]
        return TargetPortfolio(view.as_of, {symbol: 1.0 if up else 0.0}, {symbol: "peek"})


def test_the_harness_catches_a_strategy_that_peeks() -> None:
    with pytest.raises(AssertionError, match="decisions changed"):
        assert_truncation_invariant(_Peeking, no_params(), PriceBasis.RAW_WITH_ACTIONS)


def test_reading_tomorrow_through_the_view_raises() -> None:
    bars, actions, days = synthetic_market()
    view = MarketPanel.from_frames(bars, actions, days).view(10)
    with pytest.raises(LookAheadError):
        view.at("FAKE00", days[11])


@pytest.mark.parametrize(
    "indicator",
    [
        lambda x: indicators.sma(x, 5),
        lambda x: indicators.ema(x, 5),
        lambda x: indicators.rolling_std(x, 5),
        indicators.simple_returns,
    ],
    ids=["sma", "ema", "rolling_std", "simple_returns"],
)
def test_indicators_are_causal(indicator: Any) -> None:
    rng = np.random.default_rng(3)
    x = 100 + np.cumsum(rng.normal(0, 1, 120))
    x[40:43] = np.nan
    full = indicator(x)
    for t in range(len(x)):
        np.testing.assert_array_equal(indicator(x[: t + 1])[t], full[t])
