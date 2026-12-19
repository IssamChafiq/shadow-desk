"""Run configuration: everything needed to reproduce a backtest.

A :class:`RunConfig` is frozen and hashed. Two runs with the same hash and the
same data snapshot must produce the same result, to the cent.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from shadowdesk.core.execution import ExecutionConfig
from shadowdesk.data.schema import PriceBasis
from shadowdesk.data.symbols import normalize_symbol

EngineName = Literal["reference"]


class RunConfig(BaseModel):
    """A frozen backtest request: strategy, data, period, capital and execution model."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    strategy: str = Field(min_length=1, max_length=64)
    params: dict[str, Any] = Field(default_factory=dict)
    """Strategy parameters, validated against the strategy's ``Params`` model."""
    universe: str | None = None
    universe_version: int | None = Field(default=None, ge=1)
    """Pinned universe version; ``None`` resolves to the latest at submission."""
    symbols: list[str] | None = None
    """An explicit symbol list instead of a universe."""
    start: dt.date
    end: dt.date
    initial_capital: float = Field(default=100_000.0, gt=0, le=1e12)
    price_basis: PriceBasis = PriceBasis.ADJUSTED
    """``adjusted`` for research (default) or ``raw_with_actions`` (dividends as cash)."""
    execution: ExecutionConfig = Field(default_factory=ExecutionConfig)
    benchmark: str | None = "SPY"
    seed: int = 0
    engine: EngineName = "reference"
    acknowledged_quality_errors: list[str] = Field(default_factory=list)
    """Symbols whose data-quality errors the user accepted: kept, not excluded."""

    @field_validator("symbols")
    @classmethod
    def _symbols(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        symbols = [normalize_symbol(s) for s in value]
        if not symbols:
            raise ValueError("at least one symbol is required")
        if len(set(symbols)) != len(symbols):
            raise ValueError("duplicate symbols")
        return symbols

    @field_validator("acknowledged_quality_errors")
    @classmethod
    def _acknowledged(cls, value: list[str]) -> list[str]:
        return sorted({normalize_symbol(s) for s in value})

    @field_validator("benchmark")
    @classmethod
    def _benchmark(cls, value: str | None) -> str | None:
        return normalize_symbol(value) if value else None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.universe is None) == (self.symbols is None):
            raise ValueError("give exactly one of universe or symbols")
        if self.universe is None and self.universe_version is not None:
            raise ValueError("universe_version needs a universe")
        if self.end <= self.start:
            raise ValueError("end must be after start")
        return self

    def config_hash(self) -> str:
        """SHA-256 of the canonical JSON form (sorted keys, no whitespace)."""
        payload = json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode()).hexdigest()

    @property
    def research_family(self) -> str:
        """Trial-registry family: strategy id plus universe."""
        if self.universe is not None:
            return f"{self.strategy}:{self.universe}"
        digest = hashlib.sha256(",".join(sorted(self.symbols or [])).encode()).hexdigest()[:8]
        return f"{self.strategy}:custom-{digest}"
