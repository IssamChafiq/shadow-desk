"""What a paper account did, summarised for the Today and Journal pages.

Everything here is a pure function of journal entries (and, for the revision
diff, of a reader of the current bar store). Nothing writes: recording what the
summaries find is the notifier's job (``paper/notify.py``).

Economic meaning of the figures: a period's *return* is the change in account
equity from the close before the period started to the latest close, so it
includes costs, dividends and every fill. *Drawdown* is the worst fall from a
running peak inside the period, with the period's starting equity counted as a
peak. *Sharpe-to-date* is the annualised Sharpe ratio of the daily returns in
the period; it is ``None`` until there are two sessions to measure.
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

import numpy as np

from shadowdesk.analytics.metrics import daily_returns, sharpe_ratio
from shadowdesk.paper.models import JournalEntry, PaperAccount

DEFAULT_DRAWDOWN_THRESHOLDS = (0.05, 0.10)
"""Drawdown depths (fractions of the peak) that raise a notable event when crossed."""

BAR_FIELDS = ("open", "high", "low", "close", "volume")


class Period(StrEnum):
    TODAY = "today"
    MTD = "mtd"
    YTD = "ytd"
    ITD = "itd"
    """Since inception."""


def equity_cents(entry: JournalEntry) -> int:
    return int(entry.equity["equity_cents"])


def _current(entries: Sequence[JournalEntry]) -> list[JournalEntry]:
    """One entry per day (the highest revision), oldest first."""
    by_day: dict[dt.date, JournalEntry] = {}
    for entry in sorted(entries, key=lambda e: (e.session_date, e.revision)):
        by_day[entry.session_date] = entry
    return list(by_day.values())


def max_drawdown(values: Sequence[float]) -> float:
    """Worst fall from a running peak as a non-positive fraction (0.0 if never below a peak)."""
    worst = 0.0
    peak = -math.inf
    for value in values:
        peak = max(peak, value)
        if peak > 0:
            worst = min(worst, value / peak - 1.0)
    return worst


# ------------------------------------------------------------------ leaderboard


@dataclass(frozen=True, slots=True)
class LeaderboardRow:
    account_id: str
    name: str
    colour: str
    period: Period
    sessions: int
    start_equity_cents: int
    end_equity_cents: int
    pnl_cents: int
    return_pct: float
    drawdown: float
    sharpe: float | None
    as_of: dt.date | None


def period_start(period: Period, as_of: dt.date) -> dt.date | None:
    """First day that belongs to the period, or ``None`` for today / since inception."""
    if period is Period.MTD:
        return as_of.replace(day=1)
    if period is Period.YTD:
        return as_of.replace(month=1, day=1)
    return None


def account_row(
    account: PaperAccount, entries: Sequence[JournalEntry], period: Period, as_of: dt.date
) -> LeaderboardRow:
    """One account's figures for ``period`` ending at the latest entry on or before ``as_of``."""
    days = [e for e in _current(entries) if e.session_date <= as_of]
    if not days:
        initial = account.initial_capital_cents
        return LeaderboardRow(
            account.id, account.name, account.colour, period, 0, initial, initial, 0, 0.0, 0.0,
            None, None,
        )  # fmt: skip
    last = days[-1]
    if period is Period.TODAY:
        first_index = len(days) - 1
    elif period is Period.ITD:
        first_index = 0
    else:
        start = period_start(period, last.session_date) or last.session_date
        first_index = next((i for i, e in enumerate(days) if e.session_date >= start), len(days))
    window = days[first_index:]
    base = equity_cents(days[first_index - 1]) if first_index > 0 else account.initial_capital_cents
    equities = np.array([equity_cents(e) for e in window], dtype=np.float64)
    end = equity_cents(last)
    sharpe = sharpe_ratio(daily_returns(equities, float(base))) if len(window) else None
    return LeaderboardRow(
        account_id=account.id,
        name=account.name,
        colour=account.colour,
        period=period,
        sessions=len(window),
        start_equity_cents=base,
        end_equity_cents=end,
        pnl_cents=end - base,
        return_pct=(end / base - 1.0) if base else 0.0,
        drawdown=max_drawdown([float(base), *equities.tolist()]),
        sharpe=sharpe,
        as_of=last.session_date,
    )


def leaderboard(
    accounts: Sequence[tuple[PaperAccount, Sequence[JournalEntry]]],
    period: Period,
    as_of: dt.date,
) -> list[LeaderboardRow]:
    """Accounts ranked by return over ``period`` (best first; ties keep creation order)."""
    rows = [account_row(a, entries, period, as_of) for a, entries in accounts]
    return sorted(rows, key=lambda r: -r.return_pct)


# --------------------------------------------------------------------- streaks


@dataclass(frozen=True, slots=True)
class Streaks:
    current_direction: str
    """``up``, ``down`` or ``flat`` (no entries, or the last day was unchanged)."""
    current_length: int
    longest_up: int
    longest_down: int


def streaks(entries: Sequence[JournalEntry]) -> Streaks:
    """Consecutive up and down days. An unchanged day ends a streak without starting one."""
    direction = "flat"
    length = 0
    longest = {"up": 0, "down": 0}
    for entry in _current(entries):
        change = float(entry.metrics.get("equity_change_cents", 0))
        day = "up" if change > 0 else "down" if change < 0 else "flat"
        if day == "flat":
            direction, length = "flat", 0
            continue
        length = length + 1 if day == direction else 1
        direction = day
        longest[day] = max(longest[day], length)
    return Streaks(direction, length, longest["up"], longest["down"])


# --------------------------------------------------------------- notable events


class EventKind(StrEnum):
    NEW_EQUITY_HIGH = "new_equity_high"
    DRAWDOWN_CROSSED = "drawdown_crossed"
    LARGEST_MOVER = "largest_mover"


@dataclass(frozen=True, slots=True)
class NotableEvent:
    kind: EventKind
    session_date: dt.date
    title: str
    detail: str
    symbol: str | None = None
    value: float | None = None


def mover_contributions(previous: JournalEntry | None, entry: JournalEntry) -> dict[str, int]:
    """Cents each symbol added to the day: change in value minus what was paid in net.

    ``value_today - value_before - signed fill notional`` leaves only the price
    move (and any corporate action cash is not counted), so buying a position
    does not look like a gain.
    """
    before = {p["symbol"]: int(p["value_cents"]) for p in (previous.positions if previous else [])}
    now = {p["symbol"]: int(p["value_cents"]) for p in entry.positions}
    paid: dict[str, float] = {}
    for fill in entry.fills:
        sign = 1.0 if str(fill["side"]).lower() == "buy" else -1.0
        paid[fill["symbol"]] = (
            paid.get(fill["symbol"], 0.0)
            + sign * float(fill["quantity"]) * float(fill["fill_price"]) * 100.0
        )
    out: dict[str, int] = {}
    for symbol in set(before) | set(now) | set(paid):
        out[symbol] = round(now.get(symbol, 0) - before.get(symbol, 0) - paid.get(symbol, 0.0))
    return out


def notable_events(
    entries: Sequence[JournalEntry],
    initial_capital_cents: int,
    *,
    drawdown_thresholds: Sequence[float] = DEFAULT_DRAWDOWN_THRESHOLDS,
) -> list[NotableEvent]:
    """Events on the latest entry compared with the history before it."""
    days = _current(entries)
    if not days:
        return []
    last = days[-1]
    prior = days[:-1]
    prior_equities = [float(initial_capital_cents), *(float(equity_cents(e)) for e in prior)]
    now = float(equity_cents(last))
    prior_peak = max(prior_equities)
    events: list[NotableEvent] = []

    if now > prior_peak and prior:
        events.append(
            NotableEvent(
                EventKind.NEW_EQUITY_HIGH,
                last.session_date,
                "New equity high",
                f"Equity closed at a new high of {now / 100:,.2f}.",
                value=now,
            )
        )

    # Depth now is measured from the highest peak so far, as the account holder sees it.
    depth_now = now / max(prior_peak, now) - 1.0
    depth_prev = prior_equities[-1] / prior_peak - 1.0
    for threshold in sorted(drawdown_thresholds):
        if depth_prev > -threshold >= depth_now:
            events.append(
                NotableEvent(
                    EventKind.DRAWDOWN_CROSSED,
                    last.session_date,
                    f"Drawdown passed {threshold:.0%}",
                    f"Equity is {-depth_now:.1%} below its peak.",
                    value=depth_now,
                )
            )

    contributions = mover_contributions(prior[-1] if prior else None, last)
    if contributions:
        symbol, cents = max(sorted(contributions.items()), key=lambda kv: abs(kv[1]))
        if cents != 0:
            events.append(
                NotableEvent(
                    EventKind.LARGEST_MOVER,
                    last.session_date,
                    f"Largest mover: {symbol}",
                    f"{symbol} contributed {cents / 100:+,.2f} today.",
                    symbol=symbol,
                    value=float(cents),
                )
            )
    return events


# --------------------------------------------------------------- revision diff


@dataclass(frozen=True, slots=True)
class BarDiff:
    symbol: str
    session_date: dt.date
    field: str
    old: float | None
    new: float | None


CurrentBars = Callable[[str, dt.date], Mapping[str, Any] | None]
"""Reads the bar store now: OHLCV for (symbol, date), or ``None`` if the bar is gone."""


def _differs(old: float | None, new: float | None) -> bool:
    if old is None or new is None:
        return old is not new
    return abs(old - new) > 1e-9 * max(1.0, abs(old))


def data_revision_diff(entries: Sequence[JournalEntry], current: CurrentBars) -> list[BarDiff]:
    """Where the stored bars no longer match the ``bars`` an entry was computed from.

    Providers restate history (late corrections, vendor fixes). The journal is
    never rewritten for that; this reports which values moved so the user can
    choose to recompute. Only the entry's own session is compared.
    """
    diffs: list[BarDiff] = []
    for entry in _current(entries):
        for symbol, old_bar in sorted(entry.bars.items()):
            now = current(symbol, entry.session_date)
            for name in BAR_FIELDS:
                old = old_bar.get(name)
                new = None if now is None else now.get(name)
                new = None if new is None or not math.isfinite(float(new)) else float(new)
                if _differs(old, new):
                    diffs.append(BarDiff(symbol, entry.session_date, name, old, new))
    return diffs
