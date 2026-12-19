"""One session of the reference engine as a pure step over a serialisable snapshot.

A backtest and a paper account must never disagree, so they share one code path:
:meth:`Stepper.advance` runs one session ``t`` in this order:

1. **Corporate actions** (``raw_with_actions`` only): splits change share counts,
   then dividends are credited as cash, both on the ex-date. On ``adjusted`` they
   are already inside the prices.
2. **Open**: orders decided after the previous close fill at the open of ``t``
   (``next_open``), sells before buys.
3. **Accruals**: borrow fees on shorts, interest on cash.
4. **Close**: positions are marked to the close and the ledger is reconciled
   against the portfolio, to the cent.
5. **Decision**: the strategy sees data up to the close of ``t`` through
   ``panel.view(t)``. Orders are planned; ``same_close`` fills them at once,
   otherwise they wait for the open of ``t + 1``.

Why dividends come before fills: whoever holds the share at the start of the
ex-date is entitled to the dividend. An order that fills at the open of the
ex-date trades *after* that moment, so it neither earns the dividend (a buy) nor
owes it (a sale of a long, or the cover of a short). The corporate actions are
therefore applied to the positions held overnight, then the open fills.

State: everything that carries from one session to the next is in
:class:`EngineState` (cash and positions in integer cents and shares, ledger
balances, orders waiting for the open, the strategy's memory, last known closes,
symbols already flagged as stale). It is plain data and survives JSON, so an
account can stop after any close and :meth:`Stepper.step` resumes from the stored
snapshot with exactly the result of an uninterrupted run. A backtest keeps the
live objects and only snapshots when asked, so it pays no serialisation cost.

Prices: on ``raw_with_actions`` the engine trades and marks at the raw prices that
traded and never reads beyond the session being stepped (paper accounts use this
basis). The ``adjusted`` basis is the classic research series, back-adjusted as of
the run's last session (``end_index``): it needs the end of the run by definition,
so it only exists for backtests. Strategies decide on point-in-time adjusted
prices from their ``DataView`` on both bases.
"""

from __future__ import annotations

import datetime as dt
import json
import math
from dataclasses import dataclass
from typing import Any

import numpy as np
from pydantic import BaseModel, ConfigDict, field_validator

from shadowdesk.core.dataview import FloatArray, MarketPanel
from shadowdesk.core.execution import VOLATILITY_LOOKBACK, ExecutionConfig
from shadowdesk.core.ledger import JournalEntry, Ledger
from shadowdesk.core.money import to_cents
from shadowdesk.core.portfolio import (
    Portfolio,
    PortfolioState,
    Position,
    plan_orders,
    target_quantity,
)
from shadowdesk.core.types import Fill, FillTiming, OrderIntent, Side, TargetPortfolio
from shadowdesk.data.schema import ActionType, PriceBasis
from shadowdesk.engines.base import (
    ActionRecord,
    EngineRequest,
    EquityPoint,
    OrderRecord,
    PositionRecord,
    StackPoint,
    TargetRecord,
)
from shadowdesk.strategies.sdk import StrategyState

_NO_DIAGNOSTICS: dict[str, float] = {}
STATE_VERSION = 1


# ------------------------------------------------------------------ the snapshot


class PositionState(BaseModel):
    """One open position: signed shares and cost basis in cents."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    quantity: float
    cost_cents: int


class IntentState(BaseModel):
    """An order decided at a close and waiting for the next open, with its reason."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    decided_on: dt.date
    symbol: str
    side: Side
    target_weight: float
    current_weight: float
    reason: str
    est_quantity: float | None
    """``None`` when the size could not be estimated (no usable price)."""

    @classmethod
    def of(cls, intent: OrderIntent) -> IntentState:
        est = intent.est_quantity
        return cls(
            decided_on=intent.decided_on,
            symbol=intent.symbol,
            side=intent.side,
            target_weight=intent.target_weight,
            current_weight=intent.current_weight,
            reason=intent.reason,
            est_quantity=est if math.isfinite(est) else None,
        )

    def intent(self) -> OrderIntent:
        return OrderIntent(
            decided_on=self.decided_on,
            symbol=self.symbol,
            side=self.side,
            target_weight=self.target_weight,
            current_weight=self.current_weight,
            reason=self.reason,
            est_quantity=math.nan if self.est_quantity is None else self.est_quantity,
        )


class EngineState(BaseModel):
    """The whole account after the close of ``session``: enough to run the next session.

    Money is integer cents; quantities are shares; ``last_close`` is the last known
    close of each symbol in the units of the price basis (``None`` before the first
    bar). ``strategy_state`` is the tagged JSON tree of :meth:`StrategyState.to_json`.
    The ledger's entries are not kept here (they belong to the journal); its
    balances, totals and entry count are, so entry ids stay continuous.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: int = STATE_VERSION
    session_index: int
    """Index of the last session run; ``start_index - 1`` for a fresh account."""
    session: dt.date | None
    """Date of that session (``None`` for a fresh account)."""
    cash_cents: int
    positions: dict[str, PositionState]
    ledger_balances: dict[str, int]
    journal_debits_cents: int
    journal_credits_cents: int
    journal_entries: int
    pending: tuple[IntentState, ...]
    """Orders decided after the last close, to fill at the next open."""
    strategy_state: dict[str, Any]
    last_close: dict[str, float | None]
    stale: tuple[str, ...]

    @field_validator("strategy_state")
    @classmethod
    def _json_safe(cls, value: dict[str, Any]) -> dict[str, Any]:
        try:
            json.dumps(value, allow_nan=False)
        except (TypeError, ValueError) as error:
            raise ValueError(f"strategy state is not JSON-safe: {error}") from error
        return value


@dataclass(frozen=True, slots=True)
class StepRecord:
    """What one session produced: the per-day rows of a backtest, ready to journal."""

    session: dt.date
    equity: EquityPoint | None = None
    """``None`` only for the opening record of an account (no session closed yet)."""
    fills: tuple[Fill, ...] = ()
    orders: tuple[OrderRecord, ...] = ()
    targets: tuple[TargetRecord, ...] = ()
    positions: tuple[PositionRecord, ...] = ()
    actions: tuple[ActionRecord, ...] = ()
    stack: StackPoint | None = None
    warnings: tuple[tuple[str, dt.date], ...] = ()
    ledger_entries: tuple[JournalEntry, ...] = ()


@dataclass(frozen=True, slots=True)
class StepOutcome:
    state: EngineState
    record: StepRecord


@dataclass(slots=True)
class _Planned:
    intent: OrderIntent
    column: int
    reference: float
    fill_price: float
    quantity: float
    """Signed change in shares."""


class Stepper:
    """Runs sessions one at a time, either on live objects or from stored snapshots.

    ``request`` supplies the panel, strategy, parameters, execution model, price
    basis and capital; its window (``start_index`` / ``end_index``) fixes where an
    account starts and, on the adjusted basis, which session prices are adjusted to.
    """

    def __init__(self, request: EngineRequest) -> None:
        self.req = request
        self.panel: MarketPanel = request.panel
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
        self.can_short = request.strategy.meta.can_short
        # live state (see EngineState for the stored form)
        self.last_close: FloatArray = np.full(len(self.symbols), np.nan)
        self.ledger = Ledger()
        self.portfolio = Portfolio.__new__(Portfolio)
        self.strategy_state = StrategyState()
        self.pending: list[OrderIntent] = []
        self.stale: set[str] = set()
        self.session_index = request.start_index - 1
        # per-step buffers
        self._reset_buffers()

    # ----------------------------------------------------------------- lifecycle

    def begin(self) -> StepRecord:
        """Open a fresh account on the first session: post the opening capital.

        Returns the opening record (it holds only the opening journal entry).
        """
        req = self.req
        start_day = self.panel.sessions[req.start_index]
        self.last_close = np.full(len(self.symbols), np.nan)
        self.ledger = Ledger()
        self.portfolio = Portfolio(req.initial_capital_cents, start_day, self.ledger)
        self.strategy_state = req.strategy.init_state(req.params)
        self.pending = []
        self.stale = set()
        self.session_index = req.start_index - 1
        return StepRecord(start_day, ledger_entries=tuple(self.ledger.entries))

    def initial_state(self) -> StepOutcome:
        """A fresh account as a snapshot (before any session has run)."""
        record = self.begin()
        return StepOutcome(self.snapshot(), record)

    def snapshot(self) -> EngineState:
        """The live account as plain data."""
        ledger = self.ledger.to_state()
        portfolio = self.portfolio.to_state()
        day = (
            self.panel.sessions[self.session_index]
            if self.session_index >= self.req.start_index
            else None
        )
        return EngineState(
            session_index=self.session_index,
            session=day,
            cash_cents=portfolio.cash,
            positions={
                s: PositionState(quantity=p.quantity, cost_cents=p.cost)
                for s, p in sorted(portfolio.positions.items())
            },
            ledger_balances=ledger.balances,
            journal_debits_cents=ledger.debits,
            journal_credits_cents=ledger.credits,
            journal_entries=ledger.entry_count,
            pending=tuple(IntentState.of(i) for i in self.pending),
            strategy_state=self.strategy_state.to_json(),
            last_close={
                s: (float(v) if math.isfinite(v) else None)
                for s, v in zip(self.symbols, self.last_close.tolist(), strict=True)
            },
            stale=tuple(sorted(self.stale)),
        )

    def load(self, state: EngineState) -> None:
        """Replace the live account with a stored snapshot."""
        if state.version != STATE_VERSION:
            raise ValueError(f"engine state version {state.version}, expected {STATE_VERSION}")
        if set(state.last_close) != set(self.symbols):
            raise ValueError("engine state was saved for a different set of symbols")
        self.ledger = Ledger.from_balances(
            state.ledger_balances,
            debits=state.journal_debits_cents,
            credits=state.journal_credits_cents,
            entry_count=state.journal_entries,
        )
        self.portfolio = Portfolio.from_state(
            PortfolioState(
                state.cash_cents,
                {s: Position(p.quantity, p.cost_cents) for s, p in state.positions.items()},
            ),
            self.ledger,
        )
        self.strategy_state = StrategyState.from_json(state.strategy_state)
        self.pending = [p.intent() for p in state.pending]
        self.last_close = np.array(
            [
                math.nan if state.last_close[s] is None else state.last_close[s]
                for s in self.symbols
            ],
            dtype=np.float64,
        )
        self.stale = set(state.stale)
        self.session_index = state.session_index

    def step(self, state: EngineState, i: int) -> StepOutcome:
        """Resume from ``state`` and run session ``i``; returns the new state and the rows."""
        self.load(state)
        record = self.advance(i)
        return StepOutcome(self.snapshot(), record)

    # ------------------------------------------------------------------- the session

    def advance(self, i: int) -> StepRecord:
        """Run session ``i`` on the live account (must follow the last session run)."""
        if i != self.session_index + 1:
            raise ValueError(f"session {i} does not follow session {self.session_index}")
        if i > self.end:
            raise ValueError(f"session {i} is after the end of the window ({self.end})")
        req = self.req
        self._reset_buffers()
        entries_before = self.ledger.entry_count
        day = self.panel.sessions[i]
        if self.raw_basis:
            self._corporate_actions(i)
        if self.pending:
            self._execute(self.pending, i, self.open[i], "open")
            self.pending = []
        self._update_closes(i)
        prices = self._held_prices()
        self.portfolio.accrue_borrow(day, prices, self.cfg.daily_borrow_rate())
        self.portfolio.accrue_interest(day, self.cfg.daily_cash_rate())
        self.portfolio.accrue_margin(day, self.cfg.daily_margin_rate())
        values = self.portfolio.mark_to_market(day, prices)
        equity = self.portfolio.reconcile(values)

        stack: StackPoint | None = None
        target = req.strategy.on_session_close(self.panel.view(i), self.strategy_state, req.params)
        if target.trace:
            stack = StackPoint(day, target.trace)
        intents = self._plan(target, equity, values, i)
        if intents and self.cfg.fill_timing is FillTiming.SAME_CLOSE:
            self._execute(intents, i, self.close[i], "close")
            prices = self._held_prices()
            values = self.portfolio.mark_to_market(day, prices)
            equity = self.portfolio.reconcile(values)
        else:
            self.pending = intents
        point = self._record(i, equity, prices, values)
        self.session_index = i
        return StepRecord(
            session=day,
            equity=point,
            fills=tuple(self._fills),
            orders=tuple(self._orders),
            targets=tuple(self._targets),
            positions=tuple(self._positions),
            actions=tuple(self._actions),
            stack=stack,
            warnings=tuple(self._warnings),
            ledger_entries=tuple(self.ledger.entries_since(entries_before)),
        )

    def _reset_buffers(self) -> None:
        self._fills: list[Fill] = []
        self._orders: list[OrderRecord] = []
        self._targets: list[TargetRecord] = []
        self._positions: list[PositionRecord] = []
        self._actions: list[ActionRecord] = []
        self._warnings: list[tuple[str, dt.date]] = []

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
                self._actions.append(ActionRecord(day, pe.symbol, ev.kind, ev.value, detail, cash))
            elif ev.kind == ActionType.DIVIDEND.value:
                cash = self.portfolio.dividend(day, pe.symbol, ev.value)
                detail = f"dividend {ev.value:g}/share on {held:g} shares"
                self._actions.append(ActionRecord(day, pe.symbol, ev.kind, ev.value, detail, cash))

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
                self._targets.append(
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
            self._add_warning(message, day)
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
        self._add_warning("Not enough cash for all buys: buys scaled down pro rata", day)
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
        self._fills.append(fill)
        self._orders.append(OrderRecord(p.intent, "filled", abs(p.quantity), day))

    def _skip(self, intent: OrderIntent, day: dt.date, note: str) -> None:
        self._orders.append(OrderRecord(intent, "skipped", 0.0, day, note))
        if "rounding" not in note and "band" not in note:
            self._add_warning(f"{intent.symbol}: order skipped, {note.split(' on ')[0]}", day)

    # ------------------------------------------------------------- records

    def _add_warning(self, message: str, day: dt.date) -> None:
        self._warnings.append((message, day))

    def _record(
        self, i: int, equity: int, prices: dict[str, float], values: dict[str, int]
    ) -> EquityPoint:
        day = self.panel.sessions[i]
        gross, net = self.portfolio.exposure(values, equity)
        point = EquityPoint(day, equity, self.portfolio.cash, gross, net)
        for symbol, position in sorted(self.portfolio.positions.items()):
            price = prices[symbol]
            if (
                not math.isfinite(float(self.close[i, self.column[symbol]]))
                and symbol not in self.stale
            ):
                self.stale.add(symbol)
                self._add_warning(f"{symbol}: no close, marked at the last known price", day)
            value = values[symbol]
            self._positions.append(
                PositionRecord(
                    day, symbol, position.quantity, price, value, value / equity if equity else 0.0
                )
            )
        return point
