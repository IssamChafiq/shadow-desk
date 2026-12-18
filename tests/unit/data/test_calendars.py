from __future__ import annotations

import datetime as dt

import pytest

from _support.market import utc
from shadowdesk.data.calendars import (
    calendar_for_symbol,
    currency_for_symbol,
    get_calendar,
    is_session,
    last_completed_session,
    previous_session,
    sessions_in_range,
)

D = dt.date


def test_symbol_mapping() -> None:
    assert calendar_for_symbol("SPY") == "XNYS"
    assert currency_for_symbol("SPY") == "USD"
    assert calendar_for_symbol("MC.PA") == "XPAR"
    assert currency_for_symbol("mc.pa") == "EUR"


def test_sessions_skip_weekends_and_holidays() -> None:
    assert sessions_in_range("XNYS", D(2024, 12, 20), D(2025, 1, 3)) == [
        D(2024, 12, 20),
        D(2024, 12, 23),
        D(2024, 12, 24),
        D(2024, 12, 26),
        D(2024, 12, 27),
        D(2024, 12, 30),
        D(2024, 12, 31),
        D(2025, 1, 2),
        D(2025, 1, 3),
    ]
    assert not is_session("XNYS", D(2024, 12, 25))
    assert not is_session("XNYS", D(2024, 12, 21))
    assert is_session("XNYS", D(2024, 12, 24))


def test_history_reaches_back_before_the_library_default() -> None:
    """SPY lists in 1993; the library alone would start 20 years ago."""
    assert get_calendar("XNYS").first_session.date() <= D(1993, 1, 29)
    assert is_session("XNYS", D(1993, 1, 29))


def test_out_of_range_and_unknown_calendar() -> None:
    assert sessions_in_range("XNYS", D(1900, 1, 1), D(1900, 2, 1)) == []
    assert not is_session("XNYS", D(1900, 1, 2))
    with pytest.raises(ValueError, match="unsupported"):
        get_calendar("XLON")


def test_last_completed_session_respects_the_close_and_half_days() -> None:
    # 2024-11-29 is the day after Thanksgiving: NYSE closes at 13:00 New York = 18:00 UTC.
    assert last_completed_session("XNYS", utc(2024, 11, 29, 17, 59)) == D(2024, 11, 27)
    assert last_completed_session("XNYS", utc(2024, 11, 29, 18, 0)) == D(2024, 11, 29)
    # A normal day closes at 16:00 New York (21:00 UTC in winter).
    assert last_completed_session("XNYS", utc(2024, 12, 2, 20, 59)) == D(2024, 11, 29)
    assert last_completed_session("XNYS", utc(2024, 12, 2, 21, 0)) == D(2024, 12, 2)
    # Weekend: Friday's session.
    assert last_completed_session("XNYS", utc(2024, 12, 7, 12, 0)) == D(2024, 12, 6)


def test_last_completed_session_requires_aware_time() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        last_completed_session("XNYS", dt.datetime(2024, 12, 2, 12, 0))  # noqa: DTZ001


def test_previous_session() -> None:
    assert previous_session("XNYS", D(2025, 1, 2)) == D(2024, 12, 31)
    assert previous_session("XNYS", D(2025, 1, 2), 5) == D(2024, 12, 24)
    assert previous_session("XNYS", D(2025, 1, 4), 1) == D(2025, 1, 3)  # Saturday
    assert previous_session("XNYS", D(2025, 6, 2), 60) == D(2025, 3, 6)
