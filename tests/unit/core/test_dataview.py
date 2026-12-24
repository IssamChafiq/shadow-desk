"""DataView: point-in-time reads and the look-ahead guard."""

from __future__ import annotations

import datetime as dt
import itertools
import pickle

import numpy as np
import pytest

from _support.market import make_actions, make_bars
from _support.panels import TOY_DAYS, synthetic_market, toy_panel, truncate
from shadowdesk.core.dataview import (
    FIELDS,
    MAX_SUBSETS,
    LookAheadError,
    MarketPanel,
)
from shadowdesk.data.adjust import back_adjust
from shadowdesk.data.calendars import sessions_in_range


def test_reads_beyond_as_of_raise() -> None:
    view = toy_panel().view(2)
    assert view.as_of == TOY_DAYS[2]
    with pytest.raises(LookAheadError):
        view.at("FAKEA", TOY_DAYS[3])
    with pytest.raises(LookAheadError):
        view.history("FAKEA", end=TOY_DAYS[5])
    assert view.at("FAKEA", TOY_DAYS[1], adjusted=False) == 102.0
    with pytest.raises(KeyError, match="not a session"):
        view.at("FAKEA", dt.date(2023, 12, 30))
    with pytest.raises(KeyError, match="not in this panel"):
        view.latest("FAKEZ")


def test_history_lengths_and_sessions() -> None:
    view = toy_panel().view(3)
    assert len(view.history("FAKEA")) == 4
    assert len(view.history("FAKEA", lookback=2)) == 2
    assert len(view.history("FAKEA", lookback=50)) == 4
    assert view.sessions(2) == tuple(TOY_DAYS[2:4])
    assert view.matrix("close", 2).shape == (2, 1)
    with pytest.raises(ValueError, match="lookback"):
        view.history("FAKEA", lookback=0)


def test_arrays_are_read_only() -> None:
    view = toy_panel().view(4)
    for array in (view.history("FAKEA"), view.history("FAKEA", adjusted=False), view.matrix()):
        with pytest.raises(ValueError, match="read-only"):
            array[0] = 1.0


def test_point_in_time_adjustment_on_the_toy() -> None:
    panel = toy_panel()
    # Seen on day 3 (the dividend ex-date): earlier closes scaled by 1 - 0.5/102.
    f = 1 - 0.5 / 102
    np.testing.assert_allclose(panel.view(2).history("FAKEA"), [100 * f, 102 * f, 103])
    # Seen on day 4 (the split ex-date): also halved.
    np.testing.assert_allclose(
        panel.view(3).history("FAKEA"), [50 * f, 51 * f, 51.5, 52], rtol=1e-12
    )
    # The past is never rewritten by the future: day 3's view is the same on day 6.
    assert panel.view(1).latest("FAKEA") == 102.0
    np.testing.assert_allclose(panel.view(3).history("FAKEA", "volume")[:2], [2e6, 2e6])


@pytest.mark.parametrize("cut", [100, 260, 400, 700])
def test_view_equals_back_adjust_of_the_truncated_data(cut: int) -> None:
    bars, actions, days = synthetic_market()
    panel = MarketPanel.from_frames(bars, actions, days)
    as_of = days[cut]
    view = panel.view(cut)
    tb, ta = truncate(bars, actions, as_of)
    for symbol in panel.symbols:
        expected, _ = back_adjust(tb[symbol], ta[symbol])
        got = view.history(symbol)
        got = got[np.isfinite(got)]
        np.testing.assert_allclose(got, expected["close"].to_numpy(), rtol=1e-12)


def test_unusable_actions_become_notes() -> None:
    days = TOY_DAYS
    panel = toy_panel()
    assert panel.notes == ()
    from _support.panels import bars_frame

    bars = bars_frame(days, [10.0] * 6, [10.0] * 6)
    bad = make_actions([(days[1], "dividend", 50.0), (days[0], "split", 2.0)])
    noted = MarketPanel.from_frames({"FAKEA": bars}, {"FAKEA": bad}, days)
    reasons = " | ".join(n.message for n in noted.notes)
    assert "dividend not in (0, previous close)" in reasons
    assert "no bar before the ex-date" in reasons
    assert noted.events == {}


def test_bars_off_the_session_axis_are_reported() -> None:
    from _support.panels import bars_frame

    days = [*TOY_DAYS[:3], dt.date(2024, 1, 6), *TOY_DAYS[3:]]  # a Saturday bar
    bars = bars_frame(days, [10.0] * 7, [10.0] * 7)
    panel = MarketPanel.from_frames({"FAKEA": bars}, {}, TOY_DAYS)
    assert "non-session" in panel.notes[0].message
    with pytest.raises(ValueError, match="increasing"):
        MarketPanel.from_frames({"FAKEA": bars}, {}, list(reversed(TOY_DAYS)))


def _market_panel(symbols: int = 4) -> MarketPanel:
    bars, actions, days = synthetic_market(symbols=symbols)
    return MarketPanel.from_frames(bars, actions, days)


@pytest.mark.parametrize("adjusted", [True, False])
@pytest.mark.parametrize("lookback", [None, 2, 127, 10_000])
def test_matrix_of_symbols_equals_select_then_matrix(lookback: int | None, adjusted: bool) -> None:
    panel = _market_panel()
    # FAKE00 (dividends, split), FAKE01 (reverse split), FAKE03 (lists late), out of order.
    symbols = ["FAKE03", "FAKE00", "FAKE01"]
    for index in (1, 300, 500, len(panel) - 1):
        view = panel.view(index)
        for field in FIELDS:
            got = view.matrix(field, lookback, adjusted=adjusted, symbols=symbols)
            assert not panel._subsets
            expected = view.select(symbols).matrix(field, lookback, adjusted=adjusted)
            panel._subsets.clear()
            assert got.shape == expected.shape
            assert np.array_equal(got, expected, equal_nan=True)
            assert got.flags.c_contiguous and expected.flags.c_contiguous
            assert not got.flags.writeable


def test_matrix_of_an_unknown_symbol_raises() -> None:
    view = toy_panel().view(2)
    with pytest.raises(KeyError, match="FAKEZ is not in this panel"):
        view.matrix(symbols=["FAKEA", "FAKEZ"])


def test_the_subset_cache_is_bounded_and_least_recently_used() -> None:
    panel = _market_panel(symbols=8)
    keys = [key for size in (1, 2, 3) for key in itertools.combinations(panel.symbols, size)][
        : MAX_SUBSETS + 1
    ]
    assert MAX_SUBSETS == 64 and len(keys) == 65
    built = [panel.subset(key) for key in keys[:MAX_SUBSETS]]
    assert panel.subset(keys[0]) is built[0]  # used again: no longer the oldest
    panel.subset(keys[MAX_SUBSETS])
    assert len(panel._subsets) == MAX_SUBSETS
    assert keys[1] not in panel._subsets
    assert panel.subset(keys[0]) is built[0]
    rebuilt = panel.subset(keys[1])
    assert rebuilt is not built[1]
    assert len(panel._subsets) == MAX_SUBSETS
    j = panel.symbol_index(keys[1][0])
    assert rebuilt.symbols == keys[1]
    np.testing.assert_array_equal(rebuilt.raw["close"][:, 0], panel.raw["close"][:, j])
    np.testing.assert_array_equal(rebuilt.price_factor[:, 0], panel.price_factor[:, j])


def test_a_pickled_panel_carries_no_subsets_and_stays_read_only() -> None:
    panel = _market_panel()
    size = len(pickle.dumps(panel))
    panel.subset(["FAKE01", "FAKE00"])
    panel.subset(["FAKE02"])
    assert len(pickle.dumps(panel)) == size
    copy = pickle.loads(pickle.dumps(panel))  # noqa: S301 (our own bytes)
    assert copy._subsets == {}
    assert len(panel._subsets) == 2  # pickling leaves the original alone
    assert copy.sessions == panel.sessions and copy.symbols == panel.symbols
    assert copy.events == panel.events and copy.notes == panel.notes
    pairs = [(copy.price_factor, panel.price_factor), (copy.volume_factor, panel.volume_factor)]
    pairs += [(copy.raw[f], panel.raw[f]) for f in FIELDS]
    pairs += [(copy.base[f], panel.base[f]) for f in FIELDS]
    for got, expected in pairs:
        np.testing.assert_array_equal(got, expected)
        assert not got.flags.writeable
    again = copy.view(300).select(["FAKE01", "FAKE00"]).matrix()
    np.testing.assert_array_equal(again, panel.view(300).matrix(symbols=["FAKE01", "FAKE00"]))


@pytest.mark.parametrize("cut", [1, 3, 4, 5, 6])
def test_starting_at_equals_a_panel_built_from_that_session(cut: int) -> None:
    days = sessions_in_range("XNYS", dt.date(2024, 1, 2), dt.date(2024, 1, 31))
    saturday = dt.date(2024, 1, 6)  # takes effect on the Monday, days[4]
    bars = {s: make_bars(days[0], days[-1], base=b) for s, b in (("FAKEA", 47), ("FAKEB", 90))}
    actions = {
        "FAKEA": make_actions(
            [(days[2], "dividend", 0.3), (saturday, "dividend", 0.7), (days[9], "split", 3.0)]
        ),
        "FAKEB": make_actions([(days[5], "split", 2.0), (days[5], "dividend", 0.9)]),
    }
    whole = MarketPanel.from_frames(bars, actions, days)
    built = MarketPanel.from_frames(bars, actions, days[cut:])
    trimmed = whole.starting_at(cut)
    assert whole.starting_at(0) is whole
    assert trimmed.sessions == built.sessions and trimmed.symbols == built.symbols
    for name in FIELDS:
        assert np.array_equal(trimmed.raw[name], built.raw[name], equal_nan=True)
        assert np.array_equal(trimmed.base[name], built.base[name], equal_nan=True)
        assert not trimmed.raw[name].flags.writeable and not trimmed.base[name].flags.writeable
    assert np.array_equal(trimmed.price_factor, built.price_factor)
    assert np.array_equal(trimmed.volume_factor, built.volume_factor)
    assert trimmed.events == built.events
    assert all(trimmed.session_index(d) == i for i, d in enumerate(built.sessions))
    subset = trimmed.subset(["FAKEB"])
    assert np.array_equal(subset.price_factor, built.subset(["FAKEB"]).price_factor)
