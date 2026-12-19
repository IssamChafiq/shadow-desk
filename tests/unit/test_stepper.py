"""The stepper must reproduce a full backtest exactly, whatever the interruptions.

Parity: for every registered strategy and overlay, on a market with dividends, a
split and a reverse split, run the whole window once, then run it again one session
at a time with a fresh stepper and a JSON round trip of the snapshot after every
close. Equity, fills, orders, targets, positions, actions, warnings and every ledger
entry (ids included) must be identical.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from _support.panels import synthetic_market, truncate
from lookahead.test_truncation import (
    ACTIVE_PARAMS,
    OVERLAY_CASES,
    _desk_like,
    _overlay,
    _sleeve,
    _stack,
)
from shadowdesk.core.dataview import MarketPanel
from shadowdesk.core.execution import ExecutionConfig
from shadowdesk.core.ledger import Ledger
from shadowdesk.core.portfolio import Portfolio, PortfolioState, Position
from shadowdesk.core.types import FillTiming, TargetPortfolio
from shadowdesk.data.schema import PriceBasis
from shadowdesk.engines.base import EngineRequest, RunResult
from shadowdesk.engines.reference import ReferenceEngine
from shadowdesk.engines.reference.engine import _Warnings
from shadowdesk.engines.reference.stepper import EngineState, Stepper, StepRecord
from shadowdesk.strategies.overlays.stack import StackParams
from shadowdesk.strategies.sdk import Strategy, StrategyState, get_strategy, parse_params

CAPITAL = 10_000_000


def _request(
    panel: MarketPanel,
    strategy: Strategy,
    params: BaseModel,
    basis: PriceBasis,
    *,
    timing: FillTiming = FillTiming.NEXT_OPEN,
    end_index: int | None = None,
) -> EngineRequest:
    return EngineRequest(
        panel=panel,
        strategy=strategy,
        params=params,
        execution=ExecutionConfig(impact_k=0.3, allow_short=True, fill_timing=timing),
        price_basis=basis,
        initial_capital_cents=CAPITAL,
        start_index=min(strategy.warmup_sessions(params), len(panel) // 4),
        end_index=end_index,
    )


def _stepped(request: EngineRequest) -> tuple[EngineState, list[StepRecord]]:
    """Run the window one session at a time, as a paper account would."""
    first = Stepper(request).initial_state()
    state, records = first.state, [first.record]
    end = len(request.panel) - 1 if request.end_index is None else request.end_index
    for i in range(request.start_index, end + 1):
        out = Stepper(request).step(state, i)
        state = EngineState.model_validate_json(out.state.model_dump_json())
        assert state == out.state
        records.append(out.record)
    return state, records


def _assert_parity(full: RunResult, state: EngineState, records: list[StepRecord]) -> None:
    def cat(name: str) -> list[Any]:
        return [x for r in records for x in getattr(r, name)]

    assert [r.equity for r in records[1:]] == full.equity
    assert cat("fills") == full.fills
    # an order intent may hold NaN (no price to estimate with), which never equals itself
    assert [repr(o) for o in cat("orders")] == [repr(o) for o in full.orders[: len(cat("orders"))]]
    assert [repr(t) for t in cat("targets")] == [repr(t) for t in full.targets]
    assert cat("positions") == full.positions
    assert cat("actions") == full.actions
    assert [r.stack for r in records if r.stack is not None] == full.stack
    warnings = _Warnings()
    for message, day in cat("warnings"):
        warnings.add(message, day)
    assert warnings.render() == full.warnings
    stepped_entries = [(e.entry_id, e.session, e.memo, e.postings) for e in cat("ledger_entries")]
    full_entries = [(e.entry_id, e.session, e.memo, e.postings) for e in full.ledger]
    assert stepped_entries == full_entries
    assert state.ledger_balances == full.ledger.balances()
    assert state.journal_entries == len(full.ledger)
    assert state.cash_cents == full.equity[-1].cash_cents
    # what is still queued at the end is what the full run lists as pending
    pending = [o for o in full.orders if o.status == "pending"]
    assert [repr(p.intent()) for p in state.pending] == [repr(o.intent) for o in pending]


def _check(
    make: Any, params: BaseModel, basis: PriceBasis, timing: FillTiming = FillTiming.NEXT_OPEN
) -> int:
    bars, actions, days = synthetic_market()
    panel = MarketPanel.from_frames(bars, actions, days)
    request = _request(panel, make(), params, basis, timing=timing)
    full = ReferenceEngine().run(request)
    state, records = _stepped(request)
    _assert_parity(full, state, records)
    return len(full.fills)


@pytest.mark.parametrize("strategy_id", sorted(ACTIVE_PARAMS))
def test_stepping_every_strategy_equals_the_full_run(strategy_id: str) -> None:
    strategy = get_strategy(strategy_id)
    params = parse_params(strategy, ACTIVE_PARAMS[strategy_id])
    assert _check(lambda: get_strategy(strategy_id), params, PriceBasis.RAW_WITH_ACTIONS) >= 5


def test_stepping_buy_and_hold_equals_the_full_run() -> None:
    strategy = get_strategy("buy_and_hold")
    params = parse_params(strategy, {})
    assert _check(lambda: get_strategy("buy_and_hold"), params, PriceBasis.RAW_WITH_ACTIONS) >= 1


@pytest.mark.parametrize("overlay_id", sorted(OVERLAY_CASES))
def test_stepping_every_overlay_equals_the_full_run(overlay_id: str) -> None:
    strategy_id, params = OVERLAY_CASES[overlay_id]
    fills = _check(
        lambda: _stack([_sleeve(strategy_id)], [_overlay(overlay_id, params)]),
        StackParams(),
        PriceBasis.RAW_WITH_ACTIONS,
    )
    assert fills > 0


def test_stepping_the_desk_stack_equals_the_full_run() -> None:
    assert _check(_desk_like, StackParams(), PriceBasis.RAW_WITH_ACTIONS) >= 20


@pytest.mark.parametrize("timing", list(FillTiming))
def test_stepping_on_both_fill_timings_and_the_adjusted_basis(timing: FillTiming) -> None:
    strategy = get_strategy("sma_cross")
    params = parse_params(strategy, ACTIVE_PARAMS["sma_cross"])
    for basis in PriceBasis:
        assert _check(lambda: get_strategy("sma_cross"), params, basis, timing) >= 5


def test_a_raw_step_reads_nothing_after_its_session() -> None:
    """Resume from the full run's snapshot on a panel cut at the session: same result."""
    bars, actions, days = synthetic_market()
    panel = MarketPanel.from_frames(bars, actions, days)
    strategy = get_strategy("ts_momentum")
    params = parse_params(strategy, ACTIVE_PARAMS["ts_momentum"])
    request = _request(panel, strategy, params, PriceBasis.RAW_WITH_ACTIONS)
    state = Stepper(request).initial_state().state
    cuts = {len(days) // 3, len(days) // 2, 3 * len(days) // 4}
    for i in range(request.start_index, len(days)):
        if i - 1 in cuts:
            tb, ta = truncate(bars, actions, days[i])
            cut = MarketPanel.from_frames(tb, ta, days[: i + 1])
            cut_request = _request(cut, get_strategy("ts_momentum"), params, request.price_basis)
            assert (
                Stepper(cut_request).step(state, i).state == Stepper(request).step(state, i).state
            )
        state = Stepper(request).step(state, i).state


def test_the_snapshot_is_plain_json_and_stepping_must_be_consecutive() -> None:
    bars, actions, days = synthetic_market()
    panel = MarketPanel.from_frames(bars, actions, days)
    strategy = get_strategy("sma_cross")
    params = parse_params(strategy, ACTIVE_PARAMS["sma_cross"])
    request = _request(panel, strategy, params, PriceBasis.RAW_WITH_ACTIONS)
    stepper = Stepper(request)
    state = stepper.initial_state().state
    assert state.session is None and state.session_index == request.start_index - 1
    with pytest.raises(ValueError, match="does not follow"):
        stepper.step(state, request.start_index + 1)
    after = Stepper(request).step(state, request.start_index).state
    assert after.session == days[request.start_index]
    with pytest.raises(ValueError, match="does not follow"):
        Stepper(request).step(after, request.start_index)


def test_engine_state_rejects_values_that_are_not_json_safe() -> None:
    state = (
        Stepper(
            _request(
                MarketPanel.from_frames(*synthetic_market()[:2], synthetic_market()[2]),
                get_strategy("sma_cross"),
                parse_params(get_strategy("sma_cross"), {}),
                PriceBasis.RAW_WITH_ACTIONS,
            )
        )
        .initial_state()
        .state
    )
    with pytest.raises(ValidationError, match="JSON-safe"):
        EngineState(**{**state.model_dump(), "strategy_state": {"x": {1, 2}}})
    with pytest.raises(ValidationError, match="JSON-safe"):
        EngineState(**{**state.model_dump(), "strategy_state": {"x": float("nan")}})


def test_strategy_state_round_trips_every_allowed_type() -> None:
    from shadowdesk.strategies.mean_reversion._slots import Entry
    from shadowdesk.strategies.overlays.stops import _Entry

    day = dt.date(2020, 3, 2)
    inner = StrategyState({"n": 1, "month": (2020, 3)})
    target = TargetPortfolio(day, {"A": 0.5}, {"A": "why"}, {"A": {"z": 1.5}}, True, {"gross": 0.5})
    state = StrategyState(
        {
            "tuple": (1, (2, 3)),
            "date": day,
            "nan": float("nan"),
            "inf": float("-inf"),
            "none": None,
            "entries": {"A": Entry(1, day, 10.5), "B": _Entry(-1, day, 3.0, 2, "atr")},
            "last": {"s": target, "k": TargetPortfolio.keep(day)},
            "nested": {"a": inner},
            "list": [1.5, "x", True],
        }
    )
    back = StrategyState.from_json(state.to_json())
    assert repr(back) == repr(state)
    assert back.values["last"]["s"] == target
    with pytest.raises(TypeError, match="not allowed"):
        StrategyState({"x": {1, 2}}).to_json()
    with pytest.raises(TypeError, match="plain strings"):
        StrategyState({"x": {"$date": 1}}).to_json()


def test_ledger_and_portfolio_resume_from_their_state() -> None:
    day = dt.date(2020, 1, 2)
    ledger = Ledger()
    portfolio = Portfolio(1_000_000, day, ledger)
    portfolio.trade(day, "FAKEA", 10, 50.0, 50.1, 100, "buy")
    portfolio.mark_to_market(day, {"FAKEA": 51.0})
    resumed_ledger = Ledger.from_balances(
        ledger.balances(), **{k: v for k, v in _totals(ledger).items()}, entry_count=len(ledger)
    )
    resumed = Portfolio.from_state(portfolio.to_state(), resumed_ledger)
    assert resumed.reconcile(resumed.values({"FAKEA": 51.0})) == portfolio.equity({"FAKEA": 51.0})
    entry = resumed.ledger.post(day, "next", [("cash", 5), ("capital", -5)])
    assert entry.entry_id == len(ledger) + 1
    assert resumed_ledger.to_state().entry_count == len(ledger) + 1
    state = portfolio.to_state()
    assert state == PortfolioState(
        portfolio.cash, {"FAKEA": Position(10.0, state.positions["FAKEA"].cost)}
    )
    state.positions["FAKEA"].quantity = 99  # a copy: the portfolio is untouched
    assert portfolio.quantity("FAKEA") == 10


def _totals(ledger: Ledger) -> dict[str, int]:
    debits, credits = ledger.journal_totals()
    return {"debits": debits, "credits": credits}
