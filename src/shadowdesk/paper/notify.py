"""In-app notifications for the daily paper session.

The notifier turns what a session did into short rows in ``notifications``:
session done, failed or waiting for data, a notable event, or a data revision
under past entries. It only reads the journal and the bar store; nothing it
finds changes an entry. Desktop notifications and the AI brief are deferred
(``features.ai`` is off), so the brief is a no-op hook.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, insert, select, update

from shadowdesk.data.store import MarketDataStore
from shadowdesk.db.engine import Database
from shadowdesk.db.models import NotificationRow
from shadowdesk.paper.models import JournalEntry, PaperAccount, SessionStatus
from shadowdesk.paper.session import SessionResult
from shadowdesk.paper.store import PaperStore
from shadowdesk.paper.summary import (
    DEFAULT_DRAWDOWN_THRESHOLDS,
    BarDiff,
    data_revision_diff,
    notable_events,
)

INFO, WARNING, ERROR = "info", "warning", "error"
MAX_DIFFS_IN_BODY = 5


@dataclass(frozen=True, slots=True)
class Notification:
    id: int
    created_at: dt.datetime
    level: str
    title: str
    body: str
    account_id: str | None
    session_date: dt.date | None
    read_at: dt.datetime | None


def _notification(row: Any) -> Notification:
    return Notification(
        id=row.id,
        created_at=row.created_at,
        level=row.level,
        title=row.title,
        body=row.body,
        account_id=row.account_id,
        session_date=row.session_date,
        read_at=row.read_at,
    )


class NotificationStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    def add(
        self,
        *,
        level: str,
        title: str,
        body: str,
        account_id: str | None = None,
        session_date: dt.date | None = None,
        now: dt.datetime | None = None,
    ) -> Notification:
        created = now or dt.datetime.now(dt.UTC)
        with self.db.write() as conn:
            result = conn.execute(
                insert(NotificationRow).values(
                    created_at=created,
                    level=level,
                    title=title[:200],
                    body=body,
                    account_id=account_id,
                    session_date=session_date,
                )
            )
            new_id = int(result.inserted_primary_key[0])  # type: ignore[index]
            row = conn.execute(select(NotificationRow).where(NotificationRow.id == new_id)).one()
        return _notification(row)

    def recent(self, *, unread_only: bool = False, limit: int = 100) -> list[Notification]:
        query = select(NotificationRow).order_by(NotificationRow.id.desc()).limit(limit)
        if unread_only:
            query = query.where(NotificationRow.read_at.is_(None))
        with self.db.read() as conn:
            return [_notification(r) for r in conn.execute(query)]

    def get(self, notification_id: int) -> Notification | None:
        with self.db.read() as conn:
            row = conn.execute(
                select(NotificationRow).where(NotificationRow.id == notification_id)
            ).one_or_none()
        return None if row is None else _notification(row)

    def unread_count(self) -> int:
        with self.db.read() as conn:
            return int(
                conn.execute(
                    select(func.count())
                    .select_from(NotificationRow)
                    .where(NotificationRow.read_at.is_(None))
                ).scalar_one()
            )

    def mark_read(self, ids: Sequence[int] | None = None, *, now: dt.datetime | None = None) -> int:
        """Mark the given notifications (all if ``ids`` is None) read; returns how many changed."""
        stamp = now or dt.datetime.now(dt.UTC)
        stmt = update(NotificationRow).where(NotificationRow.read_at.is_(None))
        if ids is not None:
            stmt = stmt.where(NotificationRow.id.in_(list(ids)))
        with self.db.write() as conn:
            return int(conn.execute(stmt.values(read_at=stamp)).rowcount)


def ai_brief(account: PaperAccount, entry: JournalEntry) -> str | None:
    """Hook for an AI-written daily brief. Off until ``features.ai`` ships (no-op)."""
    return None


def _describe(diffs: Sequence[BarDiff]) -> str:
    lines = [
        f"{d.symbol} {d.session_date} {d.field}: {d.old} -> {d.new}"
        for d in diffs[:MAX_DIFFS_IN_BODY]
    ]
    extra = len(diffs) - MAX_DIFFS_IN_BODY
    if extra > 0:
        lines.append(f"... and {extra} more")
    return "\n".join(lines)


class SessionNotifier:
    """Writes the notifications that follow a session result."""

    def __init__(
        self,
        *,
        paper: PaperStore,
        notifications: NotificationStore,
        market: MarketDataStore,
        drawdown_thresholds: Sequence[float] = DEFAULT_DRAWDOWN_THRESHOLDS,
    ) -> None:
        self.paper = paper
        self.notifications = notifications
        self.market = market
        self.drawdown_thresholds = tuple(drawdown_thresholds)

    def current_bars(self, symbol: str, session_date: dt.date) -> Mapping[str, Any] | None:
        """The bar the store holds now for (symbol, date), as raw OHLCV."""
        provider = self.market.primary_provider(symbol)
        if provider is None:
            return None
        frame = self.market.query_bars(symbol, provider, session_date, session_date)
        return None if frame.is_empty() else frame.row(0, named=True)

    def revision_diffs(self, account: PaperAccount, before: dt.date) -> list[BarDiff]:
        """Bars under entries before ``before`` that the store now reports differently."""
        entries = self.paper.entries_between(account.id, account.inception_date, before)
        return data_revision_diff(
            [e for e in entries if e.session_date < before], self.current_bars
        )

    def on_result(self, account: PaperAccount, result: SessionResult) -> list[Notification]:
        """Notifications for one session result; a re-run no-op writes none."""
        day = result.session_date
        out: list[Notification] = []

        def add(level: str, title: str, body: str) -> None:
            out.append(
                self.notifications.add(
                    level=level, title=title, body=body, account_id=account.id, session_date=day
                )
            )

        if result.status is SessionStatus.FAILED:
            add(ERROR, f"{account.name}: session failed", result.reason or "unknown error")
        elif result.status is SessionStatus.WAITING_FOR_DATA:
            add(
                WARNING,
                f"{account.name}: waiting for data",
                result.reason or "bars missing: " + ", ".join(result.missing),
            )
        elif result.status is SessionStatus.DONE and result.created and result.entry is not None:
            entry = result.entry
            add(
                INFO,
                f"{account.name}: session {day} done",
                f"Equity {int(entry.equity['equity_cents']) / 100:,.2f}, "
                f"{len(entry.fills)} fills, {len(entry.orders)} orders queued.",
            )
            history = self.paper.entries_between(account.id, account.inception_date, day)
            for event in notable_events(
                history,
                account.initial_capital_cents,
                drawdown_thresholds=self.drawdown_thresholds,
            ):
                add(INFO, f"{account.name}: {event.title}", event.detail)
            diffs = self.revision_diffs(account, day)
            if diffs:
                add(
                    WARNING,
                    f"{account.name}: data revised under {len({d.session_date for d in diffs})} "
                    "past sessions",
                    _describe(diffs),
                )
            brief = ai_brief(account, entry)
            if brief:
                add(INFO, f"{account.name}: daily brief", brief)
        return out
