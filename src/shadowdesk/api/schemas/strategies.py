"""Schemas of the strategy library endpoints beyond the metadata (pairs screen)."""

from __future__ import annotations

import datetime as dt
import math
from typing import Any

from pydantic import BaseModel, Field


def finite(value: float) -> float | None:
    """JSON has no NaN or infinity: an undefined statistic is ``null``."""
    return value if math.isfinite(value) else None


class PairsScreenRequest(BaseModel):
    universe: str | None = Field(
        default=None, description="Screen this universe's candidate pairs (latest version)."
    )
    pairs: list[tuple[str, str]] | None = Field(
        default=None, description="Pairs (y, x) to screen instead of a universe's."
    )
    as_of: dt.date | None = Field(
        default=None, description="Screen on the sessions ending here (default: latest)."
    )
    params: dict[str, Any] = Field(
        default_factory=dict, description="pairs_coint parameters (formation, thresholds...)."
    )


class PairScreenOut(BaseModel):
    y: str
    x: str
    passed: bool = Field(description="Cointegrated and a tradable half-life on this session.")
    reasons: list[str]
    pvalue: float | None = Field(description="Engle-Granger p-value (MacKinnon).")
    tstat: float | None = Field(description="ADF t-statistic of the residual spread.")
    beta: float | None = Field(description="Hedge ratio of log y on log x.")
    half_life: float | None = Field(description="Sessions for a deviation to halve.")
    zscore: float | None = Field(description="Latest spread deviation in standard deviations.")
    sessions: int = Field(description="Complete sessions in the formation window.")


class PairsScreenOut(BaseModel):
    as_of: dt.date
    formation: int
    universe: str | None
    pairs: list[PairScreenOut]
