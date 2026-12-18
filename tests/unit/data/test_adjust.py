"""Split and dividend adjustments, checked against hand-computed values."""

from __future__ import annotations

import datetime as dt

import polars as pl
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from _support.market import make_actions
from shadowdesk.data.adjust import back_adjust, unsplit, unsplit_dividends
from shadowdesk.data.schema import PROVIDER_BAR_SCHEMA, conform

D = dt.date


def bars_from_closes(closes: list[float], volumes: list[int] | None = None) -> pl.DataFrame:
    days = [D(2024, 1, 2) + dt.timedelta(days=i) for i in range(len(closes))]
    return conform(
        pl.DataFrame(
            {
                "session_date": days,
                "open": closes,
                "high": closes,
                "low": closes,
                "close": closes,
                "volume": volumes or [1000] * len(closes),
            }
        ),
        PROVIDER_BAR_SCHEMA,
    )


def day(i: int) -> dt.date:
    return D(2024, 1, 2) + dt.timedelta(days=i)


class TestUnsplit:
    def test_restores_prices_and_volumes_before_a_split(self) -> None:
        # Provider view after a 4-for-1 split on day 2: earlier prices divided by 4.
        adjusted = bars_from_closes([25.0, 26.0, 27.0, 28.0], [4000, 4000, 1000, 1000])
        splits = make_actions([(day(2), "split", 4.0)])
        raw = unsplit(adjusted, splits)
        assert raw["close"].to_list() == [100.0, 104.0, 27.0, 28.0]
        assert raw["volume"].to_list() == [1000, 1000, 1000, 1000]

    def test_compounds_several_splits(self) -> None:
        adjusted = bars_from_closes([1.0, 2.0, 3.0, 4.0])
        splits = make_actions([(day(1), "split", 2.0), (day(3), "split", 7.0)])
        raw = unsplit(adjusted, splits)
        assert raw["close"].to_list() == [14.0, 14.0, 21.0, 4.0]

    def test_no_splits_is_identity(self) -> None:
        adjusted = bars_from_closes([1.0, 2.0])
        assert unsplit(adjusted, make_actions([])).equals(adjusted)

    def test_dividends_are_restated_per_raw_share(self) -> None:
        # The 2012 Apple case: $2.65 paid, reported as 2.65 / 28 after 7:1 and 4:1 splits.
        dividends = make_actions([(D(2012, 8, 9), "dividend", 2.65 / 28)])
        splits = make_actions([(D(2014, 6, 9), "split", 7.0), (D(2020, 8, 31), "split", 4.0)])
        raw = unsplit_dividends(dividends, splits)
        assert raw["value"][0] == pytest.approx(2.65, rel=1e-12)


class TestBackAdjust:
    def test_dividend_factor_matches_hand_computation(self) -> None:
        # Close 102 the day before a $2 dividend goes ex: f = 1 - 2/102.
        raw = bars_from_closes([100.0, 102.0, 99.0, 100.0])
        adjusted, notes = back_adjust(raw, make_actions([(day(2), "dividend", 2.0)]))
        f = 1 - 2 / 102
        assert notes == []
        assert adjusted["close"].to_list() == pytest.approx([100 * f, 102 * f, 99.0, 100.0])
        # The ex-date "drop" from 102 to 99 becomes a return of 99 / (102 - 2) - 1 = -1 %.
        closes = adjusted["close"].to_list()
        assert closes[2] / closes[1] - 1 == pytest.approx(99 / 100 - 1)

    def test_split_factor_and_volume(self) -> None:
        raw = bars_from_closes([400.0, 404.0, 101.0, 102.0], [10, 10, 40, 40])
        adjusted, _ = back_adjust(raw, make_actions([(day(2), "split", 4.0)]))
        assert adjusted["close"].to_list() == pytest.approx([100.0, 101.0, 101.0, 102.0])
        assert adjusted["volume"].to_list() == [40, 40, 40, 40]

    def test_reverse_split(self) -> None:
        raw = bars_from_closes([2.0, 2.2, 17.6])
        adjusted, _ = back_adjust(raw, make_actions([(day(2), "split", 0.125)]))
        assert adjusted["close"].to_list() == pytest.approx([16.0, 17.6, 17.6])

    def test_last_bar_is_never_rescaled(self) -> None:
        raw = bars_from_closes([10.0, 11.0, 12.0])
        actions = make_actions([(day(1), "dividend", 0.5), (day(2), "split", 2.0)])
        adjusted, _ = back_adjust(raw, actions)
        assert adjusted["close"][-1] == 12.0

    def test_actions_after_the_last_bar_are_ignored(self) -> None:
        """Point in time: a dividend not yet ex at the end of the series changes nothing."""
        raw = bars_from_closes([10.0, 11.0])
        adjusted, notes = back_adjust(raw, make_actions([(day(5), "dividend", 1.0)]))
        assert adjusted["close"].to_list() == [10.0, 11.0]
        assert notes == []

    def test_unapplicable_actions_are_reported_not_dropped(self) -> None:
        raw = bars_from_closes([10.0, 11.0, 12.0])
        actions = make_actions(
            [
                (day(0), "dividend", 0.1),  # no earlier bar
                (day(1), "dividend", 10.5),  # >= previous close
                (day(2), "split", 0.0),  # impossible ratio
            ]
        )
        adjusted, notes = back_adjust(raw, actions)
        assert [n.ex_date for n in notes] == [day(0), day(1), day(2)]
        assert adjusted["close"].to_list() == [10.0, 11.0, 12.0]

    def test_empty_bars(self) -> None:
        empty = bars_from_closes([])
        adjusted, notes = back_adjust(empty, make_actions([(day(1), "dividend", 1.0)]))
        assert adjusted.is_empty() and notes == []


@st.composite
def series_with_actions(draw: st.DrawFn) -> tuple[pl.DataFrame, pl.DataFrame]:
    n = draw(st.integers(min_value=3, max_value=40))
    closes = draw(st.lists(st.floats(min_value=1.0, max_value=1000.0), min_size=n, max_size=n))
    event_days = draw(st.sets(st.integers(min_value=1, max_value=n - 1), max_size=5))
    rows = []
    for i in sorted(event_days):
        if draw(st.booleans()):
            rows.append((day(i), "split", draw(st.sampled_from([0.5, 2.0, 3.0, 4.0, 7.0]))))
        else:
            share = draw(st.floats(min_value=0.001, max_value=0.2))
            rows.append((day(i), "dividend", closes[i - 1] * share))
    return bars_from_closes(closes), make_actions(rows)


@settings(max_examples=200, deadline=None)
@given(series_with_actions())
def test_adjusted_returns_follow_the_total_return_identity(
    data: tuple[pl.DataFrame, pl.DataFrame],
) -> None:
    """Across every day, adjusted return = raw return with the action's effect removed.

    Split ``r`` on day t: ``raw[t] * r / raw[t-1]``. Dividend ``D``: ``raw[t] / (raw[t-1] - D)``.
    Elsewhere: the plain raw return.
    """
    raw, actions = data
    adjusted, notes = back_adjust(raw, actions)
    assert notes == []
    by_day = {d: (t, v) for d, t, v in actions.iter_rows()}
    r = raw["close"].to_list()
    a = adjusted["close"].to_list()
    dates = raw["session_date"].to_list()
    for t in range(1, len(r)):
        kind_value = by_day.get(dates[t])
        if kind_value is None:
            expected = r[t] / r[t - 1]
        elif kind_value[0] == "split":
            expected = r[t] * kind_value[1] / r[t - 1]
        else:
            expected = r[t] / (r[t - 1] - kind_value[1])
        assert a[t] / a[t - 1] == pytest.approx(expected, rel=1e-9)


@settings(max_examples=100, deadline=None)
@given(series_with_actions(), st.integers(min_value=2, max_value=40))
def test_truncation_does_not_change_adjusted_returns(
    data: tuple[pl.DataFrame, pl.DataFrame], cut: int
) -> None:
    """Adjusting data cut at day k gives the same returns up to k as adjusting it all.

    Levels differ (later dividends rescale the past), but returns, which is what a
    strategy should act on, are point-in-time stable.
    """
    raw, actions = data
    cut = min(cut, raw.height)
    full, _ = back_adjust(raw, actions)
    partial, _ = back_adjust(raw.head(cut), actions)
    f = full["close"].to_list()[:cut]
    p = partial["close"].to_list()
    for t in range(1, cut):
        assert p[t] / p[t - 1] == pytest.approx(f[t] / f[t - 1], rel=1e-9)
