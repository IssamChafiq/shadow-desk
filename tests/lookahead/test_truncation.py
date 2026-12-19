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
    required_symbols,
    setup_problem,
)

#: Parameters that make each strategy trade often inside three synthetic years.
ACTIVE_PARAMS: dict[str, dict[str, Any]] = {
    "sma_cross": {"fast": 10, "slow": 40},
    "ts_momentum": {"lookback": 60, "vol_window": 20, "long_short": True},
    "xs_momentum": {"lookback": 60, "skip": 5, "top_fraction": 0.5},
    "dual_momentum": {
        "us_equity": "FAKE00",
        "intl_equity": "FAKE01",
        "tbills": "FAKE02",
        "bonds": "FAKE03",
        "lookback": 40,
    },
    "risk_parity": {"vol_window": 20},
    "zscore_mr": {"window": 10, "entry_z": 1.5, "atr_window": 5, "short": True},
    "rsi2_mr": {"trend_window": 50, "entry_below": 20},
    "bollinger_mr": {"window": 10, "k": 1.5, "adx_max": 30, "max_holding": 8},
    "pairs_coint": {
        "pairs": [["FAKE00", "FAKE01"], ["FAKE01", "FAKE02"]],
        "formation": 60,
        "pvalue_max": 0.5,
        "break_pvalue": 0.9,
        "half_life_min": 1,
        "entry_z": 1.5,
    },
}
CUTS = (0.35, 0.55, 0.8)


def _run(
    panel: MarketPanel, strategy: Strategy, params: BaseModel, basis: PriceBasis, start: int
) -> RunResult:
    return ReferenceEngine().run(
        EngineRequest(
            panel=panel,
            strategy=strategy,
            params=params,
            # impact exercises the causal sigma/ADV path; shorts let long-short books trade
            execution=ExecutionConfig(impact_k=0.3, allow_short=True),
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
        # Canonical order: a run lists orders as they execute (sells first, next session),
        # but intents decided on the cut day are never executed in the truncated run.
        "intents": sorted(
            (o.intent for o in result.orders if o.intent.decided_on <= last),
            key=lambda x: (x.decided_on, x.symbol),
        ),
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
        trace = [p for p in full.stack if p.session <= last]
        assert trace == [p for p in part.stack if p.session <= last], f"stack trace at {last}"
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
    fixture_symbols = set(synthetic_market()[0])
    for raw_params in ({}, ACTIVE_PARAMS.get(meta.id, {})):
        strategy = get_strategy(meta.id)
        params = parse_params(strategy, raw_params)
        if setup_problem(strategy, params) or not (
            set(required_symbols(strategy, params)) <= fixture_symbols
        ):
            continue  # default roles name real symbols; the active params map them to FAKE*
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
        lambda x: indicators.wilder(x, 5),
        lambda x: indicators.rsi(x, 3),
        lambda x: indicators.atr(x + 1, x - 1, x, 5),
        lambda x: indicators.adx(x + 1, x - 1, x, 5),
        lambda x: indicators.zscore(x, 5),
        lambda x: indicators.bollinger(x, 5)[2],
        lambda x: indicators.keltner(x + 1, x - 1, x, 5, 2.0, 4)[1],
        lambda x: indicators.ewma_vol(np.diff(x, prepend=np.nan), 0.9, 5),
        lambda x: indicators.kalman_hedge(x, np.sqrt(np.abs(x)) * 7).beta,
    ],
    ids=[
        "sma",
        "ema",
        "rolling_std",
        "simple_returns",
        "wilder",
        "rsi",
        "atr",
        "adx",
        "zscore",
        "bollinger",
        "keltner",
        "ewma_vol",
        "kalman",
    ],
)
def test_indicators_are_causal(indicator: Any) -> None:
    rng = np.random.default_rng(3)
    x = 100 + np.cumsum(rng.normal(0, 1, 120))
    x[40:43] = np.nan
    full = indicator(x)
    for t in range(len(x)):
        np.testing.assert_array_equal(indicator(x[: t + 1])[t], full[t])


@pytest.mark.parametrize("strategy_id", sorted(ACTIVE_PARAMS))
def test_active_params_trade_on_the_fixture(strategy_id: str) -> None:
    """The invariance check is only meaningful if the strategy actually trades."""
    bars, actions, days = synthetic_market()
    strategy = get_strategy(strategy_id)
    params = parse_params(strategy, ACTIVE_PARAMS[strategy_id])
    result = _run(
        MarketPanel.from_frames(bars, actions, days),
        strategy,
        params,
        PriceBasis.ADJUSTED,
        min(strategy.warmup_sessions(params), len(days) // 4),
    )
    assert len(result.fills) >= 5, f"{strategy_id} made {len(result.fills)} fills"


# ------------------------------------------------------------------ overlays and stacks

FAKES = ("FAKE00", "FAKE01", "FAKE02", "FAKE03")
#: One sleeve per overlay, chosen so the overlay has something to act on.
OVERLAY_CASES: dict[str, tuple[str, dict[str, Any]]] = {
    "regime_gate": ("ts_momentum", {"adx_window": 5, "trend_above": 20, "range_below": 15}),
    "stops": ("ts_momentum", {"atr_window": 5, "atr_mult": 1.5, "max_holding": 30}),
    "ensemble": ("xs_momentum", {"method": "agreement"}),
    "vol_target": ("risk_parity", {"target_vol": 0.15, "vol_lookback": 40}),
    "position_caps": ("risk_parity", {"max_weight": 0.2}),
    "drawdown_brake": ("ts_momentum", {"threshold": 0.03, "recover_below": 0.01}),
}


def _sleeve(strategy_id: str, symbols: tuple[str, ...] = FAKES, label: str | None = None) -> Any:
    from shadowdesk.strategies.overlays.sdk import SleeveInfo
    from shadowdesk.strategies.overlays.stack import SleeveSetup

    strategy = get_strategy(strategy_id)
    info = SleeveInfo(label or strategy_id, strategy_id, strategy.meta.family)
    return SleeveSetup(info, strategy, parse_params(strategy, ACTIVE_PARAMS[strategy_id]), symbols)


def _overlay(overlay_id: str, params: dict[str, Any]) -> Any:
    from shadowdesk.strategies.overlays.sdk import get_overlay, parse_overlay_params
    from shadowdesk.strategies.overlays.stack import OverlaySetup

    overlay = get_overlay(overlay_id)
    return OverlaySetup(overlay, parse_overlay_params(overlay, params))


def _stack(sleeves: list[Any], overlays: list[Any]) -> Any:
    from shadowdesk.strategies.overlays.stack import StackedStrategy

    return StackedStrategy(sleeves, overlays)


@pytest.mark.parametrize("basis", list(PriceBasis))
@pytest.mark.parametrize("overlay_id", sorted(OVERLAY_CASES))
def test_every_overlay_is_truncation_invariant(overlay_id: str, basis: PriceBasis) -> None:
    from shadowdesk.strategies.overlays.sdk import list_overlays
    from shadowdesk.strategies.overlays.stack import StackParams

    assert {m.id for m in list_overlays()} == set(OVERLAY_CASES)
    strategy_id, params = OVERLAY_CASES[overlay_id]
    compared = assert_truncation_invariant(
        lambda: _stack([_sleeve(strategy_id)], [_overlay(overlay_id, params)]),
        StackParams(),
        basis,
    )
    assert compared > 0


def _desk_like() -> Any:
    """A Desk-Stack-shaped composite on the synthetic panel, with every overlay."""
    return _stack(
        [
            _sleeve("ts_momentum", ("FAKE00", "FAKE01", "FAKE02")),
            _sleeve("xs_momentum"),
            _sleeve("rsi2_mr", ("FAKE01", "FAKE02", "FAKE03")),
            _sleeve("zscore_mr"),
        ],
        [
            _overlay("regime_gate", {"adx_window": 5, "trend_above": 20, "range_below": 15}),
            _overlay("stops", {"atr_window": 5}),
            _overlay("ensemble", {"vol_lookback": 40}),
            _overlay("drawdown_brake", {"threshold": 0.05, "recover_below": 0.02}),
            _overlay(
                "vol_target",
                {"target_vol": 0.15, "estimator": "garch", "garch_min_obs": 252},
            ),
            _overlay("position_caps", {"max_weight": 0.3}),
        ],
    )


@pytest.mark.parametrize("basis", list(PriceBasis))
def test_a_desk_stack_composite_is_truncation_invariant(basis: PriceBasis) -> None:
    from shadowdesk.strategies.overlays.stack import StackParams

    assert assert_truncation_invariant(_desk_like, StackParams(), basis) > 0


def test_the_desk_like_composite_trades_and_traces() -> None:
    from shadowdesk.strategies.overlays.stack import StackParams

    bars, actions, days = synthetic_market()
    stack = _desk_like()
    result = _run(
        MarketPanel.from_frames(bars, actions, days),
        stack,
        StackParams(),
        PriceBasis.ADJUSTED,
        min(stack.warmup_sessions(StackParams()), len(days) // 4),
    )
    assert len(result.fills) >= 20
    keys = {k for p in result.stack for k in p.values}
    assert {"stack.gross", "vol_target.scale", "ensemble.xs_momentum.scalar"} <= keys
    assert any("[rsi2_mr" in t.reason for t in result.targets)
