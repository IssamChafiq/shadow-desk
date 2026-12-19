"""The daily paper session end to end on offline data."""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Iterator
from dataclasses import dataclass

import numpy as np
import polars as pl
import pytest

from _support.market import Clock, FakeProvider, make_actions, make_bars, utc
from shadowdesk.core.config import RunConfig
from shadowdesk.core.execution import ExecutionConfig
from shadowdesk.core.money import to_cents
from shadowdesk.data.schema import PriceBasis
from shadowdesk.engines.base import EngineRequest
from shadowdesk.engines.reference import ReferenceEngine
from shadowdesk.paper import store as paper_store
from shadowdesk.paper.models import EntryKind, PaperAccount, SessionStatus
from shadowdesk.paper.session import (
    STALE_AFTER_RECOMPUTE,
    PaperSessionError,
    PaperSessionService,
)
from shadowdesk.paper.store import PaperStore
from shadowdesk.services import Services, build_services
from shadowdesk.settings import get_settings

D = dt.date
FIRST = D(2024, 3, 15)
LAST = D(2024, 3, 28)  # 10 sessions: Good Friday (03-28) is closed
NOW = utc(2024, 3, 28, 22)


def _wavy(frame: pl.DataFrame, phase: float) -> pl.DataFrame:
    """Scale each session's OHLC by one factor so the trend flips and orders appear."""
    factor = pl.Series(
        [1 + 0.03 * math.sin(i / 2.5 + phase) for i in range(frame.height)], dtype=pl.Float64
    )
    return frame.with_columns(
        [(pl.col(c) * factor).alias(c) for c in ("open", "high", "low", "close")]
    )


@dataclass
class Rig:
    services: Services
    store: PaperStore
    session: PaperSessionService
    provider: FakeProvider
    clock: Clock


@pytest.fixture
def rig(monkeypatch: pytest.MonkeyPatch) -> Iterator[Rig]:
    start, end = D(2023, 6, 1), D(2024, 3, 28)
    provider = FakeProvider(
        bars={
            "FAKEA": _wavy(make_bars(start, end, base=50), 0.0),
            "FAKEB": _wavy(make_bars(start, end, base=80, drift=-0.0004), 1.5),
        },
        actions={"FAKEA": make_actions([(D(2024, 3, 20), "dividend", 0.4)])},
    )
    clock = Clock(NOW)
    services = build_services(get_settings(), providers=lambda: [provider], clock=clock)
    # Accounts are stamped with the wall clock; make them "created" on the fixture's day.
    monkeypatch.setattr(paper_store, "_now", lambda: clock())
    store = PaperStore(services.db)
    session = PaperSessionService(store=store, runs=services.runs, data=services.data, clock=clock)
    services.data.ingestor().refresh_many(["FAKEA", "FAKEB"])
    yield Rig(services, store, session, provider, clock)
    services.close()


def _config(**over: object) -> RunConfig:
    base: dict[str, object] = {
        "strategy": "sma_cross",
        "params": {"fast": 3, "slow": 8},
        "symbols": ["FAKEA", "FAKEB"],
        "start": FIRST,
        "end": LAST,
        "price_basis": PriceBasis.RAW_WITH_ACTIONS,
        "benchmark": None,
    }
    return RunConfig.model_validate({**base, **over})


def _account(rig: Rig, **over: object) -> PaperAccount:
    return rig.store.create_account(name="Test", config=_config(**over))


def test_catch_up_journals_ten_sessions_and_rerun_is_a_noop(rig: Rig) -> None:
    account = _account(rig)
    results = rig.session.run_until(account.id)
    assert len(results) == 10 and all(r.created for r in results)
    entries = rig.store.entries_between(account.id, FIRST, LAST)
    assert entries[0].session_date == FIRST and len(entries) == 10
    assert all(e.revision == 1 and e.snapshot for e in entries)
    assert any(e.bars for e in entries)
    assert entries[-1].kind is EntryKind.LIVE and not entries[-1].backfilled
    assert entries[0].kind is EntryKind.BACKFILL and entries[0].backfilled
    assert any(e.fills for e in entries)

    again = rig.session.run_until(account.id)
    assert again == []
    same = rig.session.run_session(account.id, LAST)
    assert not same.created and same.entry == entries[-1]
    after = rig.store.entries_between(account.id, FIRST, LAST, all_revisions=True)
    assert [(e.id, e.content_hash, e.snapshot_hash) for e in after] == [
        (e.id, e.content_hash, e.snapshot_hash) for e in entries
    ]


def test_orders_queued_for_tomorrow_carry_their_reasons(rig: Rig) -> None:
    account = _account(rig)
    rig.session.run_until(account.id)
    queued = [o for e in rig.store.entries_between(account.id, FIRST, LAST) for o in e.orders]
    assert queued and all(o["reason"] for o in queued)


def test_equity_matches_a_reference_backtest(rig: Rig) -> None:
    account = _account(rig)
    rig.session.run_until(account.id)
    journal = [e.equity["equity_cents"] for e in rig.store.entries_between(account.id, FIRST, LAST)]

    prepared = rig.session.prepare(account, LAST)
    panel = rig.services.runs.load_panel(
        prepared.symbols, prepared.calendar, prepared.warmup_start, LAST
    )
    result = ReferenceEngine().run(
        EngineRequest(
            panel=panel,
            strategy=prepared.strategy,
            params=prepared.params,
            execution=ExecutionConfig.model_validate(prepared.config.execution),
            price_basis=PriceBasis.RAW_WITH_ACTIONS,
            initial_capital_cents=to_cents(prepared.config.initial_capital),
            start_index=panel.session_index(prepared.sessions[0]),
        )
    )
    assert journal == [p.equity_cents for p in result.equity]
    assert np.isfinite(journal).all()


def test_missing_bar_waits_and_resumes(rig: Rig) -> None:
    account = _account(rig, start=D(2024, 3, 26))
    # FAKEB has no bar on the last session yet.
    store = rig.services.data.store
    full = store.read_raw_bars("FAKEB", "fakeprov")
    store.write_bars("fakeprov", "FAKEB", full.filter(pl.col("session_date") < LAST))
    results = rig.session.run_until(account.id)
    assert [r.status for r in results] == [
        SessionStatus.DONE,
        SessionStatus.DONE,
        SessionStatus.WAITING_FOR_DATA,
    ]
    waiting = results[-1]
    assert waiting.missing == ("FAKEB",) and waiting.entry is None
    assert rig.store.latest_entry(account.id, LAST) is None
    record = rig.store.get_session(account.id, LAST)
    assert record is not None and record.status is SessionStatus.WAITING_FOR_DATA
    assert record.attempts == 1

    store.write_bars("fakeprov", "FAKEB", full)
    resumed = rig.session.run_until(account.id)
    assert [r.status for r in resumed] == [SessionStatus.DONE] and resumed[0].created
    done = rig.store.get_session(account.id, LAST)
    assert done is not None and done.status is SessionStatus.DONE


def test_recompute_adds_a_revision_and_flags_later_days(rig: Rig) -> None:
    account = _account(rig)
    rig.session.run_until(account.id)
    fifth = rig.store.entries_between(account.id, FIRST, LAST)[4].session_date

    identical = rig.session.recompute(account.id, fifth)
    assert identical.revision == 2 and identical.kind is EntryKind.RECOMPUTE
    assert "identical" in (identical.data_revision_note or "")
    assert rig.session.stale_sessions(account.id) == []

    # A revised price on that day changes the state later days started from.
    store = rig.services.data.store
    bars = store.read_raw_bars("FAKEA", "fakeprov")
    on_day = pl.col("session_date") == fifth
    revised = bars.with_columns(
        [
            pl.when(on_day).then(pl.col(c) * 0.5).otherwise(pl.col(c)).alias(c)
            for c in ("open", "high", "low", "close")
        ]
    )
    store.write_bars("fakeprov", "FAKEA", revised)
    third = rig.session.recompute(account.id, fifth)
    assert third.revision == 3 and "changed" in (third.data_revision_note or "")

    assert rig.store.latest_entry(account.id, fifth) == third
    history = rig.store.entries_between(account.id, fifth, fifth, all_revisions=True)
    assert [e.revision for e in history] == [1, 2, 3]
    assert history[0].content_hash != third.content_hash  # revision 1 still readable, unchanged

    stale = rig.session.stale_sessions(account.id)
    later = [e.session_date for e in rig.store.entries_between(account.id, FIRST, LAST)]
    assert stale == [d for d in later if d > fifth]
    record = rig.store.get_session(account.id, stale[0])
    assert record is not None and record.reason == STALE_AFTER_RECOMPUTE
    assert all(
        e.revision == 1
        for e in rig.store.entries_between(account.id, fifth + dt.timedelta(days=1), LAST)
    )

    with pytest.raises(PaperSessionError):
        rig.session.recompute(account.id, D(2024, 1, 3))


def test_backfill_tagging_follows_creation_date(rig: Rig) -> None:
    # Created on the last session's evening, inception in the past: every earlier
    # session is a backfill, the last one is live.
    account = _account(rig)
    rig.session.run_until(account.id)
    entries = rig.store.entries_between(account.id, FIRST, LAST)
    assert all(e.backfilled for e in entries[:-1])
    assert entries[-1].kind is EntryKind.LIVE and not entries[-1].backfilled

    # An account created before the last sessions only backfills what it missed.
    rig.clock.now = utc(2024, 3, 21, 22)
    young = _account(rig, start=D(2024, 3, 20))
    rig.session.run_until(young.id, D(2024, 3, 20))
    rig.clock.now = NOW
    rig.session.run_until(young.id)
    tagged = {e.session_date: e for e in rig.store.entries_between(young.id, D(2024, 3, 20), LAST)}
    assert tagged[D(2024, 3, 20)].backfilled  # before the account existed
    assert tagged[D(2024, 3, 22)].kind is EntryKind.BACKFILL  # missed, caught up later
    assert tagged[LAST].kind is EntryKind.LIVE and not tagged[LAST].backfilled


def test_lookahead_guard_panel_ends_on_the_session(rig: Rig) -> None:
    account = _account(rig)
    prepared = rig.session.prepare(account, D(2024, 3, 20))
    panel = rig.services.runs.load_panel(
        prepared.symbols, prepared.calendar, prepared.warmup_start, D(2024, 3, 20)
    )
    assert panel.sessions[-1] == D(2024, 3, 20)
    # The store holds later bars, none reaches the panel.
    assert (
        rig.services.data.store.get_bars("FAKEA", basis=PriceBasis.RAW_WITH_ACTIONS)
        .bars["session_date"]
        .max()
        == LAST
    )


def test_archived_accounts_do_not_advance(rig: Rig) -> None:
    account = _account(rig)
    rig.session.run_until(account.id, D(2024, 3, 18))
    rig.store.archive_account(account.id)
    assert rig.session.run_until(account.id) == []
    with pytest.raises(PaperSessionError):
        rig.session.run_session(account.id, D(2024, 3, 19))


def test_run_all_ingests_then_catches_up(rig: Rig) -> None:
    account = _account(rig)
    out = rig.session.run_all()
    assert len(out[account.id]) == 10
    assert rig.session.run_all()[account.id] == []
