"""Shared bookkeeping of slot-sized, entry/exit strategies (mean reversion).

These strategies hold each symbol either flat or at one fixed "slot" of
``1 / N`` of equity (N = symbols in the run). Fixed slots mean that opening a
new position never resizes the others, so every trade has its own entry and
exit reason. The open positions live in :class:`StrategyState` as plain data:
side, entry date, entry close, sessions held and the protective stop.
"""

from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass, field

from shadowdesk.core.dataview import DataView
from shadowdesk.core.types import TargetPortfolio
from shadowdesk.strategies.sdk import StrategyState, state_dataclass


@state_dataclass
@dataclass(slots=True)
class Entry:
    side: int
    """+1 long, -1 short."""
    entered_on: dt.date
    entry_close: float
    stop: float = math.nan
    """Close beyond which the position is cut (NaN: no price stop)."""
    sessions: int = 0
    """Decisions taken since the entry decision (0 on the entry day)."""


@dataclass(slots=True)
class SlotBook:
    """Entries kept across sessions plus this session's decisions."""

    entries: dict[str, Entry]
    slot: float
    weights: dict[str, float] = field(default_factory=dict)
    reasons: dict[str, str] = field(default_factory=dict)
    diagnostics: dict[str, dict[str, float]] = field(default_factory=dict)

    @classmethod
    def open(cls, view: DataView, state: StrategyState) -> SlotBook:
        """Load the book and age every open position by one session."""
        entries: dict[str, Entry] = state.values.setdefault("entries", {})
        for entry in entries.values():
            entry.sessions += 1
        return cls(entries, 1.0 / len(view.symbols))

    def hold(self, symbol: str, why: str) -> None:
        entry = self.entries[symbol]
        self.weights[symbol] = entry.side * self.slot
        side = "long" if entry.side > 0 else "short"
        self.reasons[symbol] = (
            f"{why}: hold {side} {self.slot:.1%} (day {entry.sessions + 1} since "
            f"{entry.entered_on})"
        )

    def enter(
        self, view: DataView, symbol: str, side: int, why: str, stop: float = math.nan
    ) -> None:
        self.entries[symbol] = Entry(side, view.as_of, view.latest(symbol), stop)
        self.weights[symbol] = side * self.slot
        label = "long" if side > 0 else "short"
        n = round(1 / self.slot)
        self.reasons[symbol] = f"{why}: enter {label} {self.slot:.1%} (slot 1/{n})"

    def exit(self, symbol: str, why: str) -> None:
        del self.entries[symbol]
        self.reasons[symbol] = f"{why}: exit, flat"

    def flat(self, symbol: str, why: str) -> None:
        self.reasons[symbol] = why

    def target(self, view: DataView) -> TargetPortfolio:
        return TargetPortfolio(view.as_of, self.weights, self.reasons, self.diagnostics)


def window(view: DataView, symbol: str, lookback: int) -> tuple[list[float], bool]:
    """The last ``lookback`` adjusted closes and whether they are complete (no gap)."""
    closes = view.history(symbol, "close", lookback)
    complete = len(closes) == lookback and bool(all(math.isfinite(c) for c in closes.tolist()))
    return closes.tolist(), complete
