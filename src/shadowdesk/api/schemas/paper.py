"""Request and response bodies of the paper-trading endpoints."""

from __future__ import annotations

import datetime as dt
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from shadowdesk.api.schemas.runs import RunRequest
from shadowdesk.paper.models import AccountState, EntryKind, SessionStatus
from shadowdesk.paper.summary import EventKind, Period
from shadowdesk.runs.models import RunAssumptions


class PaperAccountCreate(BaseModel):
    """Promote to paper: a stored run or a config, run forward from the inception date.

    Exactly one of ``run_id`` and ``config``. Either must use the
    ``raw_with_actions`` price basis and trade on a single exchange calendar.
    A stored run on another basis is promoted only when ``price_basis`` asks
    for the change: the account then trades prices the run did not see.
    """

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=80)
    colour: str = Field(default="#4f46e5", pattern=r"^#[0-9a-fA-F]{6}$")
    inception_date: dt.date
    initial_capital: float = Field(default=100_000.0, gt=0, le=1e12)
    run_id: str | None = Field(default=None, description="Promote this stored run's config.")
    config: RunRequest | None = Field(default=None, description="Or promote an explicit config.")
    price_basis: Literal["raw_with_actions"] | None = Field(
        default=None,
        description="With run_id only: trade the stored run's config on this price basis.",
    )


class PaperAccountPatch(BaseModel):
    """Only the label and colour change; the configuration is frozen."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=80)
    colour: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")


class PaperAccountOut(BaseModel):
    id: str
    name: str
    colour: str
    state: AccountState
    calendar: str
    inception_date: dt.date
    initial_capital: float
    source_run_id: str | None
    config_hash: str
    config: dict[str, Any] = Field(description="The frozen run configuration.")
    assumptions: RunAssumptions = Field(
        description="Engine, price basis, costs, fill timing and trial count."
    )
    created_at: dt.datetime
    archived_at: dt.datetime | None
    sessions: int = Field(description="Journaled sessions.")
    last_session: dt.date | None
    equity: float = Field(description="Equity at the last journaled close (capital if none).")
    total_return: float = Field(description="Since inception (0.01 = 1 %).")


class PaperAccountCreated(BaseModel):
    account: PaperAccountOut
    job_id: str | None = Field(
        description="Backfill job, queued when the inception date is in the past."
    )


class EquityPointOut(BaseModel):
    session: dt.date
    equity: float
    cash: float
    backfilled: bool = Field(description="Computed later than its own evening (catch-up).")
    revision: int


class EquitySegment(BaseModel):
    kind: Literal["backfill", "live"]
    start: dt.date
    end: dt.date
    sessions: int


class PaperEquity(BaseModel):
    account_id: str
    initial_capital: float
    points: list[EquityPointOut]
    segments: list[EquitySegment] = Field(
        description="Consecutive runs of backfilled and live sessions."
    )
    assumptions: RunAssumptions


class SessionRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    accounts: list[str] | None = Field(default=None, description="Default: every active account.")


class RecomputeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: str
    date: dt.date


class JournalEntryView(BaseModel):
    """One stored revision of an account-day: what happened and why."""

    revision: int
    kind: EntryKind
    backfilled: bool
    created_at: dt.datetime
    fills: list[dict[str, Any]]
    orders: list[dict[str, Any]] = Field(description="Queued for the next open, with reasons.")
    positions: list[dict[str, Any]]
    equity: dict[str, Any]
    metrics: dict[str, Any]
    bars: dict[str, Any] = Field(description="The bar values the session was computed from.")
    code_version: str
    data_revision_note: str | None
    content_hash: str
    snapshot_hash: str


class BarChange(BaseModel):
    symbol: str
    field: str
    old: float | None
    new: float | None


class RevisionDiff(BaseModel):
    """What changed between two revisions of the same account-day."""

    from_revision: int
    to_revision: int
    equity_before: float
    equity_after: float
    changed: list[str] = Field(description="Sections whose content differs.")
    bar_changes: list[BarChange]


class SessionStatusOut(BaseModel):
    status: SessionStatus
    reason: str | None
    attempts: int
    next_retry_at: dt.datetime | None
    stale: bool = Field(description="Computed from a state a later recompute replaced.")


class StreakOut(BaseModel):
    current_direction: str
    current_length: int
    longest_up: int
    longest_down: int


class NotableEventOut(BaseModel):
    kind: EventKind
    session: dt.date
    title: str
    detail: str
    symbol: str | None
    value: float | None


class AccountSession(BaseModel):
    """One account on one day."""

    account_id: str
    name: str
    colour: str
    assumptions: RunAssumptions
    status: SessionStatusOut | None = Field(description="Null when no run was attempted.")
    entry: JournalEntryView | None = Field(description="The current (highest) revision.")
    revisions: int
    streaks: StreakOut
    events: list[NotableEventOut]


class SessionDay(BaseModel):
    date: dt.date | None
    accounts: list[AccountSession]


class AccountSessionDetail(AccountSession):
    all_revisions: list[JournalEntryView]
    diffs: list[RevisionDiff]
    data_changes: list[BarChange] = Field(
        description="Stored bars that no longer match what the current revision used."
    )


class SessionDetail(BaseModel):
    date: dt.date
    accounts: list[AccountSessionDetail]


class LeaderboardRowOut(BaseModel):
    account_id: str
    name: str
    colour: str
    period: Period
    sessions: int
    start_equity: float
    end_equity: float
    pnl: float
    return_pct: float = Field(description="0.01 = 1 %.")
    drawdown: float = Field(description="Worst fall from a running peak (negative).")
    sharpe: float | None
    as_of: dt.date | None
    assumptions: RunAssumptions


class Leaderboard(BaseModel):
    period: Period
    as_of: dt.date
    rows: list[LeaderboardRowOut]


class NotificationOut(BaseModel):
    id: int
    created_at: dt.datetime
    level: str
    title: str
    body: str
    account_id: str | None
    session: dt.date | None
    read_at: dt.datetime | None


class NotificationList(BaseModel):
    unread: int
    items: list[NotificationOut]
