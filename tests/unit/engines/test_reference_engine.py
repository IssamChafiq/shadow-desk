"""The reference engine against hand-computed results ("matches to the cent").

The raw toy is the worked example of docs/EXECUTION.md: 10,000 of capital,
buy 100 % of FAKEA after the first close, a 0.50 dividend, a 2-for-1 split, exit
after the fifth close. Default costs: 5 bps commission (minimum 1.00), 2 bps
half-spread, fills at the next open.
"""

from __future__ import annotations

import datetime as dt

import pytest

from _support.panels import TOY_DAYS, bars_frame, toy_panel
from _support.strategies import ScriptedStrategy, no_params
from shadowdesk.core.dataview import MarketPanel
from shadowdesk.core.execution import ExecutionConfig
from shadowdesk.core.ledger import (
    BORROW_COST,
    CAPITAL,
    CASH,
    DIVIDENDS,
    FEES,
    MARGIN_INTEREST,
    POSITIONS_MTM,
    REALIZED_PNL,
    SLIPPAGE,
    UNREALIZED_PNL,
    position_account,
)
from shadowdesk.core.types import FillTiming, Side
from shadowdesk.data.schema import PriceBasis
from shadowdesk.engines.base import EngineRequest, RunResult, RunStoppedError
from shadowdesk.engines.reference import ReferenceEngine

D1, D2, D3, D4, D5, D6 = TOY_DAYS
ENTER_AND_EXIT = {D1: {"FAKEA": 1.0}, D5: {}}


def run(
    panel: MarketPanel,
    schedule: dict[dt.date, dict[str, float]],
    *,
    basis: PriceBasis = PriceBasis.RAW_WITH_ACTIONS,
    capital_cents: int = 1_000_000,
    **execution: object,
) -> RunResult:
    return ReferenceEngine().run(
        EngineRequest(
            panel=panel,
            strategy=ScriptedStrategy(schedule),
            params=no_params(),
            execution=ExecutionConfig.model_validate(execution),
            price_basis=basis,
            initial_capital_cents=capital_cents,
        )
    )


def equity(result: RunResult) -> list[int]:
    return [p.equity_cents for p in result.equity]


def test_raw_toy_matches_the_hand_computation_to_the_cent() -> None:
    result = run(toy_panel(), ENTER_AND_EXIT)

    buy, sell = result.fills
    # D2 open 101.00, +2 bps -> 101.0202; floor(10000 / 101.0202) = 98 shares.
    assert (buy.session, buy.side, buy.quantity) == (D2, Side.BUY, 98)
    assert buy.fill_price == pytest.approx(101.0202)
    assert (buy.slippage_cost, buy.commission) == (1.98, 4.95)  # 9899.98 - 9898.00; 5 bps
    # D6 open 54.00, -2 bps -> 53.9892 on the 196 post-split shares.
    assert (sell.session, sell.side, sell.quantity) == (D6, Side.SELL, 196)
    assert (sell.slippage_cost, sell.commission) == (2.12, 5.29)
    assert sell.reason.startswith("exit") and sell.decided_on == D5

    assert equity(result) == [
        1_000_000,  # D1 flat
        1_009_107,  # cash 95.07 + 98 x 102
        1_023_807,  # cash 144.07 (dividend 49.00) + 98 x 103
        1_033_607,  # 196 shares x 52 after the split
        1_072_807,  # 196 x 54
        1_072_066,  # sold: 144.07 + 10581.88 - 5.29
    ]
    assert [p.cash_cents for p in result.equity][1:3] == [9_507, 14_407]

    b = result.ledger.balances()
    assert b[CASH] == 1_072_066 and b[CAPITAL] == -1_000_000
    assert b[REALIZED_PNL] == -68_600  # 196 x 54 - 9898.00 of cost
    assert b[DIVIDENDS] == -4_900
    assert b[FEES] == 1_024 and b[SLIPPAGE] == 410
    assert b[position_account("FAKEA")] == 0 and b[POSITIONS_MTM] == 0 and b[UNREALIZED_PNL] == 0
    # 10,000 + 686 realized + 49 dividend - 10.24 fees - 4.10 slippage = 10,720.66
    assert result.final_equity_cents == 1_000_000 + 68_600 + 4_900 - 1_024 - 410

    kinds = [(a.session, a.kind, a.cash_cents) for a in result.actions]
    assert kinds == [(D3, "dividend", 4_900), (D4, "split", 0)]
    assert result.positions[0].quantity == 98 and result.positions[-1].quantity == 196
    assert result.warnings == []


def test_adjusted_toy_uses_back_adjusted_prices_and_no_dividend_cash() -> None:
    result = run(toy_panel(), ENTER_AND_EXIT, basis=PriceBasis.ADJUSTED)
    buy, sell = result.fills
    # Adjusted D2 open: 101 x (1 - 0.5 / 102) x 0.5 = 50.252451; fill 50.262501.
    assert buy.reference_price == pytest.approx(101 * (1 - 0.5 / 102) * 0.5)
    assert buy.quantity == 198  # floor(10000 / 50.262501)
    assert (buy.slippage_cost, buy.commission) == (1.99, 4.98)
    assert (sell.quantity, sell.reference_price, sell.commission) == (198, 54.0, 5.34)
    assert result.actions == [] and DIVIDENDS not in result.ledger.balances()
    # Cash 43.04 after the buy; 43.04 + 10689.86 - 5.34 at the exit.
    assert result.equity[1].cash_cents == 4_304
    assert result.final_equity_cents == 1_072_756


def test_same_close_fills_at_the_decision_close() -> None:
    result = run(toy_panel(), ENTER_AND_EXIT, fill_timing=FillTiming.SAME_CLOSE)
    buy, sell = result.fills
    assert (buy.session, buy.quantity, buy.reference_price) == (D1, 99, 100.0)
    assert (sell.session, sell.reference_price, sell.quantity) == (D5, 54.0, 198)
    # 10000 - 9901.98 - 4.95 = 93.07; + 49.50 dividend; + 10689.86 - 5.34 at the exit.
    assert result.equity[0].equity_cents == 999_307
    assert result.final_equity_cents == 1_082_709


def test_frictionless_run_has_no_costs() -> None:
    result = run(toy_panel(), ENTER_AND_EXIT, commission_bps=0, commission_min=0, half_spread_bps=0)
    b = result.ledger.balances()
    assert b.get(FEES, 0) == 0 and b.get(SLIPPAGE, 0) == 0
    # floor(10000 / 101) = 99 shares; 1.00 cash + 49.50 dividend + 198 x 54 at the exit.
    assert result.final_equity_cents == 100 + 4_950 + 198 * 5_400


def flat_panel(days: list[dt.date], prices: dict[str, list[float]]) -> MarketPanel:
    return MarketPanel.from_frames({s: bars_frame(days, p, p) for s, p in prices.items()}, {}, days)


def test_short_pays_borrow_and_reconciles() -> None:
    days = TOY_DAYS
    panel = flat_panel(days, {"FAKEA": [100.0, 100.0, 98.0, 96.0, 95.0, 95.0]})
    result = run(panel, {D1: {"FAKEA": -0.5}, D5: {}}, allow_short=True)
    short, cover = result.fills
    assert short.side is Side.SELL and short.quantity == 50  # floor(5000 / 99.98)
    assert cover.side is Side.BUY and cover.quantity == 50
    b = result.ledger.balances()
    assert b[BORROW_COST] > 0
    assert b[REALIZED_PNL] < 0  # a gain: bought back cheaper
    assert result.final_equity_cents == result.ledger.balance(CASH)


def test_short_targets_are_clipped_when_not_allowed() -> None:
    panel = flat_panel(TOY_DAYS, {"FAKEA": [100.0] * 6})
    result = run(panel, {D1: {"FAKEA": -0.5}})
    assert result.fills == []
    assert any("does not allow shorting" in w for w in result.warnings)


def test_insufficient_cash_scales_buys_and_applies_the_band() -> None:
    panel = flat_panel(TOY_DAYS, {"FAKEA": [10.0] * 6, "FAKEB": [10.0] * 6})
    # 1 % commission: two half-weight buys cost more than the cash.
    result = run(panel, {D1: {"FAKEA": 0.5, "FAKEB": 0.5}}, commission_bps=100)
    assert [f.quantity for f in result.fills] == [494, 494]
    assert any("Not enough cash" in w for w in result.warnings)
    assert result.equity[1].cash_cents >= 0

    # Fully invested in A, then ask for 3 % in B: only ~1 % of cash is left, so the
    # scaled buy falls under the 2 % band and is skipped instead of churning.
    result = run(panel, {D1: {"FAKEA": 0.99}, D2: {"FAKEA": 0.97, "FAKEB": 0.03}})
    assert [f.symbol for f in result.fills] == ["FAKEA"]
    skipped = [o for o in result.orders if o.status == "skipped"]
    assert skipped[0].intent.symbol == "FAKEB" and "band" in skipped[0].note


def test_leverage_borrows_cash_on_margin_and_pays_interest() -> None:
    panel = flat_panel(TOY_DAYS, {"FAKEA": [10.0] * 6, "FAKEB": [10.0] * 6})
    levered = run(panel, {D1: {"FAKEA": 0.75, "FAKEB": 0.75}}, gross_cap=1.5)
    # floor(7,500 / 10.002) = 749 shares each: 2 x (7,491.50 + 3.75 commission) = 14,990.50,
    # within the buying power of 10,000 cash + 0.5 x 10,000 margin.
    assert [f.quantity for f in levered.fills] == [749, 749]
    after = levered.equity[1]
    assert after.cash_cents == 1_000_000 - 1_499_050 - 20  # margin accrues from the fill day
    assert after.gross_exposure == pytest.approx(1.5, abs=0.01)
    # Cash rate 0 + 100 bps spread: 4,990.50 x 1 % / 252 = 0.198 -> 20 cents a session.
    balances = levered.ledger.balances()
    assert balances[MARGIN_INTEREST] == 20 * 5  # sessions D2 ... D6
    assert levered.equity[-1].cash_cents == after.cash_cents - 4 * 20

    capped = run(panel, {D1: {"FAKEA": 0.75, "FAKEB": 0.75}})
    assert all(f.quantity <= 500 for f in capped.fills)  # scaled to the 1.0 cap
    assert MARGIN_INTEREST not in capped.ledger.balances()


def test_missing_open_skips_the_order_and_missing_close_marks_at_last_price() -> None:
    import polars as pl

    bars = bars_frame(TOY_DAYS, [100.0] * 6, [100.0] * 6).filter(pl.col("session_date") != D2)
    panel = MarketPanel.from_frames({"FAKEA": bars}, {}, TOY_DAYS)
    result = run(panel, {D1: {"FAKEA": 1.0}})
    assert result.orders[0].status == "skipped" and "no open price" in result.orders[0].note
    assert any("order skipped" in w for w in result.warnings)
    # The strategy keeps its target, so nothing else is bought; equity is untouched.
    assert result.final_equity_cents == 1_000_000

    gap = bars_frame(TOY_DAYS, [100.0] * 6, [100.0] * 6).filter(pl.col("session_date") != D4)
    panel = MarketPanel.from_frames({"FAKEA": gap}, {}, TOY_DAYS)
    result = run(panel, {D1: {"FAKEA": 1.0}})
    assert result.equity[3].equity_cents == result.equity[2].equity_cents
    assert any("last known price" in w for w in result.warnings)


def test_decision_on_the_last_session_is_pending() -> None:
    result = run(toy_panel(), {D6: {"FAKEA": 1.0}})
    assert result.fills == []
    assert [o.status for o in result.orders] == ["pending"]


def test_run_window_warmup_and_cancel() -> None:
    panel = toy_panel()
    strategy = ScriptedStrategy({D3: {"FAKEA": 1.0}})
    result = ReferenceEngine().run(
        EngineRequest(
            panel,
            strategy,
            no_params(),
            ExecutionConfig(),
            PriceBasis.RAW_WITH_ACTIONS,
            1_000_000,
            start_index=2,
            end_index=4,
        )
    )
    assert result.sessions == [D3, D4, D5] and strategy.seen == [D3, D4, D5]
    assert result.ledger.entries[0].session == D3
    with pytest.raises(RunStoppedError):
        ReferenceEngine().run(
            EngineRequest(
                panel,
                strategy,
                no_params(),
                ExecutionConfig(),
                PriceBasis.ADJUSTED,
                1_000_000,
                should_stop=lambda: True,
            )
        )
    with pytest.raises(ValueError, match="window"):
        ReferenceEngine().run(
            EngineRequest(
                panel,
                strategy,
                no_params(),
                ExecutionConfig(),
                PriceBasis.ADJUSTED,
                1_000_000,
                start_index=5,
                end_index=2,
            )
        )


def test_targets_outside_the_panel_are_a_bug() -> None:
    with pytest.raises(ValueError, match="outside the run"):
        run(toy_panel(), {D1: {"FAKEZ": 0.5}})


def test_progress_is_reported() -> None:
    seen: list[float] = []
    ReferenceEngine().run(
        EngineRequest(
            toy_panel(),
            ScriptedStrategy({}),
            no_params(),
            ExecutionConfig(),
            PriceBasis.ADJUSTED,
            1_000_000,
            on_progress=lambda p, _: seen.append(p),
        )
    )
    assert seen[-1] == 1.0 and seen == sorted(seen)
