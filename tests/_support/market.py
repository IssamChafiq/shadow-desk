"""Synthetic market data and an offline provider for data-layer tests.

Symbols start with ``FAKE`` so synthetic series can never be mistaken for real ones.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

import polars as pl

from shadowdesk.data.calendars import sessions_in_range
from shadowdesk.data.providers.base import NoDataError, ProviderError
from shadowdesk.data.schema import ACTION_SCHEMA, PROVIDER_BAR_SCHEMA, conform, empty_actions

UTC = dt.UTC


def utc(*args: int) -> dt.datetime:
    return dt.datetime(*args, tzinfo=UTC)  # type: ignore[misc]


def make_bars(
    start: dt.date,
    end: dt.date,
    *,
    calendar: str = "XNYS",
    base: float = 100.0,
    drift: float = 0.001,
    volume: int = 1_000_000,
) -> pl.DataFrame:
    """Deterministic, internally consistent OHLCV on every session in ``[start, end]``."""
    days = sessions_in_range(calendar, start, end)
    closes = [round(base * (1 + drift) ** i, 6) for i in range(len(days))]
    opens = [round(c * 0.999, 6) for c in closes]
    return conform(
        pl.DataFrame(
            {
                "session_date": days,
                "open": opens,
                "high": [max(o, c) * 1.01 for o, c in zip(opens, closes, strict=True)],
                "low": [min(o, c) * 0.99 for o, c in zip(opens, closes, strict=True)],
                "close": closes,
                "volume": [volume] * len(days),
            }
        ),
        PROVIDER_BAR_SCHEMA,
    )


def make_actions(rows: list[tuple[dt.date, str, float]]) -> pl.DataFrame:
    if not rows:
        return empty_actions()
    return pl.DataFrame(
        {
            "ex_date": [r[0] for r in rows],
            "type": [r[1] for r in rows],
            "value": [r[2] for r in rows],
        },
        schema=ACTION_SCHEMA,
    )


@dataclass
class FakeProvider:
    """In-memory provider: serves ``bars[symbol]`` filtered to the requested window."""

    name: str = "fakeprov"
    bars: dict[str, pl.DataFrame] = field(default_factory=dict)
    actions: dict[str, pl.DataFrame] = field(default_factory=dict)
    fail_with: ProviderError | None = None
    calls: list[tuple[str, str, dt.date, dt.date]] = field(default_factory=list)

    def supports(self, symbol: str) -> bool:
        return True

    def fetch_bars(self, symbol: str, start: dt.date, end: dt.date) -> pl.DataFrame:
        self.calls.append(("bars", symbol, start, end))
        if self.fail_with is not None:
            raise self.fail_with
        frame = self.bars.get(symbol)
        if frame is None:
            raise NoDataError(self.name, symbol, "unknown symbol")
        out = frame.filter(pl.col("session_date").is_between(start, end))
        if out.is_empty():
            raise NoDataError(self.name, symbol, "no bars in window")
        return out

    def fetch_actions(self, symbol: str, start: dt.date, end: dt.date) -> pl.DataFrame:
        self.calls.append(("actions", symbol, start, end))
        if self.fail_with is not None:
            raise self.fail_with
        frame = self.actions.get(symbol, empty_actions())
        return frame.filter(pl.col("ex_date").is_between(start, end))

    def bar_calls(self) -> list[tuple[str, dt.date, dt.date]]:
        return [(c[1], c[2], c[3]) for c in self.calls if c[0] == "bars"]


class Clock:
    """Mutable clock for tests."""

    def __init__(self, now: dt.datetime) -> None:
        self.now = now

    def __call__(self) -> dt.datetime:
        return self.now
