"""The desk session, driven by a small engine that keeps its own float cash balance."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

import numpy as np
import polars as pl
import pytest

from _support.panels import synthetic_market
from lookahead.test_truncation import ACTIVE_PARAMS, _desk_like
from shadowdesk.core.dataview import MarketPanel
from shadowdesk.core.execution import ExecutionConfig
from shadowdesk.core.types import FillTiming, Side
from shadowdesk.data.schema import PriceBasis
from shadowdesk.engines.base import EngineRequest, RunResult, RunStoppedError
from shadowdesk.engines.desk import DeskSession, EngineMismatchError
from shadowdesk.engines.reference import ReferenceEngine
from shadowdesk.engines.reference.stepper import PlannedTrade
from shadowdesk.strategies.overlays.stack import StackParams
from shadowdesk.strategies.sdk import get_strategy, parse_params

CASES = ["sma_cross", "zscore_mr", "stack"]


class FloatEngine:
    """Fills at the planned price and never rounds its cash, so it drifts from the books."""

    def __init__(self, request: EngineRequest) -> None:
        self.cfg = request.execution
        self.cash = request.initial_capital_cents / 100
        self.shares: dict[str, float] = {}
        self.desk = DeskSession(request, "float", self)

    def cash_cents(self) -> int:
        return round(self.cash * 100)

    def holdings(self) -> dict[str, float]:
        return {s: q for s, q in self.shares.items() if q}

    def post(self, cents: int) -> None:
        self.cash += cents / 100

    def fill(self, trade: PlannedTrade, i: int) -> None:
        commission = self.cfg.commission_cents(abs(trade.quantity) * trade.fill_price)
        symbol = trade.intent.symbol
        self.shares[symbol] = self.shares.get(symbol, 0.0) + trade.quantity
        self.cash -= trade.quantity * trade.fill_price + commission / 100
        self.desk.filled(
            trade,
            i,
            quantity=trade.quantity,
            price=trade.fill_price,
            commission_cents=commission,
        )

    def session(self, i: int, fill: Callable[[PlannedTrade, int], None] | None = None) -> None:
        fill = fill or self.fill
        for trade in self.desk.open_trades(i):
            fill(trade, i)
        self.post(self.desk.accrue(i))
        for trade in self.desk.close_trades(i):
            fill(trade, i)
        self.post(self.desk.settle(i))

    def run(self) -> RunResult:
        for i in self.desk.sessions:
            self.session(i)
        return self.desk.result()

    def run_until_a_trade(self) -> tuple[int, list[PlannedTrade]]:
        """Settle sessions up to the first one whose open has orders; return that open."""
        for i in self.desk.sessions:
            trades = self.desk.open_trades(i)
            if trades:
                return i, trades
            self.post(self.desk.accrue(i))
            assert self.desk.close_trades(i) == []
            self.post(self.desk.settle(i))
        raise AssertionError("the strategy never traded")


def _market(*, gaps: bool = False) -> MarketPanel:
    bars, actions, days = synthetic_market()
    if gaps:  # two symbols miss a bar now and then
        for symbol, every in (("FAKE00", 37), ("FAKE02", 51)):
            bars[symbol] = (
                bars[symbol].with_row_index("n").filter((pl.col("n") % every) != 5).drop("n")
            )
    return MarketPanel.from_frames(bars, actions, days)


def _request(
    case: str = "sma_cross",
    timing: FillTiming = FillTiming.NEXT_OPEN,
    *,
    panel: MarketPanel | None = None,
    capital_cents: int = 10_000_000,
    start_index: int | None = None,
    **execution: Any,
) -> EngineRequest:
    panel = _market() if panel is None else panel
    if case == "stack":
        strategy, params = _desk_like(), StackParams()
    else:
        strategy = get_strategy(case)
        params = parse_params(strategy, ACTIVE_PARAMS[case])
    if start_index is None:
        start_index = min(strategy.warmup_sessions(params), len(panel) // 4)
    return EngineRequest(
        panel=panel,
        strategy=strategy,
        params=params,
        execution=ExecutionConfig(
            **{"impact_k": 0.3, "allow_short": True, "fill_timing": timing, **execution}
        ),
        price_basis=PriceBasis.ADJUSTED,
        initial_capital_cents=capital_cents,
        start_index=start_index,
    )


def _assert_same_run(mine: RunResult, reference: RunResult) -> None:
    def fills(result: RunResult) -> list[tuple[Any, ...]]:
        return [(f.session, f.symbol, f.side, f.quantity) for f in result.fills]

    def orders(result: RunResult) -> list[tuple[Any, ...]]:
        return [(o.intent.symbol, o.status, o.session, o.note) for o in result.orders]

    assert reference.fills, "a case without fills proves nothing"
    assert fills(mine) == fills(reference)
    assert orders(mine) == orders(reference)
    assert mine.sessions == reference.sessions
    gaps = [
        abs(a.equity_cents - b.equity_cents)
        for a, b in zip(mine.equity, reference.equity, strict=True)
    ]
    assert max(gaps) <= 2
    assert mine.warnings == reference.warnings


@pytest.mark.parametrize("timing", list(FillTiming))
@pytest.mark.parametrize("case", CASES)
def test_an_outside_engine_matches_the_reference(case: str, timing: FillTiming) -> None:
    engine = FloatEngine(_request(case, timing))
    result = engine.run()
    reference = ReferenceEngine().run(_request(case, timing))
    _assert_same_run(result, reference)
    assert result.engine == "float"
    assert result.final_equity_cents == pytest.approx(reference.final_equity_cents, abs=2)
    if case == "zscore_mr":
        assert engine.desk.can_short
        assert any(p.quantity < 0 for p in result.positions)


def test_buys_without_cash_are_listed_between_the_sells_and_the_buys() -> None:
    def request() -> EngineRequest:
        return _request("sma_cross", capital_cents=500_000, rebalance_band=0.2)

    reference = ReferenceEngine().run(request())
    assert any("cash" in o.note for o in reference.orders), "no unfunded buy in this case"
    _assert_same_run(FloatEngine(request()).run(), reference)


def test_the_cash_drift_is_settled_into_the_engine() -> None:
    engine = FloatEngine(_request("zscore_mr"))
    result = engine.run()
    assert engine.desk.settled_cents > 0
    assert engine.cash_cents() == result.equity[-1].cash_cents


@pytest.mark.parametrize("timing", list(FillTiming))
def test_missing_bars_and_a_late_listing_behave_as_in_the_reference(timing: FillTiming) -> None:
    panel = _market(gaps=True)
    late, gappy = panel.symbols.index("FAKE03"), panel.symbols.index("FAKE00")

    def request() -> EngineRequest:
        return _request("sma_cross", timing, panel=panel, start_index=60)

    engine = FloatEngine(request())
    result = engine.run()
    _assert_same_run(result, ReferenceEngine().run(request()))

    listed = int(np.argmax(np.isfinite(panel.raw["close"][:, late])))
    assert listed > engine.desk.sessions.start
    assert np.isnan(engine.desk.open_prices[:listed, late]).all()
    assert np.isnan(engine.desk.close_prices[:listed, late]).all()
    assert not any(
        f.symbol == "FAKE03" and f.session < panel.sessions[listed] for f in result.fills
    )

    missing = np.flatnonzero(np.isnan(panel.raw["close"][:, gappy]))
    assert len(missing) > 0
    for i in missing:
        previous = engine.desk.close_prices[i - 1, gappy]
        assert engine.desk.open_prices[i, gappy] == previous
        assert engine.desk.close_prices[i, gappy] == previous
    skipped_days = {panel.sessions[i] for i in missing}
    assert not any(f.symbol == "FAKE00" and f.session in skipped_days for f in result.fills)


def test_a_fill_of_another_quantity_is_refused() -> None:
    engine = FloatEngine(_request())
    i, trades = engine.run_until_a_trade()
    with pytest.raises(EngineMismatchError, match="planned"):
        engine.desk.filled(
            trades[0],
            i,
            quantity=trades[0].quantity - 1,
            price=trades[0].fill_price,
            commission_cents=100,
        )


def test_a_second_fill_of_one_trade_is_refused() -> None:
    engine = FloatEngine(_request())
    i, trades = engine.run_until_a_trade()
    engine.fill(trades[0], i)
    with pytest.raises(EngineMismatchError, match="unexpected fill"):
        engine.fill(trades[0], i)


def test_a_missing_fill_is_refused() -> None:
    engine = FloatEngine(_request())
    i, trades = engine.run_until_a_trade()
    for trade in trades[1:]:
        engine.fill(trade, i)
    engine.post(engine.desk.accrue(i))
    engine.desk.close_trades(i)
    with pytest.raises(EngineMismatchError, match="did not fill"):
        engine.desk.settle(i)


def _traded_session(engine: FloatEngine) -> int:
    """A session with fills, run up to (not including) its settlement."""
    i, trades = engine.run_until_a_trade()
    for trade in trades:
        engine.fill(trade, i)
    engine.post(engine.desk.accrue(i))
    engine.desk.close_trades(i)
    return i


def test_a_changed_holding_is_refused() -> None:
    engine = FloatEngine(_request())
    i = _traded_session(engine)
    symbol = next(iter(engine.shares))
    engine.shares[symbol] += 1
    with pytest.raises(EngineMismatchError, match="holdings differ"):
        engine.desk.settle(i)


@pytest.mark.parametrize("error", [1.0, -1.0])
def test_a_cash_error_of_one_dollar_is_refused(error: float) -> None:
    engine = FloatEngine(_request())
    i = _traded_session(engine)
    engine.cash += error
    day = engine.desk._stepper.panel.sessions[i]
    with pytest.raises(EngineMismatchError, match=rf"{day}: cash differs by -?\d+ cents"):
        engine.desk.settle(i)


def test_an_engine_that_skips_sessions_has_no_result() -> None:
    engine = FloatEngine(_request())
    engine.session(engine.desk.sessions.start)
    with pytest.raises(EngineMismatchError, match="settled 1 of"):
        engine.desk.result()


def test_cancellation_stops_between_sessions() -> None:
    calls: list[int] = []

    def should_stop() -> bool:
        calls.append(1)
        return len(calls) > 3

    engine = FloatEngine(replace(_request(), should_stop=should_stop))
    with pytest.raises(RunStoppedError):
        engine.run()
    assert len(calls) == 4


def test_progress_ends_at_one() -> None:
    seen: list[tuple[float, str]] = []
    request = replace(_request(), on_progress=lambda share, day: seen.append((share, day)))
    result = FloatEngine(request).run()
    assert seen[-1] == (1.0, str(result.sessions[-1]))
    assert [share for share, _ in seen] == sorted(share for share, _ in seen)


def test_the_side_of_a_fill_follows_its_sign() -> None:
    result = FloatEngine(_request("zscore_mr")).run()
    assert {f.side for f in result.fills} == {Side.BUY, Side.SELL}
    assert all(f.quantity > 0 for f in result.fills)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"price_basis": PriceBasis.RAW_WITH_ACTIONS}, "adjusted prices only"),
        ({"execution": ExecutionConfig(fractional_shares=True)}, "whole shares only"),
    ],
)
def test_settings_the_engines_cannot_express_are_refused(
    change: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        FloatEngine(replace(_request(), **change))
