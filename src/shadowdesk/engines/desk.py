"""The engine-neutral half of an adapter to an outside backtesting engine.

An outside engine (Backtrader, NautilusTrader) owns order execution, cash and
positions. The decisions (strategy, order planning, sizing, cost formulas) and
the books are shared with the reference engine through its
:class:`~shadowdesk.engines.reference.stepper.Stepper`. :class:`DeskSession` sits
between the two: it tells the engine what to trade, sized on the *engine's* cash
and holdings, mirrors the engine's fills into our ledger, and reconciles the two
accounts after every session, as a back office does with a broker statement.

For each index in :attr:`DeskSession.sessions` an adapter calls, in this order:

1. :meth:`DeskSession.open_trades`, then places them at the open and reports each
   fill with :meth:`DeskSession.filled`;
2. :meth:`DeskSession.accrue`, and posts the returned cents to the engine's cash;
3. :meth:`DeskSession.close_trades`, then fills those at the close
   (``same_close`` only);
4. :meth:`DeskSession.settle`, and posts the returned cents to the engine's cash.

:meth:`DeskSession.result` then gives the run. Money posted in steps 2 and 4 must
show in :meth:`EngineAccount.cash_cents` at once, even if the engine applies it
later: orders are sized on that figure.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import numpy as np

from shadowdesk.core.dataview import FloatArray
from shadowdesk.core.portfolio import QUANTITY_EPSILON
from shadowdesk.core.types import FillTiming
from shadowdesk.data.schema import PriceBasis
from shadowdesk.engines.base import EngineRequest, RunResult, RunStoppedError
from shadowdesk.engines.collect import RunCollector
from shadowdesk.engines.reference.stepper import AccountView, PlannedTrade, SizedTrades, Stepper


class EngineMismatchError(RuntimeError):
    """The engine's account or fills do not match what the desk planned and booked."""


class EngineAccount(Protocol):
    """What the desk reads from the engine's own account."""

    def cash_cents(self) -> int: ...

    def holdings(self) -> dict[str, float]:
        """Signed shares by symbol; zero positions are left out."""
        ...


@dataclass(frozen=True, slots=True)
class _Execution:
    """One fill as the engine reported it."""

    quantity: float
    price: float
    commission_cents: int


class DeskSession:
    """Drives one run of an outside engine, session by session."""

    symbols: tuple[str, ...]
    sessions: range
    """Panel indices of the run window."""
    open_prices: FloatArray
    """``[session, symbol]`` by panel index; a missing open is the previous close
    (NaN before a symbol's first bar). Nothing is ever traded at a filled-in price:
    the desk only plans trades in symbols that have a bar."""
    close_prices: FloatArray
    """Forward-filled closes by panel index; NaN only before a symbol's first bar."""
    can_short: bool
    """Whether the engine's account must allow short positions."""
    settled_cents: int
    """Sum of the absolute cash settlements posted to the engine so far."""

    def __init__(self, request: EngineRequest, engine: str, account: EngineAccount) -> None:
        if request.price_basis is PriceBasis.RAW_WITH_ACTIONS:
            raise ValueError(
                f"the {engine} engine runs on adjusted prices only: it applies no splits "
                "or dividends to a held position"
            )
        if request.execution.fractional_shares:
            raise ValueError(f"the {engine} engine trades whole shares only")
        stepper = Stepper(request)
        stepper.begin()
        self._stepper = stepper
        self._request = request
        self._engine = engine
        self._account = account
        self._collector = RunCollector()

        self.symbols = stepper.symbols
        self.sessions = range(request.start_index, stepper.end + 1)
        self.can_short = request.execution.allow_short and stepper.can_short
        self.settled_cents = 0
        self.close_prices = _forward_fill(stepper.close)
        previous = np.vstack([np.full((1, len(self.symbols)), np.nan), self.close_prices[:-1]])
        self.open_prices = np.where(np.isfinite(stepper.open), stepper.open, previous)

        # the batch of trades waiting for fills, and what happened so far this session
        self._batch: SizedTrades | None = None
        self._executions: dict[int, _Execution] = {}
        self._unfilled: list[PlannedTrade] = []
        self._fill_count = 0
        self._current: int | None = None

    # ------------------------------------------------------------- the session

    def open_trades(self, i: int) -> list[PlannedTrade]:
        """Start session ``i``; the orders of the previous close, sized for its open."""
        req = self._request
        if req.should_stop is not None and req.should_stop():
            raise RunStoppedError
        self._stepper.start_session(i)
        self._current = i
        self._unfilled = []
        self._fill_count = 0
        total = len(self.sessions)
        k = i - self.sessions.start
        if req.on_progress is not None and (k % max(1, total // 50) == 0 or k == total - 1):
            req.on_progress((k + 1) / total, str(req.panel.sessions[i]))
        if not self._stepper.pending:
            return []
        return self._plan_batch(
            self._stepper.size_trades(self._stepper.pending, i, "open", self._view())
        )

    def accrue(self, i: int) -> int:
        """Book the open fills and the day's fees; returns the cents to post to the engine."""
        self._check_session(i)
        self._book_batch(i)
        cents = self._stepper.accrue(i)
        self._stepper.mark(i)
        return cents

    def close_trades(self, i: int) -> list[PlannedTrade]:
        """Let the strategy decide on the close of ``i``; empty unless ``same_close``."""
        self._check_session(i)
        view = self._view()
        intents = self._stepper.decide(i, view)
        if not intents or self._request.execution.fill_timing is not FillTiming.SAME_CLOSE:
            return []
        return self._plan_batch(self._stepper.size_trades(intents, i, "close", view))

    def filled(
        self,
        trade: PlannedTrade,
        i: int,
        *,
        quantity: float,
        price: float,
        commission_cents: int,
    ) -> None:
        """Take in the engine's fill of ``trade``; ``quantity`` is the signed share change.

        The fill is booked when its batch ends, in the planned order (sells
        first), whatever order the engine reports fills in.
        """
        self._check_session(i)
        day = self._stepper.panel.sessions[i]
        symbol = trade.intent.symbol
        if not any(t is trade for t in self._waiting()):
            raise EngineMismatchError(
                f"{day}: unexpected fill of {quantity:g} {symbol} (not planned, or filled twice)"
            )
        if quantity != trade.quantity:
            raise EngineMismatchError(
                f"{day}: the engine filled {quantity:g} {symbol}, planned {trade.quantity:g}"
            )
        self._executions[id(trade)] = _Execution(quantity, price, commission_cents)
        self._fill_count += 1

    def settle(self, i: int) -> int:
        """Reconcile the two accounts and close session ``i``.

        Returns books minus engine in cents, to post to the engine. Both round
        each booking to whole cents in their own way, so their cash may differ by
        a few cents: at most one cent for the accruals plus two per fill. Anything
        larger, a different holding or a planned trade without a fill is a break.
        """
        self._check_session(i)
        self._book_batch(i)
        day = self._stepper.panel.sessions[i]
        if self._unfilled:
            missing = ", ".join(f"{t.quantity:g} {t.intent.symbol}" for t in self._unfilled)
            raise EngineMismatchError(f"{day}: the engine did not fill {missing}")
        books = self._stepper.portfolio
        ours, theirs = books.holdings(), self._account.holdings()
        differing = [
            f"{s}: engine {theirs.get(s, 0.0):g}, books {ours.get(s, 0.0):g}"
            for s in sorted(set(ours) | set(theirs))
            if abs(ours.get(s, 0.0) - theirs.get(s, 0.0)) >= QUANTITY_EPSILON
        ]
        if differing:
            raise EngineMismatchError(f"{day}: holdings differ ({'; '.join(differing)})")
        cash = self._account.cash_cents()
        difference = books.cash - cash
        if abs(difference) > 1 + 2 * self._fill_count:
            raise EngineMismatchError(
                f"{day}: cash differs by {difference} cents after {self._fill_count} fill(s): "
                f"engine {cash}, books {books.cash}"
            )
        self._collector.add(self._stepper.finish_session(i))
        self._current = None
        self.settled_cents += abs(difference)
        return difference

    def result(self) -> RunResult:
        """The finished run, from the books."""
        if self._stepper.session_index != self._stepper.end:
            settled = self._stepper.session_index - self.sessions.start + 1
            raise EngineMismatchError(
                f"the {self._engine} engine settled {settled} of {len(self.sessions)} sessions"
            )
        return self._collector.result(self._engine, self._stepper)

    # ------------------------------------------------------------- internals

    def _view(self) -> AccountView:
        return AccountView(self._account.cash_cents(), self._account.holdings())

    def _check_session(self, i: int) -> None:
        if i != self._current:
            raise ValueError(f"session {i} is not open")

    def _plan_batch(self, sized: SizedTrades) -> list[PlannedTrade]:
        self._batch = sized
        self._executions = {}
        return [*sized.sells, *sized.buys]

    def _waiting(self) -> list[PlannedTrade]:
        """Trades of the current batch that have no fill yet."""
        if self._batch is None:
            return []
        return [t for t in (*self._batch.sells, *self._batch.buys) if id(t) not in self._executions]

    def _book_batch(self, i: int) -> None:
        """Book the batch's fills: sells, then the unfunded buys' record, then buys."""
        batch = self._batch
        if batch is None:
            return
        self._unfilled += self._waiting()
        self._book(batch.sells, i)
        self._stepper.skip_unfunded(batch, i)
        self._book(batch.buys, i)
        self._batch = None

    def _book(self, trades: list[PlannedTrade], i: int) -> None:
        for trade in trades:
            execution = self._executions.get(id(trade))
            if execution is not None:
                self._stepper.book_fill(
                    trade,
                    i,
                    quantity=execution.quantity,
                    fill_price=execution.price,
                    commission_cents=execution.commission_cents,
                )


def _forward_fill(prices: FloatArray) -> FloatArray:
    """Each missing price replaced by the last known one of the same symbol."""
    rows = np.arange(len(prices))[:, None]
    last_known = np.maximum.accumulate(np.where(np.isfinite(prices), rows, 0), axis=0)
    filled: FloatArray = np.take_along_axis(prices, last_known, axis=0)
    return filled
