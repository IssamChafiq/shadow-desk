"""Paper summaries on hand-built journal entries: leaderboard, streaks, events, revision diff."""

from __future__ import annotations

import datetime as dt
from typing import Any

import polars as pl
import pytest

from shadowdesk.core.config import RunConfig
from shadowdesk.data.schema import PriceBasis
from shadowdesk.paper.models import (
    AccountState,
    EntryKind,
    JournalEntry,
    PaperAccount,
    SessionStatus,
)
from shadowdesk.paper.notify import NotificationStore, SessionNotifier
from shadowdesk.paper.session import SessionResult
from shadowdesk.paper.store import PaperStore
from shadowdesk.paper.summary import (
    EventKind,
    Period,
    data_revision_diff,
    leaderboard,
    notable_events,
    streaks,
)

D = dt.date
CAPITAL = 10_000_000


def _account(name: str = "A", account_id: str = "a1") -> PaperAccount:
    return PaperAccount(
        id=account_id,
        name=name,
        colour="#000000",
        config={},
        config_hash="h",
        source_run_id=None,
        inception_date=D(2024, 1, 2),
        initial_capital_cents=CAPITAL,
        calendar="XNYS",
        state=AccountState.ACTIVE,
        created_at=dt.datetime(2024, 1, 2, tzinfo=dt.UTC),
        archived_at=None,
    )


def _entries(
    equities: list[int],
    start: dt.date = dt.date(2024, 1, 2),
    *,
    positions: list[list[dict[str, Any]]] | None = None,
    fills: list[list[dict[str, Any]]] | None = None,
    bars: dict[str, Any] | None = None,
) -> list[JournalEntry]:
    out: list[JournalEntry] = []
    previous = CAPITAL
    day = start
    for i, equity in enumerate(equities):
        while day.weekday() >= 5:
            day += dt.timedelta(days=1)
        out.append(
            JournalEntry(
                session_date=day,
                kind=EntryKind.LIVE,
                equity={"equity_cents": equity},
                metrics={"equity_change_cents": equity - previous},
                positions=positions[i] if positions else [],
                fills=fills[i] if fills else [],
                bars=bars or {},
                code_version="t",
                id=i + 1,
                account_id="a1",
                revision=1,
                snapshot_hash="s",
                content_hash="c",
                created_at=dt.datetime(2024, 1, 2, tzinfo=dt.UTC),
            )
        )
        previous = equity
        day += dt.timedelta(days=1)
    return out


def test_leaderboard_periods_and_ranking() -> None:
    # 2024-01-02 .. 2024-02-02: 24 sessions; equity rises 1%/day on A, falls on B.
    a = _entries([int(CAPITAL * 1.01**i) for i in range(1, 25)])
    b = _entries([int(CAPITAL * 0.99**i) for i in range(1, 25)])
    as_of = a[-1].session_date
    assert as_of.month == 2
    rows = leaderboard([(_account("B", "b1"), b), (_account("A"), a)], Period.ITD, as_of)
    assert [r.name for r in rows] == ["A", "B"]
    top = rows[0]
    assert top.sessions == 24 and top.start_equity_cents == CAPITAL
    assert top.return_pct == pytest.approx(1.01**24 - 1, rel=1e-6)
    assert top.pnl_cents == top.end_equity_cents - CAPITAL
    assert (top.drawdown == 0.0 and top.sharpe is None) or top.sharpe is not None
    assert rows[1].drawdown == pytest.approx(0.99**24 - 1, rel=1e-4)

    today = leaderboard([(_account(), a)], Period.TODAY, as_of)[0]
    assert today.sessions == 1
    assert today.start_equity_cents == a[-2].equity["equity_cents"]
    assert today.return_pct == pytest.approx(0.01, rel=1e-3)

    mtd = leaderboard([(_account(), a)], Period.MTD, as_of)[0]
    in_feb = [e for e in a if e.session_date.month == 2]
    assert mtd.sessions == len(in_feb)
    assert mtd.start_equity_cents == a[len(a) - len(in_feb) - 1].equity["equity_cents"]
    ytd = leaderboard([(_account(), a)], Period.YTD, as_of)[0]
    assert ytd.start_equity_cents == CAPITAL and ytd.sessions == 24


def test_leaderboard_account_without_entries() -> None:
    row = leaderboard([(_account(), [])], Period.ITD, D(2024, 3, 1))[0]
    assert row.sessions == 0 and row.pnl_cents == 0 and row.as_of is None


def test_leaderboard_sharpe_and_drawdown_exact() -> None:
    entries = _entries([10_100_000, 9_999_000, 10_200_000])
    row = leaderboard([(_account(), entries)], Period.ITD, entries[-1].session_date)[0]
    assert row.sharpe is not None
    assert row.drawdown == pytest.approx(9_999_000 / 10_100_000 - 1)


def test_streaks() -> None:
    entries = _entries([CAPITAL + x for x in (10, 20, 30, 20, 10, 20, 30, 40)])
    s = streaks(entries)
    assert (s.current_direction, s.current_length) == ("up", 3)
    assert s.longest_up == 3 and s.longest_down == 2
    flat = streaks(_entries([CAPITAL + 10, CAPITAL + 10]))
    assert flat.current_direction == "flat" and flat.current_length == 0
    assert streaks([]).current_length == 0


def test_new_equity_high_only_when_above_prior_peak() -> None:
    kinds = lambda eq: [e.kind for e in notable_events(_entries(eq), CAPITAL)]  # noqa: E731
    assert EventKind.NEW_EQUITY_HIGH in kinds([CAPITAL + 10, CAPITAL + 5, CAPITAL + 20])
    assert EventKind.NEW_EQUITY_HIGH not in kinds([CAPITAL + 10, CAPITAL + 5, CAPITAL + 8])
    assert EventKind.NEW_EQUITY_HIGH not in kinds([CAPITAL + 10])  # no history to beat


def test_drawdown_crossing_fires_once_per_threshold() -> None:
    def day(eq: list[int]) -> list[Any]:
        return [
            e for e in notable_events(_entries(eq), CAPITAL) if e.kind is EventKind.DRAWDOWN_CROSSED
        ]

    assert len(day([CAPITAL, 9_600_000, 9_400_000])) == 1  # -6%: crosses 5% only
    assert len(day([CAPITAL, 9_600_000, 8_900_000])) == 2  # -11%: crosses 5% and 10%
    assert day([CAPITAL, 9_400_000, 9_300_000]) == []  # already below 5% yesterday
    custom = notable_events(_entries([CAPITAL, 9_800_000]), CAPITAL, drawdown_thresholds=(0.01,))
    assert any(e.kind is EventKind.DRAWDOWN_CROSSED for e in custom)


def test_largest_mover_uses_price_move_not_trades() -> None:
    pos = [
        [{"symbol": "AAA", "value_cents": 1_000_000}, {"symbol": "BBB", "value_cents": 500_000}],
        [{"symbol": "AAA", "value_cents": 1_020_000}, {"symbol": "BBB", "value_cents": 1_500_000}],
    ]
    # BBB grew 1,000,000 but 9,500.00 of it was a buy: only +500.00 is price move.
    fills = [[], [{"symbol": "BBB", "side": "buy", "quantity": 95.0, "fill_price": 100.0}]]
    entries = _entries([CAPITAL, CAPITAL + 60_000], positions=pos, fills=fills)
    movers = [e for e in notable_events(entries, CAPITAL) if e.kind is EventKind.LARGEST_MOVER]
    assert len(movers) == 1
    assert movers[0].symbol == "BBB" and movers[0].value == pytest.approx(50_000)


def test_data_revision_diff_reports_changed_fields_only() -> None:
    bar = {"open": 10.0, "high": 11.0, "low": 9.0, "close": 10.5, "volume": 1000.0}
    entries = _entries([CAPITAL], bars={"AAA": bar, "BBB": bar})
    day = entries[0].session_date

    def current(symbol: str, d: dt.date) -> dict[str, float] | None:
        assert d == day
        if symbol == "AAA":
            return {**bar, "close": 10.75}
        return None  # BBB bar vanished

    diffs = data_revision_diff(entries, current)
    aaa = [d for d in diffs if d.symbol == "AAA"]
    assert [(d.field, d.old, d.new) for d in aaa] == [("close", 10.5, 10.75)]
    assert {d.field for d in diffs if d.symbol == "BBB"} == set(bar)
    assert all(d.new is None for d in diffs if d.symbol == "BBB")
    assert data_revision_diff(entries, lambda s, d: bar) == []


class _FakeMarket:
    def __init__(self, bar: dict[str, float]) -> None:
        self.bar = bar

    def primary_provider(self, symbol: str) -> str:
        return "fake"

    def query_bars(self, symbol: str, provider: str, start: dt.date, end: dt.date) -> pl.DataFrame:
        return pl.DataFrame({"session_date": [start], **{k: [v] for k, v in self.bar.items()}})


def test_notifier_writes_rows_for_each_outcome(store: PaperStore) -> None:
    config = RunConfig.model_validate(
        {
            "strategy": "buy_and_hold",
            "symbols": ["FAKEA"],
            "start": D(2024, 1, 2),
            "end": D(2024, 6, 28),
            "price_basis": PriceBasis.RAW_WITH_ACTIONS,
        }
    )
    account = store.create_account(name="Acct", config=config)
    notes = NotificationStore(store.db)
    bar = {"open": 10.0, "high": 11.0, "low": 9.0, "close": 10.5, "volume": 1000.0}
    market = _FakeMarket({**bar, "close": 10.6})
    notifier = SessionNotifier(paper=store, notifications=notes, market=market)  # type: ignore[arg-type]

    day1, day2 = D(2024, 1, 2), D(2024, 1, 3)
    from shadowdesk.paper.models import JournalPayload

    def payload(day: dt.date, equity: int) -> JournalPayload:
        return JournalPayload(
            session_date=day,
            kind=EntryKind.LIVE,
            equity={"equity_cents": equity},
            metrics={"equity_change_cents": 1},
            bars={"FAKEA": bar},
            snapshot={"x": 1},
            code_version="t",
        )

    store.append_entry(account.id, payload(day1, 10_000_100))
    entry2 = store.append_entry(account.id, payload(day2, 10_000_500))
    live = notifier.on_result(
        account, SessionResult(account.id, day2, SessionStatus.DONE, entry2, True)
    )
    titles = [n.title for n in live]
    assert any("done" in t for t in titles)
    assert any("New equity high" in t for t in titles)
    assert any("data revised" in t for t in titles)
    revised = next(n for n in live if "data revised" in n.title)
    assert "close: 10.5 -> 10.6" in revised.body

    assert (
        notifier.on_result(
            account, SessionResult(account.id, day2, SessionStatus.DONE, entry2, False)
        )
        == []
    )
    failed = notifier.on_result(
        account, SessionResult(account.id, day2, SessionStatus.FAILED, reason="boom")
    )
    waiting = notifier.on_result(
        account,
        SessionResult(account.id, day2, SessionStatus.WAITING_FOR_DATA, missing=("FAKEA",)),
    )
    assert failed[0].level == "error" and "boom" in failed[0].body
    assert waiting[0].level == "warning" and "FAKEA" in waiting[0].body

    assert notes.unread_count() == len(live) + 2
    assert notes.mark_read([live[0].id]) == 1
    assert notes.unread_count() == len(live) + 1
    assert notes.mark_read() == len(live) + 1
    assert notes.recent(unread_only=True) == []
