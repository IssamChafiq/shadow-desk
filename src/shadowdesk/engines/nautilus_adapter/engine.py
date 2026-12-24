"""Runs a strategy with a simulated NautilusTrader exchange holding the account.

Decisions, sizing and cost formulas come from
:class:`~shadowdesk.engines.desk.DeskSession`; NautilusTrader executes the orders
and keeps its own account, which the desk reconciles after every session.

Each session is fed as quote ticks with bid = ask: one per symbol at the open and
at the close, then a single tick to settle the day. The desk acts on the last tick
of each batch, when every symbol has its price, so an order can be sized on the
very price it trades at, for both fill timings.

Every instrument is quoted in USD, which here is only a unit of account: as in the
reference engine, a run has no currency conversion.

Only the backtest side of the library is imported: nothing here can reach a live
venue (a test reads the source tree to keep it so).
"""

from __future__ import annotations

import datetime as dt
import itertools
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal

import numpy as np
from nautilus_trader.backtest.config import BacktestEngineConfig, SimulationModuleConfig
from nautilus_trader.backtest.engine import BacktestEngine
from nautilus_trader.backtest.models import FeeModel, FillModel
from nautilus_trader.backtest.modules import SimulationModule
from nautilus_trader.common.config import LoggingConfig
from nautilus_trader.model.book import OrderBook
from nautilus_trader.model.currencies import USD
from nautilus_trader.model.data import BookOrder, QuoteTick
from nautilus_trader.model.enums import AccountType, BookType, OmsType, OrderSide
from nautilus_trader.model.identifiers import InstrumentId, Symbol, Venue
from nautilus_trader.model.instruments import Equity
from nautilus_trader.model.objects import Money, Price, Quantity
from nautilus_trader.risk.config import RiskEngineConfig
from nautilus_trader.trading.strategy import Strategy

from shadowdesk.core.execution import ExecutionConfig
from shadowdesk.engines.base import EngineRequest, RunResult
from shadowdesk.engines.desk import DeskSession, EngineMismatchError
from shadowdesk.engines.reference.stepper import PlannedTrade

ENGINE_NAME = "nautilus"

#: Times of the three events of a session. They only order the events (read as UTC).
OPEN_TIME = dt.time(9, 30)
CLOSE_TIME = dt.time(16, 0)
SETTLE_TIME = dt.time(16, 1)

Phase = Literal["open", "close", "settle"]

#: Decimals of every price, the most the library's standard build holds.
_PRICE_PRECISION = 9

#: Leverage of a margin account. High enough never to bind: our own sizing
#: enforces the real buying power.
_MARGIN_LEVERAGE = Decimal(1000)

#: Size quoted on every tick and offered to every order: all orders fill in full.
_DEPTH = 10**9

#: Price of the tick that stands in for a session before every symbol's first bar.
_NOT_LISTED_PRICE = 1.0

#: The library keeps per-venue settings in a process-wide table, so every run in a
#: process needs a venue name of its own.
_venue_numbers = itertools.count()


class _Commission(FeeModel):
    """The commission the run's execution settings give for a whole order."""

    def __init__(self, execution: ExecutionConfig) -> None:
        super().__init__()
        self._execution = execution

    def get_commission(self, order: Any, fill_qty: Any, fill_px: Any, instrument: Any) -> Any:
        cents = self._execution.commission_cents(float(fill_qty) * float(fill_px))
        return Money(cents / 100, USD)


class _Slippage(FillModel):
    """Offers each order one price level: the market moved against it by the planned slippage."""

    def __init__(self) -> None:
        super().__init__()
        #: The desk's trade behind each submitted order, by client order id.
        self.planned: dict[Any, PlannedTrade] = {}

    def get_orderbook_for_fill_simulation(
        self, instrument: Any, order: Any, best_bid: Any, best_ask: Any
    ) -> Any:
        slip = self.planned[order.client_order_id].slippage_bps / 1e4
        buying = order.side == OrderSide.BUY
        price = float(best_ask) * (1 + slip if buying else 1 - slip)
        book = OrderBook(instrument.id, BookType.L2_MBP)
        level = BookOrder(
            OrderSide.SELL if buying else OrderSide.BUY,
            Price(price, _PRICE_PRECISION),
            Quantity.from_int(_DEPTH),
            1,
        )
        book.add(level, 0, 0)
        return book


class _CashPosting(SimulationModule):
    """The way into the simulated exchange's account for fees, interest and settlements."""

    def post(self, cents: int) -> None:
        if cents:
            self.exchange.adjust_account(Money(cents / 100, USD))

    def process(self, ts_now: int) -> None:
        pass

    def log_diagnostics(self, logger: Any) -> None:
        pass

    def reset(self) -> None:
        pass


class _Account:
    """The Nautilus account as the desk reads it."""

    margin = False
    """Whether the venue holds a margin account, and not a cash account."""

    def __init__(self, cache: Any, venue: Any) -> None:
        self._cache = cache
        self._venue = venue

    def cash_cents(self) -> int:
        cash = self._cache.account_for_venue(self._venue).balance_total(USD).as_double()
        if self.margin:
            # A margin account does not move cash by the notional of a trade, only
            # by fees and realised profit: take the open positions' cost off.
            cash -= sum(p.signed_qty * p.avg_px_open for p in self._cache.positions_open())
        cents: int = round(cash * 100)
        return cents

    def holdings(self) -> dict[str, float]:
        return {
            str(p.instrument_id.symbol): float(p.signed_qty) for p in self._cache.positions_open()
        }


@dataclass(frozen=True)
class _Feed:
    """The ticks of a run, and the ones on which the desk acts."""

    ticks: list[Any]
    actions: dict[tuple[int, Any], tuple[Phase, int]]
    """``(timestamp, instrument id)`` of a batch's last tick: its phase and session."""


class _DeskStrategy(Strategy):
    """Places the desk's trades and reports the exchange's fills back to it."""

    def __init__(
        self,
        desk: DeskSession,
        feed: _Feed,
        instruments: dict[str, Any],
        slippage: _Slippage,
        posting: _CashPosting,
    ) -> None:
        super().__init__()
        self._desk = desk
        self._feed = feed
        self._instruments = instruments
        self._slippage = slippage
        self._posting = posting
        self._session = desk.sessions.start

    def on_start(self) -> None:
        for instrument in self._instruments.values():
            self.subscribe_quote_ticks(instrument.id)

    def on_quote_tick(self, tick: Any) -> None:
        action = self._feed.actions.get((tick.ts_event, tick.instrument_id))
        if action is None:
            return
        phase, self._session = action
        if phase == "open":
            self._place(self._desk.open_trades(self._session))
        elif phase == "close":
            self._posting.post(self._desk.accrue(self._session))
            self._place(self._desk.close_trades(self._session))
        else:
            self._posting.post(self._desk.settle(self._session))

    def on_order_filled(self, event: Any) -> None:
        quantity = event.last_qty.as_double()
        self._desk.filled(
            self._slippage.planned[event.client_order_id],
            self._session,
            quantity=quantity if event.order_side == OrderSide.BUY else -quantity,
            price=event.last_px.as_double(),
            commission_cents=round(event.commission.as_double() * 100),
        )

    def on_order_denied(self, event: Any) -> None:
        self._refused(event)

    def on_order_rejected(self, event: Any) -> None:
        self._refused(event)

    def _refused(self, event: Any) -> None:
        day = dt.datetime.fromtimestamp(event.ts_event / 1e9, tz=dt.UTC).date()
        trade = self._slippage.planned[event.client_order_id]
        raise EngineMismatchError(
            f"{day}: NautilusTrader did not execute the order for "
            f"{trade.intent.symbol} ({event.reason})"
        )

    def _place(self, trades: list[PlannedTrade]) -> None:
        for trade in trades:
            order = self.order_factory.market(
                self._instruments[trade.intent.symbol].id,
                OrderSide.BUY if trade.quantity > 0 else OrderSide.SELL,
                Quantity.from_int(int(abs(trade.quantity))),
            )
            self._slippage.planned[order.client_order_id] = trade
            self.submit_order(order)


class NautilusEngine:
    """Adjusted prices and whole shares only (see :class:`DeskSession`).

    A run that may sell short uses a margin account, any other a cash account that
    may borrow (a cash account refuses short sales).
    """

    name = ENGINE_NAME

    def run(self, request: EngineRequest) -> RunResult:
        venue = Venue(f"SIM{next(_venue_numbers)}")
        engine = BacktestEngine(
            BacktestEngineConfig(
                logging=LoggingConfig(bypass_logging=True),
                # Our sizing is the control: the library's checks would be a second one.
                risk_engine=RiskEngineConfig(bypass=True),
            )
        )
        try:
            return self._run(request, engine, venue)
        finally:
            engine.dispose()

    def _run(self, request: EngineRequest, engine: Any, venue: Any) -> RunResult:
        account = _Account(engine.cache, venue)
        desk = DeskSession(request, ENGINE_NAME, account)
        # The desk reads the account only once the run is on: set its kind first.
        margin = account.margin = desk.can_short

        slippage = _Slippage()
        posting = _CashPosting(SimulationModuleConfig())
        engine.add_venue(
            venue,
            OmsType.NETTING,
            AccountType.MARGIN if margin else AccountType.CASH,
            [Money(request.initial_capital_cents / 100, USD)],
            base_currency=USD,
            default_leverage=_MARGIN_LEVERAGE if margin else None,
            fee_model=_Commission(request.execution),
            fill_model=slippage,
            modules=[posting],
            allow_cash_borrowing=not margin,
        )
        instruments = {symbol: _instrument(symbol, venue) for symbol in desk.symbols}
        for instrument in instruments.values():
            engine.add_instrument(instrument)
        feed = _feed(request, desk, instruments)
        engine.add_data(feed.ticks)
        engine.add_strategy(_DeskStrategy(desk, feed, instruments, slippage, posting))
        engine.run()
        return desk.result()


def _instrument(symbol: str, venue: Any) -> Any:
    return Equity(
        instrument_id=InstrumentId(Symbol(symbol), venue),
        raw_symbol=Symbol(symbol),
        currency=USD,
        price_precision=_PRICE_PRECISION,
        price_increment=Price(10**-_PRICE_PRECISION, _PRICE_PRECISION),
        lot_size=Quantity.from_int(1),
        ts_event=0,
        ts_init=0,
    )


def _feed(request: EngineRequest, desk: DeskSession, instruments: dict[str, Any]) -> _Feed:
    """Open, close and settlement ticks of every session, in time order."""
    ids = [instruments[symbol].id for symbol in desk.symbols]
    depth = Quantity.from_int(_DEPTH)
    ticks: list[Any] = []
    actions: dict[tuple[int, Any], tuple[Phase, int]] = {}
    for i in desk.sessions:
        day = request.panel.sessions[i]
        batches: tuple[tuple[Phase, dt.time, Any], ...] = (
            ("open", OPEN_TIME, desk.open_prices[i]),
            ("close", CLOSE_TIME, desk.close_prices[i]),
            ("settle", SETTLE_TIME, desk.close_prices[i]),
        )
        for phase, time, row in batches:
            ts = int(dt.datetime.combine(day, time, tzinfo=dt.UTC).timestamp()) * 10**9
            # A symbol gets no tick before its first bar. Every session needs one
            # tick per batch, though, even before any symbol is listed.
            priced = [(int(j), float(row[j])) for j in np.flatnonzero(np.isfinite(row))]
            priced = priced or [(0, _NOT_LISTED_PRICE)]
            if phase == "settle":
                priced = priced[-1:]
            for j, value in priced:
                price = Price(value, _PRICE_PRECISION)
                ticks.append(QuoteTick(ids[j], price, price, depth, depth, ts, ts))
            actions[ts, ids[priced[-1][0]]] = (phase, i)
    return _Feed(ticks, actions)
