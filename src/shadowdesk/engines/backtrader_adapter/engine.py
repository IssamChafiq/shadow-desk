"""Runs a strategy with Backtrader's broker holding the cash and positions.

Decisions, sizing and cost formulas come from
:class:`~shadowdesk.engines.desk.DeskSession`; Backtrader executes the orders and
keeps its own account, which the desk reconciles after every session.

Each session is fed as two bars, the open (09:30) and the close (16:00), with
open = high = low = close. An order placed in ``next_open`` then fills on the same
bar, so it can be sized on the very price it trades at, for both fill timings.
"""

from __future__ import annotations

import datetime as dt
import warnings
from typing import Any

import numpy as np
import pandas as pd

from shadowdesk.core.execution import ExecutionConfig
from shadowdesk.engines.base import EngineRequest, RunResult
from shadowdesk.engines.desk import DeskSession, EngineMismatchError
from shadowdesk.engines.reference.stepper import PlannedTrade

with warnings.catch_warnings():
    # Backtrader 1.9.78.123 has invalid escape sequences in its docstrings, which
    # Python reports when it first compiles the library.
    warnings.simplefilter("ignore", SyntaxWarning)
    import backtrader as bt

ENGINE_NAME = "backtrader"

OPEN_TIME = dt.time(9, 30)
CLOSE_TIME = dt.time(16, 0)

#: Extra cash lent to the Backtrader account, as a multiple of the starting capital.
#: Its broker refuses any order that takes cash below zero, while a margin run may
#: borrow. The loan is taken off every cash reading, and our own sizing enforces
#: the real buying power.
CREDIT_MULTIPLE = 9

#: Price of the bars before a symbol's first real one; the desk never trades them.
_NOT_LISTED_PRICE = 1.0


class _Commission(bt.CommInfoBase):
    """The commission of one order, applied as a rate on its notional.

    Backtrader charges the closing and the opening part of an order that crosses
    zero separately, which would apply the minimum fee twice. The broker sets
    ``rate`` from the whole order just before executing it.
    """

    params = (("stocklike", True), ("commtype", bt.CommInfoBase.COMM_PERC), ("percabs", True))
    rate = 0.0

    def _getcommission(self, size: float, price: float, pseudoexec: bool) -> float:
        return self.rate * abs(size) * price


class _Broker(bt.brokers.BackBroker):
    """Backtrader's broker, filling market orders at the price the desk's costs give."""

    def __init__(self, execution: ExecutionConfig, capital_cents: int) -> None:
        super().__init__()
        self._execution = execution
        self._credit = CREDIT_MULTIPLE * capital_cents / 100
        self.set_coo(True)
        self.set_checksubmit(False)
        self.setcash(capital_cents / 100 + self._credit)
        self.addcommissioninfo(_Commission())

    def own_cash_cents(self) -> int:
        """Cash without the credit line, including money posted but not yet taken in."""
        # ``add_cash`` only queues: the broker adds it to ``cash`` when it next runs.
        cents: int = round((self.cash + sum(self._cash_addition) - self._credit) * 100)
        return cents

    def post(self, cents: int) -> None:
        """Pay fees, interest or a settlement into (or out of) the account."""
        if cents:
            self.add_cash(cents / 100)

    def _try_exec_market(self, order: Any, popen: float, phigh: float, plow: float) -> None:
        """Fill at the bar's price moved against us by the planned slippage."""
        slip = order.info.planned.slippage_bps / 1e4
        price = popen * (1 + slip if order.isbuy() else 1 - slip)
        notional = abs(order.executed.remsize) * price
        commission = self._execution.commission_cents(notional)
        self.getcommissioninfo(order.data).rate = commission / 100 / notional
        self._execute(order, ago=0, price=price)


class _Account:
    """The Backtrader account as the desk reads it."""

    def __init__(self, broker: _Broker) -> None:
        self._broker = broker
        self.feeds: dict[str, Any] = {}

    def cash_cents(self) -> int:
        return self._broker.own_cash_cents()

    def holdings(self) -> dict[str, float]:
        sizes = {s: float(self._broker.getposition(d).size) for s, d in self.feeds.items()}
        return {symbol: size for symbol, size in sizes.items() if size}


class _DeskStrategy(bt.Strategy):
    """Places the desk's trades and reports the broker's fills back to it."""

    def __init__(self, desk: DeskSession) -> None:
        self._desk = desk
        self._session = desk.sessions.start

    def next_open(self) -> None:
        # len(self) still counts the previous bar here; the data has moved on.
        bar = len(self.datas[0]) - 1
        self._session = self._desk.sessions.start + bar // 2
        if bar % 2 == 0:
            self._place(self._desk.open_trades(self._session))
        else:
            self.broker.post(self._desk.accrue(self._session))
            self._place(self._desk.close_trades(self._session))

    # Backtrader calls these instead of next_open on its first bars.
    def prenext_open(self) -> None:
        self.next_open()

    def nextstart_open(self) -> None:
        self.next_open()

    def next(self) -> None:
        """After the bar's fills: the session ends with its close bar."""
        if (len(self.datas[0]) - 1) % 2 == 1:
            self.broker.post(self._desk.settle(self._session))

    def notify_order(self, order: Any) -> None:
        if order.status == order.Completed:
            self._desk.filled(
                order.info.planned,
                self._session,
                quantity=order.executed.size,
                price=order.executed.price,
                commission_cents=round(order.executed.comm * 100),
            )
        elif order.status in (order.Margin, order.Rejected, order.Canceled, order.Expired):
            day = self.datas[0].datetime.date(0)
            raise EngineMismatchError(
                f"{day}: Backtrader did not execute the order for "
                f"{order.info.planned.intent.symbol} ({order.getstatusname()})"
            )

    def _place(self, trades: list[PlannedTrade]) -> None:
        for trade in trades:
            submit = self.buy if trade.quantity > 0 else self.sell
            submit(
                data=self.getdatabyname(trade.intent.symbol),
                size=abs(trade.quantity),
                planned=trade,
            )


class BacktraderEngine:
    """Adjusted prices and whole shares only (see :class:`DeskSession`)."""

    name = ENGINE_NAME

    def run(self, request: EngineRequest) -> RunResult:
        broker = _Broker(request.execution, request.initial_capital_cents)
        account = _Account(broker)
        desk = DeskSession(request, ENGINE_NAME, account)

        cerebro = bt.Cerebro(stdstats=False, cheat_on_open=True)
        cerebro.setbroker(broker)
        for symbol, bars in zip(desk.symbols, _bars(request, desk), strict=True):
            feed = bt.feeds.PandasData(dataname=bars, timeframe=bt.TimeFrame.Minutes)
            account.feeds[symbol] = cerebro.adddata(feed, name=symbol)
        cerebro.addstrategy(_DeskStrategy, desk=desk)
        cerebro.run()
        return desk.result()


def _bars(request: EngineRequest, desk: DeskSession) -> list[pd.DataFrame]:
    """One frame per symbol: an open bar and a close bar for every session of the run."""
    window = slice(desk.sessions.start, desk.sessions.stop)
    index = pd.DatetimeIndex(
        [
            dt.datetime.combine(day, time)
            for day in request.panel.sessions[window]
            for time in (OPEN_TIME, CLOSE_TIME)
        ]
    )
    prices = np.stack([desk.open_prices[window], desk.close_prices[window]], axis=1)
    prices = np.where(np.isfinite(prices), prices, _NOT_LISTED_PRICE)
    frames = []
    for j in range(len(desk.symbols)):
        price = prices[:, :, j].ravel()
        columns = {name: price for name in ("open", "high", "low", "close")}
        frames.append(pd.DataFrame({**columns, "volume": 0.0}, index=index))
    return frames
