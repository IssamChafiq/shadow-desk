"""Request and response bodies of the paper-trading endpoints."""

from __future__ import annotations

import datetime as dt
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from shadowdesk.api.schemas.runs import RunRequest
from shadowdesk.core.types import Side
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
    daily_pnl: float = Field(
        description="Equity change since the previous close (the initial capital on the first "
        "session), in account currency."
    )
    daily_return: float = Field(description="Return on the previous close (0.01 = 1 %).")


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


class FillView(BaseModel):
    """One executed order, as journaled."""

    session: dt.date = Field(description="Day it filled.")
    decided_on: dt.date = Field(description="Close at which the order was decided.")
    symbol: str
    side: Side
    quantity: float = Field(description="Shares, always positive.")
    reference_price: float = Field(description="Market price filled against, per share.")
    fill_price: float = Field(description="Reference price plus slippage against us, per share.")
    commission: float = Field(description="In account currency.")
    slippage_cost: float = Field(
        description="|fill - reference| times quantity, in account currency."
    )
    reason: str


class OrderView(BaseModel):
    """An order queued for the next open; it is sized only when it fills."""

    decided_on: dt.date = Field(description="Close at which the order was decided.")
    symbol: str
    side: Side
    target_weight: float = Field(description="Fraction of equity wanted (0.5 = 50 %).")
    current_weight: float = Field(description="Fraction of equity held at the decision close.")
    reason: str
    est_quantity: float | None = Field(
        description="Estimated shares at the decision close; null without a usable price."
    )


class SessionEquityView(BaseModel):
    """The account at the session's close."""

    session: dt.date
    equity: float = Field(description="In account currency.")
    cash: float = Field(description="In account currency.")
    gross_exposure: float = Field(description="Long plus short value over equity (1 = 100 %).")
    net_exposure: float = Field(description="Long minus short value over equity (1 = 100 %).")


class JournalPositionView(BaseModel):
    """A holding marked at the session's close."""

    symbol: str
    quantity: float = Field(description="Shares, negative when short.")
    price: float = Field(description="Mark price per share.")
    value: float = Field(description="Market value, in account currency.")
    weight: float = Field(description="Value over equity (0.5 = 50 %).")


class BarValues(BaseModel):
    """As-traded bar the session was computed from; null marks a missing value."""

    open: float | None = None
    high: float | None = None
    low: float | None = None
    close: float | None = None
    volume: float | None = Field(default=None, description="Shares traded.")


class SkippedOrderView(OrderView):
    """An order due this session that did not trade."""

    note: str = Field(description="Why it did not trade.")


class CorporateActionView(BaseModel):
    """A corporate action applied to a held position."""

    session: dt.date
    symbol: str
    kind: str
    value: float | None = Field(description="Dividend per share or split ratio, by kind.")
    detail: str
    cash: float = Field(description="Cash it moved, in account currency.")


class SessionMetricsView(BaseModel):
    """The day's deltas. Older journals may lack all but the first two."""

    equity_change: float = Field(
        description="Equity change since the previous close, in account currency."
    )
    daily_return: float = Field(description="Return on the previous close (0.01 = 1 %).")
    total_return: float | None = Field(default=None, description="Since inception (0.01 = 1 %).")
    trades: int | None = Field(default=None, description="Orders filled.")
    commission: float | None = Field(default=None, description="In account currency.")
    slippage_cost: float | None = Field(default=None, description="In account currency.")
    warnings: list[str] = Field(default_factory=list)
    skipped_orders: list[SkippedOrderView] = Field(default_factory=list)
    actions: list[CorporateActionView] = Field(default_factory=list)


class JournalEntryView(BaseModel):
    """One stored revision of an account-day: what happened and why."""

    revision: int
    kind: EntryKind
    backfilled: bool
    created_at: dt.datetime
    fills: list[FillView]
    orders: list[OrderView] = Field(description="Queued for the next open, with reasons.")
    positions: list[JournalPositionView]
    equity: SessionEquityView
    metrics: SessionMetricsView
    bars: dict[str, BarValues] = Field(
        description="By symbol: the bar values the session was computed from."
    )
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


TodayState = Literal["done", "waiting_for_data", "failed", "not_run", "not_started"]


class TodayAccount(BaseModel):
    """Where one active account stands against its calendar's last completed session."""

    account_id: str
    name: str
    colour: str
    target: dt.date = Field(description="Last completed session of the account's calendar.")
    state: TodayState = Field(description="not_started: the target is before inception.")
    blocking_date: dt.date | None = Field(
        description="First session from inception through the target without a journal entry."
    )
    status: SessionStatusOut | None = Field(description="Run status of the blocking date.")
    missing: list[str] = Field(description="Symbols without bars on the blocking date.")
    latest: AccountSession | None = Field(
        description="The newest journaled day at or before the target."
    )
    latest_date: dt.date | None
    daily_pnl: float | None = Field(
        description="Equity change on latest_date, in account currency."
    )
    daily_return: float | None = Field(description="Return on latest_date (0.01 = 1 %).")


class TodayOut(BaseModel):
    accounts: list[TodayAccount] = Field(description="Active accounts only.")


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
