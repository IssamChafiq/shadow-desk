"""Property tests: the books always balance and the equity identity always holds."""

from __future__ import annotations

import datetime as dt

from hypothesis import given, settings
from hypothesis import strategies as st

from shadowdesk.core.execution import ExecutionConfig
from shadowdesk.core.ledger import is_asset
from shadowdesk.core.money import to_cents
from shadowdesk.core.portfolio import Portfolio, plan_orders
from shadowdesk.core.types import TargetPortfolio

D = dt.date(2024, 1, 2)
SYMBOLS = ("FAKEA", "FAKEB", "FAKEC")

prices = st.floats(min_value=0.5, max_value=500, allow_nan=False).map(lambda p: round(p, 4))
trade = st.tuples(
    st.just("trade"),
    st.sampled_from(SYMBOLS),
    st.integers(min_value=-60, max_value=60),
    prices,
    st.floats(min_value=0, max_value=50),  # slippage bps
)
dividend = st.tuples(
    st.just("dividend"), st.sampled_from(SYMBOLS), st.floats(min_value=0.01, max_value=5)
)
split = st.tuples(
    st.just("split"), st.sampled_from(SYMBOLS), st.sampled_from([2.0, 3.0, 1.5, 0.5, 0.25, 0.1])
)
mark = st.tuples(st.just("mark"), st.fixed_dictionaries({s: prices for s in SYMBOLS}))
operations = st.lists(st.one_of(trade, dividend, split, mark), min_size=1, max_size=40)


@settings(max_examples=150, deadline=None)
@given(ops=operations, fractional=st.booleans(), borrow=st.booleans())
def test_books_balance_and_equity_identity_holds(
    ops: list[tuple[object, ...]], fractional: bool, borrow: bool
) -> None:
    cfg = ExecutionConfig()
    portfolio = Portfolio(10_000_000, D)
    last = dict.fromkeys(SYMBOLS, 100.0)
    for op in ops:
        kind = op[0]
        if kind == "trade":
            _, symbol, qty, price, slip_bps = op
            assert isinstance(symbol, str) and isinstance(qty, int)
            assert isinstance(price, float) and isinstance(slip_bps, float)
            fill = price * (1 + (slip_bps if qty > 0 else -slip_bps) / 1e4)
            portfolio.trade(
                D, symbol, float(qty), price, fill, cfg.commission_cents(abs(qty) * fill), "t"
            )
            last[symbol] = price
        elif kind == "dividend":
            _, symbol, amount = op
            assert isinstance(symbol, str) and isinstance(amount, float)
            portfolio.dividend(D, symbol, amount)
        elif kind == "split":
            _, symbol, ratio = op
            assert isinstance(symbol, str) and isinstance(ratio, float)
            last[symbol] /= ratio
            portfolio.split(D, symbol, ratio, last[symbol], fractional=fractional)
        else:
            marks = op[1]
            assert isinstance(marks, dict)
            last.update(marks)
            if borrow:
                portfolio.accrue_borrow(D, last, cfg.daily_borrow_rate())
            portfolio.accrue_interest(D, 0.0002)
            portfolio.accrue_margin(D, cfg.daily_margin_rate())  # trades may borrow cash
        values = portfolio.mark_to_market(D, last)
        equity = portfolio.reconcile(values)  # raises on any mismatch

        ledger = portfolio.ledger
        debits, credits = ledger.journal_totals()
        assert debits == credits
        balances = ledger.balances()
        assert sum(balances.values()) == 0
        # Assets equal capital plus income minus expenses (everything on the other side).
        assert ledger.assets() == -sum(v for k, v in balances.items() if not is_asset(k))
        assert equity == portfolio.cash + sum(
            to_cents(p.quantity * last[s]) for s, p in portfolio.positions.items()
        )
        if not fractional:
            assert all(float(p.quantity).is_integer() for p in portfolio.positions.values())


weights = st.floats(min_value=-1, max_value=1, allow_nan=False)


@settings(max_examples=200, deadline=None)
@given(
    current=st.dictionaries(st.sampled_from(SYMBOLS), weights, max_size=3),
    shift=st.floats(min_value=-0.0199, max_value=0.0199),
)
def test_no_orders_when_target_is_within_the_band(current: dict[str, float], shift: float) -> None:
    target_weights = {s: max(-1.0, min(1.0, w + shift)) for s, w in current.items() if w != 0}
    target_weights = {s: w if w != 0 else 1e-9 for s, w in target_weights.items()}
    target = TargetPortfolio(D, target_weights, {s: "hold" for s in target_weights})
    plan = plan_orders(
        target,
        current_weights=current,
        quantities={s: (1.0 if w else 0.0) for s, w in current.items()},
        prices=dict.fromkeys(SYMBOLS, 100.0),
        equity_cents=10_000_000,
        config=ExecutionConfig(allow_short=True, gross_cap=1.0),
        can_short=True,
    )
    if sum(abs(w) for w in target_weights.values()) <= 1.0:
        assert plan.intents == []


@settings(max_examples=200, deadline=None)
@given(
    target=st.dictionaries(st.sampled_from(SYMBOLS), weights, max_size=3),
    cap=st.floats(min_value=0.1, max_value=2.0),
    allow=st.booleans(),
)
def test_planned_weights_respect_the_cap_and_the_short_rule(
    target: dict[str, float], cap: float, allow: bool
) -> None:
    portfolio = TargetPortfolio(D, target, {s: "x" for s in target})
    plan = plan_orders(
        portfolio,
        current_weights={},
        quantities={},
        prices=dict.fromkeys(SYMBOLS, 100.0),
        equity_cents=10_000_000,
        config=ExecutionConfig(allow_short=allow, gross_cap=cap),
        can_short=True,
    )
    assert sum(abs(w) for w in plan.weights.values()) <= cap + 1e-9
    if not allow:
        assert all(w >= 0 for w in plan.weights.values())
