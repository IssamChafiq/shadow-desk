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

EngineName = Literal["reference", "backtrader", "nautilus"]

#: Fields added later, with the default that means "not used" (see ``config_hash``).
_LATER_FIELDS: dict[tuple[str, ...], Any] = {
    ("execution", "margin_spread_bps_per_year"): 100.0,
    ("overlays",): [],
    ("sleeves",): None,
}

STACK = "stack"
"""``strategy`` of a composite run: the strategies are in ``sleeves``."""


class OverlaySpec(BaseModel):
    """One overlay of the run, applied in list order."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1, max_length=64)
    params: dict[str, Any] = Field(default_factory=dict)


class SleeveSpec(BaseModel):
    """One strategy of a composite run, on its own universe or symbols."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    strategy: str = Field(min_length=1, max_length=64)
    params: dict[str, Any] = Field(default_factory=dict)
    universe: str | None = None
    universe_version: int | None = Field(default=None, ge=1)
    symbols: list[str] | None = None

    @field_validator("symbols")
    @classmethod
    def _symbols(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        symbols = [normalize_symbol(s) for s in value]
        if not symbols or len(set(symbols)) != len(symbols):
            raise ValueError("give at least one symbol, without duplicates")
        return symbols

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.strategy == STACK:
            raise ValueError("a sleeve cannot itself be a stack")
        if (self.universe is None) == (self.symbols is None):
            raise ValueError("give exactly one of universe or symbols for each sleeve")
        return self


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
    overlays: list[OverlaySpec] = Field(default_factory=list, max_length=12)
    """Overlays in the order they apply (sleeve stages, then ensemble, then portfolio)."""
    sleeves: list[SleeveSpec] | None = Field(default=None, min_length=1, max_length=6)
    """The strategies of a composite run (``strategy = "stack"``)."""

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
        if self.strategy == STACK:
            if not self.sleeves:
                raise ValueError("a stack needs sleeves")
            if self.universe is not None or self.symbols is not None:
                raise ValueError("a stack takes its symbols from its sleeves, not universe/symbols")
        elif self.sleeves is not None:
            raise ValueError('sleeves need strategy "stack"')
        elif (self.universe is None) == (self.symbols is None):
            raise ValueError("give exactly one of universe or symbols")
        if self.execution.gross_cap > 1.0 and not any(o.id == "vol_target" for o in self.overlays):
            raise ValueError("a gross cap above 1 (leverage) needs a vol_target overlay")
        if self.universe is None and self.universe_version is not None:
            raise ValueError("universe_version needs a universe")
        if self.end <= self.start:
            raise ValueError("end must be after start")
        return self

    def config_hash(self) -> str:
        """SHA-256 of the canonical JSON form (sorted keys, no whitespace).

        Fields added after runs were first recorded are left out while they hold
        their default (:data:`_LATER_FIELDS`), so a config that does not use them
        keeps the hash it had before they existed.
        """
        data = self.model_dump(mode="json")
        for path, default in _LATER_FIELDS.items():
            *parents, leaf = path
            node: Any = data
            for key in parents:
                node = node.get(key, {})
            if isinstance(node, dict) and leaf in node and node[leaf] == default:
                del node[leaf]
        payload = json.dumps(data, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode()).hexdigest()

    @property
    def research_family(self) -> str:
        """Trial-registry family: strategy id plus universe.

        A stack's family is its set of sleeve strategies ("stack:rsi2_mr+ts_momentum"):
        changing overlays or parameters is another trial of the same family.
        """
        if self.sleeves:
            return f"{STACK}:" + "+".join(sorted({s.strategy for s in self.sleeves}))
        if self.universe is not None:
            return f"{self.strategy}:{self.universe}"
        digest = hashlib.sha256(",".join(sorted(self.symbols or [])).encode()).hexdigest()[:8]
        return f"{self.strategy}:custom-{digest}"
