"""Portfolio bookkeeping and order planning, against hand-computed cents."""

from __future__ import annotations

import datetime as dt

import pytest
from hypothesis import given
from hypothesis import strategies as st

from shadowdesk.core.execution import ExecutionConfig
from shadowdesk.core.ledger import (
    BORROW_COST,
    CASH,
    DIVIDENDS,
    FEES,
    INTEREST,
    POSITIONS_MTM,
    REALIZED_PNL,
    SLIPPAGE,
    UNREALIZED_PNL,
    position_account,
)
from shadowdesk.core.portfolio import (
    Portfolio,
    plan_orders,
    target_quantity,
    trade_cash_change,
)
from shadowdesk.core.types import Side, TargetPortfolio

D = dt.date(2024, 1, 2)
POS = position_account("FAKEA")


def book(capital: int = 1_000_000) -> Portfolio:
    return Portfolio(capital, D)


def test_buy_books_cost_at_reference_and_slippage_separately() -> None:
    p = book()
    result = p.trade(D, "FAKEA", 98, 101.0, 101.0202, 495, "buy")
    b = p.ledger.balances()
    assert b[POS] == 989_800  # 98 x 101.00
    assert b[SLIPPAGE] == 198  # 98 x 0.0202 = 1.9796 -> 1.98
    assert b[FEES] == 495
    assert b[CASH] == p.cash == 1_000_000 - 989_998 - 495
    assert result.cash_change == -(989_998 + 495) and result.realized == 0


def test_partial_and_full_close_realize_against_cost() -> None:
    p = book()
    p.trade(D, "FAKEA", 100, 50.0, 50.0, 0, "buy")
    result = p.trade(D, "FAKEA", -40, 60.0, 60.0, 0, "sell 40")
    assert result.realized == 40_000  # 40 x (60 - 50)
    assert p.positions["FAKEA"].cost == 300_000 and p.quantity("FAKEA") == 60
    p.trade(D, "FAKEA", -60, 45.0, 45.0, 0, "sell rest")
    assert "FAKEA" not in p.positions
    assert p.ledger.balance(POS) == 0
    assert p.ledger.balance(REALIZED_PNL) == -(40_000 - 30_000)  # credit = gain 100.00


def test_crossing_zero_closes_then_opens() -> None:
    p = book()
    p.trade(D, "FAKEA", 10, 100.0, 100.0, 0, "buy")
    p.trade(D, "FAKEA", -15, 110.0, 110.0, 0, "flip short")
    assert p.quantity("FAKEA") == -5
    assert p.positions["FAKEA"].cost == -55_000
    assert p.ledger.balance(REALIZED_PNL) == -10_000


def test_short_cover_gain_and_dividend_paid_by_short() -> None:
    p = book()
    p.trade(D, "FAKEA", -10, 100.0, 100.0, 0, "short")
    assert p.cash == 1_100_000
    paid = p.dividend(D, "FAKEA", 0.5)
    assert paid == -500 and p.ledger.balance(DIVIDENDS) == 500
    p.trade(D, "FAKEA", 10, 90.0, 90.0, 0, "cover")
    assert p.ledger.balance(REALIZED_PNL) == -10_000  # 100.00 gain
    assert p.cash == 1_000_000 - 500 + 10_000


def test_dividend_on_long() -> None:
    p = book()
    p.trade(D, "FAKEA", 98, 101.0, 101.0, 0, "buy")
    assert p.dividend(D, "FAKEA", 0.5) == 4_900
    assert p.ledger.balance(DIVIDENDS) == -4_900
    assert p.dividend(D, "FAKEB", 1.0) == 0


def test_split_keeps_cost_and_pays_cash_in_lieu() -> None:
    p = book()
    p.trade(D, "FAKEA", 99, 30.0, 30.0, 0, "buy")
    qty, cash = p.split(D, "FAKEA", 1.5, 20.5, fractional=False)  # 148.5 -> 148 + 0.5 share
    assert qty == 148 and cash == 1_025
    # Cost relieved for 0.5 of 148.5 shares: 297000 x 0.5 / 148.5 = 1000 cents.
    assert p.positions["FAKEA"].cost == 296_000
    assert p.ledger.balance(REALIZED_PNL) == -25  # 10.25 received for 10.00 of cost


def test_reverse_split_and_fractional_mode() -> None:
    p = book()
    p.trade(D, "FAKEA", 95, 2.0, 2.0, 0, "buy")
    qty, cash = p.split(D, "FAKEA", 0.1, 20.0, fractional=False)  # 9.5 -> 9 + 0.5
    assert (qty, cash) == (9, 1_000)
    q = book()
    q.trade(D, "FAKEA", 95, 2.0, 2.0, 0, "buy")
    assert q.split(D, "FAKEA", 0.1, 20.0, fractional=True) == (9.5, 0)


def test_borrow_and_interest_accruals() -> None:
    p = book()
    p.trade(D, "FAKEA", -100, 100.0, 100.0, 0, "short")
    fee = p.accrue_borrow(D, {"FAKEA": 100.0}, ExecutionConfig().daily_borrow_rate())
    assert fee == 20  # 10000 x 0.005 / 252 = 0.198 -> 0.20
    assert p.ledger.balance(BORROW_COST) == 20
    earned = p.accrue_interest(D, 0.0001)
    assert earned == to_cents_of(p.cash - earned, 0.0001)
    assert p.ledger.balance(INTEREST) == -earned
    assert p.accrue_interest(D, 0.0) == 0


def to_cents_of(cash_cents: int, rate: float) -> int:
    from shadowdesk.core.money import to_cents

    return to_cents(cash_cents / 100 * rate)


def test_mark_to_market_and_reconcile() -> None:
    p = book()
    p.trade(D, "FAKEA", 98, 101.0, 101.0202, 495, "buy")
    values = p.mark_to_market(D, {"FAKEA": 102.0})
    assert values == {"FAKEA": 999_600}
    assert p.ledger.balance(POSITIONS_MTM) == 999_600 - 989_800
    assert p.ledger.balance(UNREALIZED_PNL) == -9_800
    assert p.reconcile(values) == 1_009_107
    p.trade(D, "FAKEA", -98, 104.0, 104.0, 0, "sell")
    values = p.mark_to_market(D, {})
    assert values == {} and p.ledger.balance(POSITIONS_MTM) == 0
    assert p.reconcile(values) == p.cash


def test_weights_and_exposure() -> None:
    values = {"FAKEA": 60_000, "FAKEB": -20_000}
    assert Portfolio.weights(values, 100_000) == {"FAKEA": 0.6, "FAKEB": -0.2}
    assert Portfolio.exposure(values, 100_000) == (0.8, 0.4)
    assert Portfolio.exposure(values, 0) == (0.0, 0.0)


# --------------------------------------------------------------------- planning


def plan(
    weights: dict[str, float],
    current: dict[str, float],
    quantities: dict[str, float] | None = None,
    *,
    cfg: ExecutionConfig | None = None,
    can_short: bool = False,
    rebalance: bool = True,
):  # type: ignore[no-untyped-def]
    target = (
        TargetPortfolio(D, weights, {s: "why" for s in weights})
        if rebalance
        else TargetPortfolio.keep(D)
    )
    return plan_orders(
        target,
        current_weights=current,
        quantities=quantities if quantities is not None else {s: 1.0 for s in current},
        prices={s: 100.0 for s in {*weights, *current}},
        equity_cents=10_000_000,
        config=cfg or ExecutionConfig(),
        can_short=can_short,
    )


def test_band_skips_small_changes_but_exits_always_execute() -> None:
    result = plan({"FAKEA": 0.50, "FAKEB": 0.30}, {"FAKEA": 0.49, "FAKEB": 0.20, "FAKEC": 0.005})
    by_symbol = {i.symbol: i for i in result.intents}
    assert set(by_symbol) == {"FAKEB", "FAKEC"}  # A within the 2 % band, C exits
    assert by_symbol["FAKEB"].side is Side.BUY
    assert by_symbol["FAKEC"].side is Side.SELL and by_symbol["FAKEC"].target_weight == 0
    assert by_symbol["FAKEC"].reason.startswith("exit")
    assert by_symbol["FAKEC"].est_quantity == -1.0


def test_new_entry_below_band_is_skipped_and_keep_plans_nothing() -> None:
    assert plan({"FAKEA": 0.01}, {}, {}).intents == []
    assert plan({}, {"FAKEA": 0.5}, rebalance=False).intents == []


def test_shorts_are_clipped_unless_declared_and_allowed() -> None:
    result = plan({"FAKEA": -0.5}, {}, {}, can_short=True)
    assert result.intents == [] and "does not allow shorting" in result.warnings[0]
    result = plan({"FAKEA": -0.5}, {}, {}, cfg=ExecutionConfig(allow_short=True))
    assert result.intents == [] and "long-only" in result.warnings[0]
    result = plan({"FAKEA": -0.5}, {}, {}, cfg=ExecutionConfig(allow_short=True), can_short=True)
    assert result.intents[0].side is Side.SELL and result.weights == {"FAKEA": -0.5}


def test_gross_cap_scales_pro_rata() -> None:
    result = plan(
        {"FAKEA": 0.8, "FAKEB": -0.6},
        {},
        {},
        cfg=ExecutionConfig(allow_short=True, gross_cap=0.7),
        can_short=True,
    )
    assert result.weights == pytest.approx({"FAKEA": 0.4, "FAKEB": -0.3})
    assert "above the cap" in result.warnings[0]


def test_target_quantity_floors_toward_zero() -> None:
    assert target_quantity(1.0, 1_000_000, 101.0202, fractional=False) == 98
    assert target_quantity(-0.5, 1_000_000, 33.0, fractional=False) == -151
    assert target_quantity(0.5, 1_000_000, 33.0, fractional=True) == pytest.approx(151.515151515)
    assert target_quantity(0.0, 1_000_000, 10.0, fractional=False) == 0
    assert target_quantity(0.5, 1_000_000, float("nan"), fractional=False) == 0


shares = st.one_of(
    st.integers(-1000, 1000).map(float),
    st.floats(-1000, 1000, allow_nan=False).map(lambda q: round(q, 9)),
)
prices = st.floats(0.01, 5000, allow_nan=False)


@given(held=shares, change=shares, price=prices, fill=prices, commission=st.integers(0, 10_000))
def test_trade_cash_change_is_the_cash_a_trade_moves(
    held: float, change: float, price: float, fill: float, commission: int
) -> None:
    def moved(change: float) -> None:
        p = book()
        p.trade(D, "FAKEA", held, price, price, 0, "open")
        expected = p.trade(D, "FAKEA", change, price, fill, commission, "trade").cash_change
        assert trade_cash_change(p_held, change, fill, commission) == expected

    p_held = 0.0 if abs(held) < 1e-9 else held
    moved(change)
    moved(-held - change)  # ends at -change: crosses zero whenever held and change share a sign
    moved(-held)  # a full exit
