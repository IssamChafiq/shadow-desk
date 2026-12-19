"""DataView: point-in-time reads and the look-ahead guard."""

from __future__ import annotations

import datetime as dt

import numpy as np
import pytest

from _support.market import make_actions
from _support.panels import TOY_DAYS, synthetic_market, toy_panel, truncate
from shadowdesk.core.dataview import LookAheadError, MarketPanel
from shadowdesk.data.adjust import back_adjust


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
