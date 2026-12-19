"""What the paper tables say.

A paper account is a frozen configuration run forward one real session at a
time. Its journal is the record of what the account did each day: fills, the
orders it queued with their reasons, positions, equity and the exact engine
state at the close. Entries are immutable; a recompute appends a new revision.
"""

from __future__ import annotations

import datetime as dt
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class AccountState(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"
    """Stops advancing; the journal stays readable and is never deleted."""


class SessionStatus(StrEnum):
    PENDING = "pending"
    WAITING_FOR_DATA = "waiting_for_data"
    """The day's bars have not been published yet; retried later."""
    DONE = "done"
    FAILED = "failed"


class EntryKind(StrEnum):
    LIVE = "live"
    """Run on the session's own evening, with the data of that day."""
    BACKFILL = "backfill"
    """Run later to catch up on a missed session (tagged, never passed off as live)."""
    RECOMPUTE = "recompute"
    """A new revision after the data under an earlier entry changed."""


class PaperAccount(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    colour: str
    config: dict[str, Any]
    """The frozen ``RunConfig`` as JSON; its price basis is ``raw_with_actions``."""
    config_hash: str
    source_run_id: str | None
    inception_date: dt.date
    initial_capital_cents: int
    calendar: str
    state: AccountState
    created_at: dt.datetime
    archived_at: dt.datetime | None


class JournalPayload(BaseModel):
    """The content of one journal entry, before it is stored."""

    model_config = ConfigDict(frozen=True)

    session_date: dt.date
    kind: EntryKind
    backfilled: bool = False
    fills: list[Any] = Field(default_factory=list)
    orders: list[Any] = Field(default_factory=list)
    """Orders queued for the next open, each with the reason behind it."""
    positions: list[Any] = Field(default_factory=list)
    equity: dict[str, Any] = Field(default_factory=dict)
    metrics: dict[str, Any] = Field(default_factory=dict)
    bars: dict[str, Any] = Field(default_factory=dict)
    """The bar values the session was computed from."""
    snapshot: dict[str, Any] = Field(default_factory=dict)
    """The ``EngineState`` after the session: tomorrow starts from it."""
    code_version: str
    data_revision_note: str | None = None


class JournalEntry(JournalPayload):
    """A stored entry. ``revision`` counts the versions of this account-day from 1."""

    id: int
    account_id: str
    revision: int
    snapshot_hash: str
    content_hash: str
    created_at: dt.datetime


class SessionRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    account_id: str
    session_date: dt.date
    status: SessionStatus
    attempts: int
    next_retry_at: dt.datetime | None
    reason: str | None
    updated_at: dt.datetime
