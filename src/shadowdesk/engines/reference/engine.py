"""The reference engine: a small, readable event loop over sessions.

Each session ``t`` of the run goes through the same steps, in this order:

1. **Corporate actions** (``raw_with_actions`` only): splits change share
   counts, then dividends are credited as cash, both on the ex-date. On the
   ``adjusted`` basis they are already inside the prices.
2. **Open**: orders decided after the previous close fill at the open of ``t``
   (``next_open``), sells before buys.
3. **Accruals**: borrow fees on shorts, interest on cash.
4. **Close**: positions are marked to the close and the ledger is reconciled
   against the portfolio (to the cent; any difference is a bug and stops the run).
5. **Decision**: the strategy sees data up to the close of ``t`` and returns its
   target. Orders are planned from it; with ``same_close`` they fill at once at
   the close, otherwise they wait for the open of ``t + 1``.

Prices: on ``raw_with_actions`` the engine trades and marks at the raw prices
that traded. On ``adjusted`` it uses prices back-adjusted as of the run's last
session (the classic research series); strategies still decide on
point-in-time adjusted prices from their ``DataView``.
"""

from __future__ import annotations

import datetime as dt
import math
from collections import Counter
from dataclasses import dataclass

import numpy as np

from shadowdesk.core.dataview import FloatArray
from shadowdesk.core.execution import VOLATILITY_LOOKBACK, ExecutionConfig
from shadowdesk.core.ledger import Ledger
from shadowdesk.core.money import to_cents
from shadowdesk.core.portfolio import Portfolio, plan_orders, target_quantity
from shadowdesk.core.types import Fill, FillTiming, OrderIntent, Side, TargetPortfolio
from shadowdesk.data.schema import ActionType, PriceBasis
from shadowdesk.engines.base import (
    ActionRecord,
    EngineRequest,
    EquityPoint,
    OrderRecord,
    PositionRecord,
    RunResult,
    RunStoppedError,
    StackPoint,
    TargetRecord,
)
from shadowdesk.strategies.sdk import StrategyState

ENGINE_NAME = "reference"
_NO_DIAGNOSTICS: dict[str, float] = {}


class _Warnings:
    """Collapse repeated warnings ("... (on 37 sessions, first 2015-03-02)")."""

    def __init__(self) -> None:
        self._counts: Counter[str] = Counter()
        self._first: dict[str, str] = {}

    def add(self, message: str, day: dt.date) -> None:
        self._counts[message] += 1
        self._first.setdefault(message, str(day))

    def render(self) -> list[str]:
        out = []
        for message, count in self._counts.items():
            suffix = "" if count == 1 else f" (on {count} sessions, first {self._first[message]})"
            out.append(f"{message}{suffix}" if count > 1 else f"{self._first[message]}: {message}")
        return out


@dataclass(slots=True)
class _Planned:
    intent: OrderIntent
    column: int
    reference: float
    fill_price: float
    quantity: float
    """Signed change in shares."""


class ReferenceEngine:
    name = ENGINE_NAME

    def run(self, request: EngineRequest) -> RunResult:
        return _Run(request).execute()


class _Run:
    def __init__(self, request: EngineRequest) -> None:
        self.req = request
        self.panel = request.panel
        self.cfg: ExecutionConfig = request.execution
        self.raw_basis = request.price_basis is PriceBasis.RAW_WITH_ACTIONS
        n = len(self.panel)
        self.end = n - 1 if request.end_index is None else request.end_index
        if not 0 <= request.start_index <= self.end < n:
            raise ValueError("run window outside the panel")
        if self.raw_basis:
            self.open = self.panel.raw["open"]
            self.close = self.panel.raw["close"]
            self.volume = self.panel.raw["volume"]
        else:
            self.open = self.panel.adjusted_as_of("open", self.end)
            self.close = self.panel.adjusted_as_of("close", self.end)
            self.volume = self.panel.adjusted_as_of("volume", self.end)
        self.symbols = self.panel.symbols
        self.column = {s: j for j, s in enumerate(self.symbols)}
        self.last_close: FloatArray = np.full(len(self.symbols), np.nan)
        start_day = self.panel.sessions[request.start_index]
        self.ledger = Ledger()
        self.portfolio = Portfolio(request.initial_capital_cents, start_day, self.ledger)
        self.can_short = request.strategy.meta.can_short
        self.warnings = _Warnings()
        self.fills: list[Fill] = []
        self.orders: list[OrderRecord] = []
        self.targets: list[TargetRecord] = []
        self.positions: list[PositionRecord] = []
        self.actions: list[ActionRecord] = []
        self.equity: list[EquityPoint] = []
        self.stack: list[StackPoint] = []
        self.stale: set[str] = set()

    # ------------------------------------------------------------------ loop

    def execute(self) -> RunResult:
        req = self.req
        state: StrategyState = req.strategy.init_state(req.params)
        pending: list[OrderIntent] = []
        total = self.end - req.start_index + 1
        step = max(1, total // 50)
        for k, i in enumerate(range(req.start_index, self.end + 1)):
            if req.should_stop is not None and req.should_stop():
                raise RunStoppedError
            day = self.panel.sessions[i]
            if self.raw_basis:
                self._corporate_actions(i)
            if pending:
                self._execute(pending, i, self.open[i], "open")
                pending = []
            self._update_closes(i)
            prices = self._held_prices()
            self.portfolio.accrue_borrow(day, prices, self.cfg.daily_borrow_rate())
            self.portfolio.accrue_interest(day, self.cfg.daily_cash_rate())
            self.portfolio.accrue_margin(day, self.cfg.daily_margin_rate())
            values = self.portfolio.mark_to_market(day, prices)
            equity = self.portfolio.reconcile(values)

            target = req.strategy.on_session_close(self.panel.view(i), state, req.params)
            if target.trace:
                self.stack.append(StackPoint(day, target.trace))
            intents = self._plan(target, equity, values, i)
            if intents and self.cfg.fill_timing is FillTiming.SAME_CLOSE:
                self._execute(intents, i, self.close[i], "close")
                prices = self._held_prices()
                values = self.portfolio.mark_to_market(day, prices)
                equity = self.portfolio.reconcile(values)
            else:
                pending = intents
            self._record(i, equity, prices, values)
            if req.on_progress is not None and (k % step == 0 or i == self.end):
                req.on_progress((k + 1) / total, str(day))

        for intent in pending:
            self.orders.append(
                OrderRecord(intent, "pending", 0.0, None, "decided on the last session of the run")
            )
        return RunResult(
            engine=ENGINE_NAME,
            sessions=list(self.panel.sessions[req.start_index : self.end + 1]),
            equity=self.equity,
            fills=self.fills,
            orders=self.orders,
            targets=self.targets,
            positions=self.positions,
            actions=self.actions,
            ledger=self.ledger,
            warnings=self.warnings.render(),
            stack=self.stack,
        )

    # ------------------------------------------------------------- prices

    def _update_closes(self, i: int) -> None:
        row = self.close[i]
        finite = np.isfinite(row)
        self.last_close[finite] = row[finite]

    def _held_prices(self) -> dict[str, float]:
        """Close used to mark each held symbol: today's, else the last known (with a warning)."""
        prices: dict[str, float] = {}
        for symbol in self.portfolio.positions:
            price = float(self.last_close[self.column[symbol]])
            if not math.isfinite(price):
                raise RuntimeError(f"{symbol} is held but has never had a close price")
            prices[symbol] = price
        return prices

    # ------------------------------------------------------- corporate actions

    def _corporate_actions(self, i: int) -> None:
        day = self.panel.sessions[i]
        events = sorted(
            self.panel.events.get(i, ()), key=lambda e: e.event.kind != ActionType.SPLIT
        )
        for pe in events:
            j = self.column[pe.symbol]
            ev = pe.event
            if ev.kind == ActionType.SPLIT.value:
                self.last_close[j] /= ev.value  # yesterday's close in post-split terms
            held = self.portfolio.quantity(pe.symbol)
            if held == 0:
                continue
            if ev.kind == ActionType.SPLIT.value:
                reference = float(self.open[i, j])
                if not math.isfinite(reference):
                    reference = float(self.last_close[j])
                new_qty, cash = self.portfolio.split(
                    day, pe.symbol, ev.value, reference, fractional=self.cfg.fractional_shares
                )
                detail = f"split {ev.value:g}:1, {held:g} -> {new_qty:g} shares"
                if cash:
                    detail += f", cash in lieu {cash / 100:.2f}"
                self.actions.append(ActionRecord(day, pe.symbol, ev.kind, ev.value, detail, cash))
            elif ev.kind == ActionType.DIVIDEND.value:
                cash = self.portfolio.dividend(day, pe.symbol, ev.value)
                detail = f"dividend {ev.value:g}/share on {held:g} shares"
                self.actions.append(ActionRecord(day, pe.symbol, ev.kind, ev.value, detail, cash))

    # ------------------------------------------------------------- decisions

    def _plan(
        self, target: TargetPortfolio, equity: int, values: dict[str, int], i: int
    ) -> list[OrderIntent]:
        day = self.panel.sessions[i]
        unknown = sorted(set(target.weights) - set(self.column))
        if unknown:
            raise ValueError(f"strategy targeted symbols outside the run: {', '.join(unknown)}")
        if target.as_of != day:
            raise ValueError(f"target dated {target.as_of}, expected {day}")
        if target.rebalance:
            for symbol in sorted(set(target.weights) | set(target.reasons)):
                self.targets.append(
                    TargetRecord(
                        as_of=day,
                        symbol=symbol,
                        weight=target.weights.get(symbol, 0.0),
                        reason=target.reasons.get(symbol, ""),
                        diagnostics=target.diagnostics.get(symbol, _NO_DIAGNOSTICS),
                    )
                )
        prices = {s: float(self.last_close[j]) for s, j in self.column.items()}
        plan = plan_orders(
            target,
            current_weights=self.portfolio.weights(values, equity),
            quantities=self.portfolio.holdings(),
            prices=prices,
            equity_cents=equity,
            config=self.cfg,
            can_short=self.can_short,
        )
        for message in plan.warnings:
            self.warnings.add(message, day)
        return plan.intents

    # ------------------------------------------------------------- execution

    def _execute(
        self, intents: list[OrderIntent], i: int, reference_row: FloatArray, at: str
    ) -> None:
        day = self.panel.sessions[i]
        marks = {
            s: (
                float(reference_row[self.column[s]])
                if math.isfinite(reference_row[self.column[s]])
                else p
            )
            for s, p in self._held_prices().items()
        }
        equity = self.portfolio.equity(marks)
        planned: list[_Planned] = []
        for intent in intents:
            j = self.column[intent.symbol]
            reference = float(reference_row[j])
            if not math.isfinite(reference) or reference <= 0:
                self._skip(intent, day, f"no {at} price on {day}")
                continue
            held = self.portfolio.quantity(intent.symbol)
            estimate = (
                -held
                if intent.target_weight == 0
                else target_quantity(
                    intent.target_weight, equity, reference, fractional=self.cfg.fractional_shares
                )
                - held
            )
            slip = self.cfg.slippage_bps(*self._impact_inputs(i, j, estimate))
            fill_price = self.cfg.fill_price(reference, intent.side, slip)
            if intent.target_weight == 0:
                change = -held
            else:
                change = (
                    target_quantity(
                        intent.target_weight,
                        equity,
                        fill_price,
                        fractional=self.cfg.fractional_shares,
                    )
                    - held
                )
            if change == 0 or (change > 0) != (intent.side is Side.BUY):
                self._skip(intent, day, "no trade after rounding to whole shares")
                continue
            planned.append(_Planned(intent, j, reference, fill_price, change))

        sells = [p for p in planned if p.quantity < 0]
        buys = [p for p in planned if p.quantity > 0]
        for p in sells:
            self._fill(p, day)
        self._fit_buys_to_cash(buys, day, equity)
        for p in buys:
            if p.quantity > 0:
                self._fill(p, day)

    def _impact_inputs(self, i: int, j: int, quantity: float) -> tuple[float, float]:
        """Daily volatility and participation for the impact model, from sessions before ``i``."""
        if self.cfg.impact_k == 0:
            return math.nan, math.nan
        lo = max(0, i - VOLATILITY_LOOKBACK - 1)
        closes = self.close[lo:i, j]
        volumes = self.volume[lo + 1 : i, j]
        returns = closes[1:] / closes[:-1] - 1.0
        returns = returns[np.isfinite(returns)]
        volumes = volumes[np.isfinite(volumes)]
        if len(returns) < 2 or len(volumes) == 0 or volumes.mean() <= 0:
            return math.nan, math.nan
        return float(returns.std(ddof=1)), abs(quantity) / float(volumes.mean())

    def _cost(self, p: _Planned) -> int:
        notional = abs(p.quantity) * p.fill_price
        return to_cents(notional) + self.cfg.commission_cents(notional)

    def _fit_buys_to_cash(self, buys: list[_Planned], day: dt.date, equity: int) -> None:
        """Insufficient buying power scales every buy down pro rata, with a warning.

        Buying power is the cash, plus a margin loan of up to ``gross_cap - 1`` times
        equity when the run allows leverage (:meth:`ExecutionConfig.buying_power_cents`).

        The rebalance band then applies to the scaled trade: a buy that shrinks
        to less than the band is skipped, like any other trade that small.
        Otherwise drift would trigger a tiny, commission-paying buy every session.
        Buying back a short to a target of zero is an exit and is never skipped.
        """
        cash = self.cfg.buying_power_cents(self.portfolio.cash, equity)
        need = sum(self._cost(p) for p in buys)
        if not buys or need <= cash:
            return
        wanted = {id(p): p.quantity for p in buys}
        scale = max(cash, 0) / need
        for _ in range(200):
            for p in buys:
                q = wanted[id(p)] * scale
                p.quantity = round(q, 9) if self.cfg.fractional_shares else float(math.floor(q))
            if sum(self._cost(p) for p in buys) <= cash:
                break
            scale *= 0.995
        else:
            for p in buys:
                p.quantity = 0.0
        self.warnings.add("Not enough cash for all buys: buys scaled down pro rata", day)
        for p in buys:
            change = p.quantity * p.fill_price / (equity / 100) if equity > 0 else 0.0
            if p.intent.target_weight != 0 and change < self.cfg.rebalance_band:
                p.quantity = 0.0
                self._skip(p.intent, day, "below the rebalance band after scaling to the cash")
            elif p.quantity <= 0:
                self._skip(p.intent, day, "no cash left for this buy")

    def _fill(self, p: _Planned, day: dt.date) -> None:
        side = Side.BUY if p.quantity > 0 else Side.SELL
        notional = abs(p.quantity) * p.fill_price
        commission = self.cfg.commission_cents(notional)
        memo = (
            f"{side.value.capitalize()} {abs(p.quantity):g} {p.intent.symbol} @ {p.fill_price:.4f} "
            f"(ref {p.reference:.4f}): {p.intent.reason}"
        )
        result = self.portfolio.trade(
            day, p.intent.symbol, p.quantity, p.reference, p.fill_price, commission, memo
        )
        fill = Fill(
            session=day,
            symbol=p.intent.symbol,
            side=side,
            quantity=abs(p.quantity),
            reference_price=p.reference,
            fill_price=p.fill_price,
            commission=result.commission / 100,
            slippage_cost=result.slippage / 100,
            reason=p.intent.reason,
            decided_on=p.intent.decided_on,
        )
        self.fills.append(fill)
        self.orders.append(OrderRecord(p.intent, "filled", abs(p.quantity), day))

    def _skip(self, intent: OrderIntent, day: dt.date, note: str) -> None:
        self.orders.append(OrderRecord(intent, "skipped", 0.0, day, note))
        if "rounding" not in note and "band" not in note:
            self.warnings.add(f"{intent.symbol}: order skipped, {note.split(' on ')[0]}", day)

    # ------------------------------------------------------------- records

    def _record(
        self, i: int, equity: int, prices: dict[str, float], values: dict[str, int]
    ) -> None:
        day = self.panel.sessions[i]
        gross, net = self.portfolio.exposure(values, equity)
        self.equity.append(EquityPoint(day, equity, self.portfolio.cash, gross, net))
        for symbol, position in sorted(self.portfolio.positions.items()):
            price = prices[symbol]
            if (
                not math.isfinite(float(self.close[i, self.column[symbol]]))
                and symbol not in self.stale
            ):
                self.stale.add(symbol)
                self.warnings.add(f"{symbol}: no close, marked at the last known price", day)
            value = values[symbol]
            self.positions.append(
                PositionRecord(
                    day, symbol, position.quantity, price, value, value / equity if equity else 0.0
                )
            )
