"""Shared read models of paper accounts: the labels and figures every endpoint reports."""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence

from shadowdesk.api.schemas.paper import JournalEntryView, PaperAccountOut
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


def entry_view(entry: JournalEntry) -> JournalEntryView:
    return JournalEntryView(
        revision=entry.revision,
        kind=entry.kind,
        backfilled=entry.backfilled,
        created_at=entry.created_at,
        fills=entry.fills,
        orders=entry.orders,
        positions=entry.positions,
        equity=entry.equity,
        metrics=entry.metrics,
        bars=entry.bars,
        code_version=entry.code_version,
        data_revision_note=entry.data_revision_note,
        content_hash=entry.content_hash,
        snapshot_hash=entry.snapshot_hash,
    )
