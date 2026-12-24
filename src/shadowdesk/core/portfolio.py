"""Positions, their bookkeeping, and the step from target weights to orders.

:class:`Portfolio` holds cash and positions and posts every change to the
:class:`~shadowdesk.core.ledger.Ledger`. It keeps both in step: after each
mark-to-market, ``cash + sum(quantity x close)`` must equal the ledger's
assets to the cent.

:func:`plan_orders` diffs current weights against a strategy's target and
applies the rebalance band, the short-selling rule and the gross-exposure cap.
:func:`target_quantity` sizes an order once its fill price is known.
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Mapping
from dataclasses import dataclass

from shadowdesk.core.execution import ExecutionConfig
from shadowdesk.core.ledger import (
    BORROW_COST,
    CAPITAL,
    CASH,
    DIVIDENDS,
    FEES,
    INTEREST,
    MARGIN_INTEREST,
    POSITIONS_MTM,
    REALIZED_PNL,
    SLIPPAGE,
    UNREALIZED_PNL,
    Ledger,
    ReconciliationError,
    position_account,
)
from shadowdesk.core.money import scale_cents, to_cents
from shadowdesk.core.types import OrderIntent, Side, TargetPortfolio

QUANTITY_EPSILON = 1e-9
"""Quantities closer to zero than this are zero (fractional-share rounding noise)."""


def _sign(x: float) -> int:
    return (x > 0) - (x < 0)


def _clean(quantity: float) -> float:
    """Round away float noise: 9.500000000000002 shares are 9.5 shares."""
    return round(quantity, 9)


def _split_at_zero(held: float, change: float) -> tuple[float, float, float]:
    """A trade as ``(change, closing part, opening part)``.

    Selling more than is held (long to short, or the reverse) first closes the
    position and then opens the opposite one. A change that leaves float dust
    behind is a full exit.
    """
    if abs(held + change) < QUANTITY_EPSILON:
        change = -held
    closing = 0.0
    if held != 0 and _sign(change) != _sign(held):
        closing = _sign(change) * min(abs(change), abs(held))
    return change, closing, change - closing


def trade_cash_change(held: float, change: float, fill_price: float, commission_cents: int) -> int:
    """Cents of cash a trade will move: negative for a purchase, positive for a sale.

    A broker statement rounds each booking to whole cents, so a trade that
    crosses zero is two amounts (closing and opening), rounded separately. This
    is what :meth:`Portfolio.trade` does; sizing uses it to know the cash a sale
    frees before the sale is booked.
    """
    change, closing, opening = _split_at_zero(held, change)
    if change == 0:
        return 0
    return -to_cents(closing * fill_price) - to_cents(opening * fill_price) - commission_cents


@dataclass(slots=True)
class Position:
    quantity: float
    cost: int
    """Cost basis in cents at reference prices, signed like the quantity."""


@dataclass(frozen=True, slots=True)
class TradeResult:
    """Cents moved by one trade: what the engine needs to build a :class:`Fill`."""

    cash_change: int
    slippage: int
    commission: int
    realized: int


@dataclass(frozen=True, slots=True)
class PortfolioState:
    """Cash and positions as plain data (cents and shares), without the ledger."""

    cash: int
    positions: dict[str, Position]
    """Copies: changing them never touches the portfolio they came from."""


class Portfolio:
    """Cash and positions of one simulated account, mirrored in a ledger."""

    def __init__(self, capital_cents: int, opened_on: dt.date, ledger: Ledger | None = None):
        if capital_cents <= 0:
            raise ValueError("initial capital must be positive")
        self.ledger = ledger if ledger is not None else Ledger()
        self.cash = capital_cents
        self.positions: dict[str, Position] = {}
        self.ledger.post(
            opened_on, "Opening capital", [(CASH, capital_cents), (CAPITAL, -capital_cents)]
        )

    @classmethod
    def from_state(cls, state: PortfolioState, ledger: Ledger) -> Portfolio:
        """Resume a portfolio from a snapshot; no opening entry is posted.

        ``ledger`` must already hold the matching balances (``Ledger.from_balances``):
        the next :meth:`reconcile` raises if the two disagree.
        """
        portfolio = cls.__new__(cls)
        portfolio.ledger = ledger
        portfolio.cash = state.cash
        portfolio.positions = {s: Position(p.quantity, p.cost) for s, p in state.positions.items()}
        return portfolio

    def to_state(self) -> PortfolioState:
        return PortfolioState(
            self.cash, {s: Position(p.quantity, p.cost) for s, p in self.positions.items()}
        )

    # ----------------------------------------------------------------- reading

    def quantity(self, symbol: str) -> float:
        position = self.positions.get(symbol)
        return position.quantity if position else 0.0

    def holdings(self) -> dict[str, float]:
        return {s: p.quantity for s, p in self.positions.items()}

    def market_value(self, symbol: str, price: float) -> int:
        return to_cents(self.quantity(symbol) * price)

    def values(self, prices: Mapping[str, float]) -> dict[str, int]:
        """Market value of each position at ``prices``, in cents."""
        return {s: to_cents(p.quantity * prices[s]) for s, p in self.positions.items()}

    def equity(self, prices: Mapping[str, float]) -> int:
        """Cash plus every position at ``prices``, in cents."""
        return self.cash + sum(self.values(prices).values())

    @staticmethod
    def weights(values: Mapping[str, int], equity_cents: int) -> dict[str, float]:
        """Position values as fractions of equity."""
        if equity_cents <= 0:
            return {s: 0.0 for s in values}
        return {s: v / equity_cents for s, v in values.items()}

    @staticmethod
    def exposure(values: Mapping[str, int], equity_cents: int) -> tuple[float, float]:
        """Gross and net exposure as fractions of equity."""
        if equity_cents <= 0:
            return 0.0, 0.0
        return (
            sum(abs(v) for v in values.values()) / equity_cents,
            sum(values.values()) / equity_cents,
        )

    # ------------------------------------------------------------------ events

    def trade(
        self,
        session: dt.date,
        symbol: str,
        quantity_change: float,
        reference_price: float,
        fill_price: float,
        commission_cents: int,
        memo: str,
    ) -> TradeResult:
        """Buy (positive change) or sell (negative) and post the entry.

        A trade that crosses zero (long to short) is booked as a closing part
        then an opening part. Each part values the shares twice: ``v`` at the
        reference price and ``f`` at the fill price.

        * opening: ``positions +v``, ``slippage +(f - v)``, ``cash -f``
        * closing: ``positions -r`` (cost relieved), ``slippage +(f - v)``,
          ``realized_pnl +(v + r)``, ``cash -f``

        Values are signed by the quantity, so a sale has negative ``v`` and ``f``.
        The position is carried at the reference price and slippage is a
        separate expense, which keeps the cost of trading visible in the books.
        """
        q = self.quantity(symbol)
        quantity_change, closing, opening = _split_at_zero(q, quantity_change)
        if quantity_change == 0:
            return TradeResult(0, 0, 0, 0)

        lines: list[tuple[str, int]] = []
        position = self.positions.get(symbol) or Position(0.0, 0)
        cash_change = slippage = realized = 0
        if closing:
            v = to_cents(closing * reference_price)
            f = to_cents(closing * fill_price)
            full = abs(closing) >= abs(q) - QUANTITY_EPSILON
            relieved = position.cost if full else scale_cents(position.cost, abs(closing), abs(q))
            lines += [
                (position_account(symbol), -relieved),
                (SLIPPAGE, f - v),
                (REALIZED_PNL, v + relieved),
                (CASH, -f),
            ]
            position.cost -= relieved
            position.quantity = 0.0 if full else _clean(q + closing)
            cash_change -= f
            slippage += f - v
            realized -= v + relieved  # credit balance is a gain
        if opening:
            v = to_cents(opening * reference_price)
            f = to_cents(opening * fill_price)
            lines += [(position_account(symbol), v), (SLIPPAGE, f - v), (CASH, -f)]
            position.cost += v
            position.quantity = _clean(position.quantity + opening)
            cash_change -= f
            slippage += f - v
        if commission_cents:
            lines += [(FEES, commission_cents), (CASH, -commission_cents)]
            cash_change -= commission_cents

        self.ledger.post(session, memo, lines)
        self.cash += cash_change
        self._store(symbol, position)
        return TradeResult(cash_change, slippage, commission_cents, realized)

    def dividend(self, session: dt.date, symbol: str, per_share: float) -> int:
        """Credit (or, for a short, debit) a cash dividend on its ex-date.

        Whoever holds the share at the start of the ex-date is entitled to the
        dividend. A short seller must pay it to the lender of the shares.
        """
        amount = to_cents(self.quantity(symbol) * per_share)
        if amount:
            memo = f"Dividend {symbol} {per_share:g}/share x {self.quantity(symbol):g}"
            self.ledger.post(session, memo, [(CASH, amount), (DIVIDENDS, -amount)])
            self.cash += amount
        return amount

    def split(
        self,
        session: dt.date,
        symbol: str,
        ratio: float,
        reference_price: float,
        *,
        fractional: bool,
    ) -> tuple[float, int]:
        """Apply a split of ``ratio`` new shares per old share on its ex-date.

        The cost basis is unchanged: the holder owns the same slice of the
        company. Without fractional shares, a fractional remainder (3-for-2 on
        an odd lot, or a reverse split) is paid out as cash in lieu at
        ``reference_price``. Returns the new quantity and the cash in lieu in cents.
        """
        position = self.positions.get(symbol)
        if position is None or ratio <= 0:
            return self.quantity(symbol), 0
        position.quantity = _clean(position.quantity * ratio)
        if fractional:
            return position.quantity, 0
        remainder = _clean(position.quantity - math.trunc(position.quantity))
        if remainder == 0:
            return position.quantity, 0
        result = self.trade(
            session,
            symbol,
            -remainder,
            reference_price,
            reference_price,
            0,
            f"Cash in lieu {symbol}: {remainder:g} fractional share(s) after split {ratio:g}",
        )
        return self.quantity(symbol), result.cash_change

    def accrue_borrow(
        self, session: dt.date, prices: Mapping[str, float], daily_rate: float
    ) -> int:
        """Charge one session of borrow fees on the market value of every short."""
        total = 0
        for symbol, position in self.positions.items():
            if position.quantity < 0:
                total += to_cents(-position.quantity * prices[symbol] * daily_rate)
        if total:
            self.ledger.post(
                session, "Borrow fee on shorts", [(BORROW_COST, total), (CASH, -total)]
            )
            self.cash -= total
        return total

    def accrue_interest(self, session: dt.date, daily_rate: float) -> int:
        """One session of interest on positive cash (the risk-free rate, when enabled)."""
        if daily_rate <= 0 or self.cash <= 0:
            return 0
        amount = to_cents(self.cash / 100 * daily_rate)
        if amount:
            self.ledger.post(session, "Interest on cash", [(CASH, amount), (INTEREST, -amount)])
            self.cash += amount
        return amount

    def accrue_margin(self, session: dt.date, daily_rate: float) -> int:
        """One session of interest on borrowed cash (negative cash), when leveraged."""
        if daily_rate <= 0 or self.cash >= 0:
            return 0
        amount = to_cents(-self.cash / 100 * daily_rate)
        if amount:
            self.ledger.post(
                session,
                "Margin interest on borrowed cash",
                [(MARGIN_INTEREST, amount), (CASH, -amount)],
            )
            self.cash -= amount
        return amount

    def mark_to_market(self, session: dt.date, prices: Mapping[str, float]) -> dict[str, int]:
        """Revalue every position at ``prices`` (the close); returns the position values.

        Positions stay at cost in ``positions:<SYM>``. One fair-value adjustment
        account, ``positions_mtm``, holds the difference between market value and
        cost of the whole book; each mark moves it to its new level against
        ``unrealized_pnl``. A closed position's gain leaves it at the next mark,
        once ``realized_pnl`` has recorded it.
        """
        values = self.values(prices)
        cost = sum(p.cost for p in self.positions.values())
        delta = sum(values.values()) - cost - self.ledger.balance(POSITIONS_MTM)
        if delta:
            self.ledger.post(
                session,
                "Mark to market at close",
                [(POSITIONS_MTM, delta), (UNREALIZED_PNL, -delta)],
            )
        return values

    def reconcile(self, values: Mapping[str, int]) -> int:
        """Check the books against the positions after a mark; returns equity in cents.

        ``values`` are the position values the mark used (from :meth:`mark_to_market`).
        """
        if set(values) != set(self.positions):
            raise ReconciliationError("valuation does not cover exactly the open positions")
        equity = self.cash + sum(values.values())
        if self.ledger.balance(CASH) != self.cash:
            raise ReconciliationError(
                f"ledger cash {self.ledger.balance(CASH)} != portfolio cash {self.cash}"
            )
        for symbol, position in self.positions.items():
            if self.ledger.balance(position_account(symbol)) != position.cost:
                raise ReconciliationError(f"{symbol}: ledger cost differs from position cost")
        self.ledger.check(equity)
        return equity

    def _store(self, symbol: str, position: Position) -> None:
        if abs(position.quantity) < QUANTITY_EPSILON:
            if position.cost != 0:
                raise ReconciliationError(f"{symbol}: flat position with cost {position.cost}")
            self.positions.pop(symbol, None)
        else:
            self.positions[symbol] = position


# ---------------------------------------------------------------------- planning


@dataclass(frozen=True, slots=True)
class OrderPlan:
    intents: list[OrderIntent]
    warnings: list[str]
    weights: dict[str, float]
    """The target after short clipping and the gross cap: what the intents aim for."""


def plan_orders(
    target: TargetPortfolio,
    *,
    current_weights: Mapping[str, float],
    quantities: Mapping[str, float],
    prices: Mapping[str, float],
    equity_cents: int,
    config: ExecutionConfig,
    can_short: bool,
) -> OrderPlan:
    """Diff the target against current weights.

    * ``target.rebalance=False`` keeps everything: no orders.
    * Short targets are set to zero unless the strategy declares shorting and
      the run allows it.
    * If gross exposure exceeds the cap, all weights are scaled down pro rata.
    * A target of exactly zero on a held position is always executed (a full
      exit). Any other change smaller than the rebalance band is skipped: it
      would cost more in fees than it corrects in drift.
    """
    if not target.rebalance:
        return OrderPlan([], [], {})
    warnings: list[str] = []
    weights = dict(target.weights)

    if not (config.allow_short and can_short):
        clipped = sorted(s for s, w in weights.items() if w < 0)
        if clipped:
            for s in clipped:
                weights[s] = 0.0
            why = "the run does not allow shorting" if can_short else "the strategy is long-only"
            warnings.append(f"Short target(s) set to zero ({why}): {', '.join(clipped)}")

    gross = sum(abs(w) for w in weights.values())
    if gross > config.gross_cap + 1e-12:
        scale = config.gross_cap / gross
        weights = {s: w * scale for s, w in weights.items()}
        warnings.append(
            f"Gross exposure {gross:.2f} above the cap {config.gross_cap:.2f}: "
            f"weights scaled by {scale:.4f}"
        )

    equity = equity_cents / 100
    intents: list[OrderIntent] = []
    for symbol in sorted(set(weights) | {s for s, q in quantities.items() if q != 0}):
        tw = weights.get(symbol, 0.0)
        cw = current_weights.get(symbol, 0.0)
        held = quantities.get(symbol, 0.0)
        if tw == 0.0:
            if held == 0:
                continue
        elif abs(tw - cw) < config.rebalance_band or tw == cw:
            continue
        side = Side.BUY if tw > cw else Side.SELL
        price = prices.get(symbol, math.nan)
        est = (tw * equity / price - held) if math.isfinite(price) and price > 0 else math.nan
        if tw == 0.0:
            est = -held
        reason = target.reasons.get(symbol, "").strip() or (
            "exit: no longer in the target portfolio" if tw == 0 else "rebalance"
        )
        intents.append(
            OrderIntent(
                decided_on=target.as_of,
                symbol=symbol,
                side=side,
                target_weight=tw,
                current_weight=cw,
                reason=reason,
                est_quantity=est,
            )
        )
    return OrderPlan(intents, warnings, weights)


def target_quantity(
    weight: float, equity_cents: int, fill_price: float, *, fractional: bool
) -> float:
    """Shares for a target weight: ``floor(target value / fill price)``.

    Rounding is toward zero, so a short target is never oversized either.
    """
    if weight == 0 or fill_price <= 0 or not math.isfinite(fill_price):
        return 0.0
    shares = _clean(weight * (equity_cents / 100) / fill_price)
    return shares if fractional else float(math.trunc(shares))
