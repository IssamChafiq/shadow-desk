"""Gather per-session records into a :class:`~shadowdesk.engines.base.RunResult`.

Every engine keeps its books with the same stepper and collects its rows here,
so results from different engines have the same shape and can be compared
line by line.
"""

from __future__ import annotations

import datetime as dt
from collections import Counter
from typing import TYPE_CHECKING

from shadowdesk.core.types import Fill
from shadowdesk.engines.base import (
    ActionRecord,
    EquityPoint,
    OrderRecord,
    PositionRecord,
    RunResult,
    StackPoint,
    TargetRecord,
)

if TYPE_CHECKING:  # the reference engine imports this module: no import cycle at run time
    from shadowdesk.engines.reference.stepper import Stepper, StepRecord


class WarningLog:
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


class RunCollector:
    """The rows of a run, added one session at a time."""

    def __init__(self) -> None:
        self._warnings = WarningLog()
        self._fills: list[Fill] = []
        self._orders: list[OrderRecord] = []
        self._targets: list[TargetRecord] = []
        self._positions: list[PositionRecord] = []
        self._actions: list[ActionRecord] = []
        self._equity: list[EquityPoint] = []
        self._stack: list[StackPoint] = []

    def add(self, record: StepRecord) -> None:
        if record.equity is not None:
            self._equity.append(record.equity)
        self._fills += record.fills
        self._orders += record.orders
        self._targets += record.targets
        self._positions += record.positions
        self._actions += record.actions
        if record.stack is not None:
            self._stack.append(record.stack)
        for message, day in record.warnings:
            self._warnings.add(message, day)

    def result(self, engine: str, stepper: Stepper) -> RunResult:
        """The finished run; orders still waiting for an open are listed as pending."""
        pending = [
            OrderRecord(intent, "pending", 0.0, None, "decided on the last session of the run")
            for intent in stepper.pending
        ]
        start = stepper.req.start_index
        return RunResult(
            engine=engine,
            sessions=list(stepper.panel.sessions[start : stepper.end + 1]),
            equity=self._equity,
            fills=self._fills,
            orders=self._orders + pending,
            targets=self._targets,
            positions=self._positions,
            actions=self._actions,
            ledger=stepper.ledger,
            warnings=self._warnings.render(),
            stack=self._stack,
        )
