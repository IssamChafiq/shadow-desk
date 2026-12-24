"""Shared read models of paper accounts: the labels and figures every endpoint reports."""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from typing import Any

from shadowdesk.api.schemas.paper import (
    CorporateActionView,
    EquityPointOut,
    JournalEntryView,
    JournalPositionView,
    PaperAccountOut,
    SessionEquityView,
    SessionMetricsView,
    SkippedOrderView,
)
from shadowdesk.core.config import RunConfig
from shadowdesk.paper.models import JournalEntry, PaperAccount
from shadowdesk.paper.summary import equity_cents
from shadowdesk.runs.models import RunAssumptions
from shadowdesk.runs.service import _assumptions
from shadowdesk.services import Services


def dollars(cents: int | float) -> float:
    return float(cents) / 100.0


def assumptions_of(services: Services, account: PaperAccount) -> RunAssumptions:
    """Engine, price basis, costs, fill timing and trial count of the account's config."""
    config = RunConfig.model_validate(account.config)
    trials = services.runs.store.count_family(config.research_family)
    return _assumptions(config, trial_count=trials)


def journal(services: Services, account: PaperAccount) -> list[JournalEntry]:
    """Current revision of every journaled day, oldest first."""
    return services.paper.entries_between(account.id, account.inception_date, dt.date.max)


def account_out(
    services: Services, account: PaperAccount, entries: Sequence[JournalEntry] | None = None
) -> PaperAccountOut:
    days = list(entries) if entries is not None else journal(services, account)
    last = days[-1] if days else None
    equity = equity_cents(last) if last is not None else account.initial_capital_cents
    initial = account.initial_capital_cents
    return PaperAccountOut(
        id=account.id,
        name=account.name,
        colour=account.colour,
        state=account.state,
        calendar=account.calendar,
        inception_date=account.inception_date,
        initial_capital=dollars(initial),
        source_run_id=account.source_run_id,
        config_hash=account.config_hash,
        config=account.config,
        assumptions=assumptions_of(services, account),
        created_at=account.created_at,
        archived_at=account.archived_at,
        sessions=len(days),
        last_session=last.session_date if last is not None else None,
        equity=dollars(equity),
        total_return=(equity / initial - 1.0) if initial else 0.0,
    )


def equity_point(entry: JournalEntry) -> EquityPointOut:
    """One close of the equity curve, with the day's profit and loss as journaled."""
    return EquityPointOut(
        session=entry.session_date,
        equity=dollars(entry.equity["equity_cents"]),
        cash=dollars(entry.equity["cash_cents"]),
        backfilled=entry.backfilled,
        revision=entry.revision,
        daily_pnl=dollars(entry.metrics["equity_change_cents"]),
        daily_return=entry.metrics["daily_return"],
    )


def _equity_view(stored: Mapping[str, Any]) -> SessionEquityView:
    return SessionEquityView(
        session=stored["session"],
        equity=dollars(stored["equity_cents"]),
        cash=dollars(stored["cash_cents"]),
        gross_exposure=stored["gross_exposure"],
        net_exposure=stored["net_exposure"],
    )


def _position_view(stored: Mapping[str, Any]) -> JournalPositionView:
    return JournalPositionView(
        symbol=stored["symbol"],
        quantity=stored["quantity"],
        price=stored["price"],
        value=dollars(stored["value_cents"]),
        weight=stored["weight"],
    )


def _metrics_view(stored: Mapping[str, Any]) -> SessionMetricsView:
    """The day's deltas; ledger entries are left to the ledger endpoint."""
    return SessionMetricsView(
        equity_change=dollars(stored["equity_change_cents"]),
        daily_return=stored["daily_return"],
        total_return=stored.get("total_return"),
        trades=stored.get("trades"),
        commission=stored.get("commission"),
        slippage_cost=stored.get("slippage_cost"),
        warnings=stored.get("warnings", []),
        skipped_orders=[
            SkippedOrderView(**o["intent"], note=o["note"])
            for o in stored.get("skipped_orders", [])
        ],
        actions=[
            CorporateActionView(
                session=a["session"],
                symbol=a["symbol"],
                kind=a["kind"],
                value=a["value"],
                detail=a["detail"],
                cash=dollars(a["cash_cents"]),
            )
            for a in stored.get("actions", [])
        ],
    )


def entry_view(entry: JournalEntry) -> JournalEntryView:
    return JournalEntryView(
        revision=entry.revision,
        kind=entry.kind,
        backfilled=entry.backfilled,
        created_at=entry.created_at,
        fills=entry.fills,
        orders=entry.orders,
        positions=[_position_view(p) for p in entry.positions],
        equity=_equity_view(entry.equity),
        metrics=_metrics_view(entry.metrics),
        bars=entry.bars,
        code_version=entry.code_version,
        data_revision_note=entry.data_revision_note,
        content_hash=entry.content_hash,
        snapshot_hash=entry.snapshot_hash,
    )
