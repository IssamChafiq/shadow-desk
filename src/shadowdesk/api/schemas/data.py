from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from shadowdesk.data.quality import CheckStatus, QualityReport
from shadowdesk.data.schema import PriceBasis
from shadowdesk.data.symbols import normalize_symbol
from shadowdesk.data.universes import UniverseKind, UniverseSource
from shadowdesk.jobs.runner import JobState


class UniverseOut(BaseModel):
    name: str
    version: int
    versions: list[int] = Field(description="Every stored version of this universe.")
    kind: UniverseKind
    description: str
    symbols: list[str]
    pairs: list[tuple[str, str]]
    selection_date: dt.date | None
    created: dt.date
    source: UniverseSource
    notes: str
    survivorship_warning: str | None = Field(
        description="Set for universes holding individual stocks."
    )


class UniverseRef(BaseModel):
    name: str
    version: int


class SymbolCoverageOut(BaseModel):
    symbol: str
    provider: str | None = Field(description="Provider whose bars are read; null if not ingested.")
    first_date: dt.date | None
    last_date: dt.date | None
    bars: int
    years: float = Field(description="Span between first and last bar, in years.")
    last_ingested_at: dt.datetime | None
    quality: CheckStatus | None
    quality_checked_at: dt.datetime | None
    content_hash: str | None = Field(description="SHA-256 of the stored bars and actions.")
    up_to_date: bool = Field(description="True when the last completed session is stored.")


class CoverageResponse(BaseModel):
    universe: UniverseRef | None
    latest_session: dt.date | None
    items: list[SymbolCoverageOut]


class BarOut(BaseModel):
    session_date: dt.date
    open: float | None
    high: float | None
    low: float | None
    close: float | None
    volume: int | None


class ActionOut(BaseModel):
    ex_date: dt.date
    type: Literal["dividend", "split"]
    value: float = Field(description="Cash per share (dividend) or new shares per old (split).")


class AdjustmentNoteOut(BaseModel):
    ex_date: dt.date
    type: str
    value: float
    reason: str


class BarsResponse(BaseModel):
    symbol: str
    provider: str
    basis: PriceBasis
    bars: list[BarOut]
    actions: list[ActionOut]
    notes: list[AdjustmentNoteOut] = Field(
        description="Corporate actions that could not be applied (never skipped silently)."
    )


class RefreshRequest(BaseModel):
    """Refresh a whole universe or an explicit list of symbols (exactly one of the two)."""

    universe: str | None = None
    version: int | None = Field(default=None, ge=1)
    symbols: list[str] | None = Field(default=None, min_length=1, max_length=500)
    full: bool = Field(
        default=False,
        description="Re-download the whole history instead of appending new sessions.",
    )

    @field_validator("symbols")
    @classmethod
    def _symbols(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        cleaned = [normalize_symbol(s) for s in value]
        return list(dict.fromkeys(cleaned))

    @model_validator(mode="after")
    def _one_target(self) -> RefreshRequest:
        if (self.universe is None) == (self.symbols is None):
            raise ValueError("give either universe or symbols, not both")
        return self


class JobAccepted(BaseModel):
    job_id: str
    state: JobState


class QualityCounts(BaseModel):
    ok: int
    warn: int
    error: int


class QualityOverview(BaseModel):
    counts: QualityCounts
    reports: list[QualityReport]
