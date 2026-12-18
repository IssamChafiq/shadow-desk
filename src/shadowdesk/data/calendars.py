"""Exchange calendars and session arithmetic.

A *session* is one trading day of an exchange, named by its local date. Bars
are keyed by session date. Holidays and half-days come from
``exchange_calendars``, so a bar dated on a weekend or a holiday is a
data-quality error, never something to be quietly kept.
"""

from __future__ import annotations

import datetime as dt
from functools import lru_cache
from typing import TYPE_CHECKING

import exchange_calendars as xcals
import pandas as pd

if TYPE_CHECKING:
    from exchange_calendars import ExchangeCalendar

#: Calendars we support. NYSE Arca ETFs trade on XNYS sessions.
SUPPORTED_CALENDARS = ("XNYS", "XNAS", "XPAR")

#: Earliest session we ever ask a calendar for. SPY, the oldest US ETF, lists in 1993.
CALENDAR_START = dt.date(1990, 1, 2)

#: Yahoo-style ticker suffix -> (calendar, currency). No suffix means a US listing.
_SUFFIXES: dict[str, tuple[str, str]] = {
    ".PA": ("XPAR", "EUR"),
}
_DEFAULT = ("XNYS", "USD")


def calendar_for_symbol(symbol: str) -> str:
    """Exchange calendar code for a ticker (``SPY`` -> ``XNYS``, ``MC.PA`` -> ``XPAR``).

    US symbols all map to XNYS. Nasdaq (XNAS) has the same sessions, so
    this choice does not change which days count as trading days.
    """
    return _lookup(symbol)[0]


def currency_for_symbol(symbol: str) -> str:
    return _lookup(symbol)[1]


def _lookup(symbol: str) -> tuple[str, str]:
    upper = symbol.upper()
    for suffix, value in _SUFFIXES.items():
        if upper.endswith(suffix):
            return value
    return _DEFAULT


@lru_cache(maxsize=len(SUPPORTED_CALENDARS))
def get_calendar(code: str) -> ExchangeCalendar:
    if code not in SUPPORTED_CALENDARS:
        raise ValueError(f"unsupported calendar {code!r}; expected one of {SUPPORTED_CALENDARS}")
    # The library defaults to the last 20 years only; we need full ETF histories.
    return xcals.get_calendar(code, start=pd.Timestamp(CALENDAR_START))


def _clamp(code: str, start: dt.date, end: dt.date) -> tuple[dt.date, dt.date] | None:
    cal = get_calendar(code)
    first = cal.first_session.date()
    last = cal.last_session.date()
    lo, hi = max(start, first), min(end, last)
    return (lo, hi) if lo <= hi else None


def sessions_in_range(code: str, start: dt.date, end: dt.date) -> list[dt.date]:
    """All sessions from ``start`` to ``end`` inclusive, in order."""
    bounds = _clamp(code, start, end)
    if bounds is None:
        return []
    idx = get_calendar(code).sessions_in_range(pd.Timestamp(bounds[0]), pd.Timestamp(bounds[1]))
    return [ts.date() for ts in idx]


def is_session(code: str, day: dt.date) -> bool:
    cal = get_calendar(code)
    if not cal.first_session.date() <= day <= cal.last_session.date():
        return False
    return bool(cal.is_session(pd.Timestamp(day)))


def last_completed_session(code: str, now: dt.datetime) -> dt.date:
    """Most recent session whose close is at or before ``now`` (timezone-aware).

    Only closed sessions may be ingested. During market hours the provider
    already reports a bar for today, but its close is just the latest
    price and will keep moving. Storing it would let a backtest see a price
    that did not exist yet at the official close.
    """
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    cal = get_calendar(code)
    ts = pd.Timestamp(now).tz_convert("UTC")
    # Search back from today's (or the next) session for the first one already closed.
    candidates = sessions_in_range(code, now.date() - dt.timedelta(days=14), now.date())
    for day in reversed(candidates):
        if cal.session_close(pd.Timestamp(day)) <= ts:
            return day
    raise ValueError(f"no completed {code} session in the two weeks before {now.isoformat()}")


def previous_session(code: str, day: dt.date, count: int = 1) -> dt.date:
    """The session ``count`` sessions before ``day`` (``day`` itself need not be a session)."""
    # Two calendar days per session leaves room for weekends and holiday clusters.
    window = sessions_in_range(code, day - dt.timedelta(days=10 + count * 2), day)
    before = [s for s in window if s < day]
    if len(before) < count:
        raise ValueError(f"not enough {code} sessions before {day}")
    return before[-count]
