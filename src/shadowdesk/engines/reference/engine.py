"""The reference engine: a small, readable event loop over sessions.

The loop itself is :meth:`~shadowdesk.engines.reference.stepper.Stepper.advance`:
a backtest is that one-session step repeated over the run window, with the
per-session rows collected into a :class:`~shadowdesk.engines.base.RunResult`.
Paper accounts run the very same step, one session at a time, from a stored
snapshot. See the stepper's docstring for the order of events inside a
session, and for the price bases.
"""

from __future__ import annotations

import datetime as dt
from collections import Counter

from shadowdesk.core.types import Fill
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
from shadowdesk.engines.reference.stepper import Stepper

ENGINE_NAME = "reference"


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


class ReferenceEngine:
    name = ENGINE_NAME

    def run(self, request: EngineRequest) -> RunResult:
        return _Run(request).execute()


class _Run:
    def __init__(self, request: EngineRequest) -> None:
        self.req = request
        self.stepper = Stepper(request)

    def execute(self) -> RunResult:
        req = self.req
        stepper = self.stepper
        warnings = _Warnings()
        fills: list[Fill] = []
        orders: list[OrderRecord] = []
        targets: list[TargetRecord] = []
        positions: list[PositionRecord] = []
        actions: list[ActionRecord] = []
        equity: list[EquityPoint] = []
        stack: list[StackPoint] = []
        stepper.begin()
        total = stepper.end - req.start_index + 1
        every = max(1, total // 50)
        for k, i in enumerate(range(req.start_index, stepper.end + 1)):
            if req.should_stop is not None and req.should_stop():
                raise RunStoppedError
            record = stepper.advance(i)
            if record.equity is not None:
                equity.append(record.equity)
            fills += record.fills
            orders += record.orders
            targets += record.targets
            positions += record.positions
            actions += record.actions
            if record.stack is not None:
                stack.append(record.stack)
            for message, day in record.warnings:
                warnings.add(message, day)
            if req.on_progress is not None and (k % every == 0 or i == stepper.end):
                req.on_progress((k + 1) / total, str(record.session))

        for intent in stepper.pending:
            orders.append(
                OrderRecord(intent, "pending", 0.0, None, "decided on the last session of the run")
            )
        return RunResult(
            engine=ENGINE_NAME,
            sessions=list(stepper.panel.sessions[req.start_index : stepper.end + 1]),
            equity=equity,
            fills=fills,
            orders=orders,
            targets=targets,
            positions=positions,
            actions=actions,
            ledger=stepper.ledger,
            warnings=warnings.render(),
            stack=stack,
        )
