"""Overlay contract and registry.

An overlay is a pure, causal transform of target portfolios. It reads data only
through the same point-in-time :class:`DataView` as strategies, keeps its own
memory in a :class:`StrategyState`, and never sees the account: everything it
knows comes from the data and from the targets it is given. That keeps a
composite run engine-independent (the same stack runs on every engine and in
paper accounts) and lets the truncation-invariance suite cover overlays too.

Overlays run in three stages, in this order:

* ``sleeve``: applied to each sleeve's target on its own (regime gate, stops);
* ``combine``: merges the sleeves into one portfolio (ensemble);
* ``portfolio``: applied to the combined portfolio (vol target, caps, brake).
"""

from __future__ import annotations

from collections.abc import MutableMapping
from dataclasses import dataclass, field
from typing import Any, ClassVar, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from shadowdesk.core.dataview import DataView
from shadowdesk.core.types import TargetPortfolio
from shadowdesk.strategies.sdk import Family, Reference, StrategyState

Stage = Literal["sleeve", "combine", "portfolio"]
STAGE_ORDER: dict[Stage, int] = {"sleeve": 0, "combine": 1, "portfolio": 2}


class OverlayMeta(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str = Field(pattern=r"^[a-z][a-z0-9_]{1,40}$")
    name: str
    stage: Stage
    summary: str
    rationale_md: str
    """Why the overlay exists, in plain language (60-250 words)."""
    rules_md: str
    references: list[Reference] = Field(default_factory=list)
    path_dependent: bool = False
    """True when the output depends on the overlay's own past decisions (labelled in the UI)."""


@dataclass(frozen=True, slots=True)
class SleeveInfo:
    """Which sleeve a sleeve-stage overlay is looking at."""

    label: str
    """Unique within the stack: the strategy id, or ``id#2`` for a repeated strategy."""
    strategy: str
    family: Family


@dataclass(slots=True)
class OverlayContext:
    """What an overlay may report besides its target: numbers for the stack trace."""

    sleeve: SleeveInfo | None = None
    trace: MutableMapping[str, float] = field(default_factory=dict)


@runtime_checkable
class Overlay(Protocol):
    meta: ClassVar[OverlayMeta]
    Params: ClassVar[type[BaseModel]]

    def warmup_sessions(self, params: BaseModel) -> int:
        """Sessions of history the overlay needs before it can act."""
        ...

    def init_state(self, params: BaseModel) -> StrategyState: ...


class SleeveOverlay(Overlay, Protocol):
    def apply(
        self,
        view: DataView,
        target: TargetPortfolio,
        state: StrategyState,
        params: BaseModel,
        ctx: OverlayContext,
    ) -> TargetPortfolio:
        """Transform one sleeve's (or the portfolio's) full target for ``view.as_of``."""
        ...


class CombineOverlay(Overlay, Protocol):
    def combine(
        self,
        view: DataView,
        sleeves: list[tuple[SleeveInfo, TargetPortfolio]],
        state: StrategyState,
        params: BaseModel,
        ctx: OverlayContext,
    ) -> TargetPortfolio:
        """Merge every sleeve's target into one portfolio."""
        ...


class UnknownOverlayError(KeyError):
    pass


class InvalidOverlayParamsError(ValueError):
    def __init__(self, overlay_id: str, error: ValidationError) -> None:
        super().__init__(f"invalid parameters for {overlay_id}: {error}")
        self.overlay_id = overlay_id
        self.error = error


_REGISTRY: dict[str, type[Overlay]] = {}


def register_overlay[O: type[Overlay]](cls: O) -> O:
    overlay_id = cls.meta.id
    existing = _REGISTRY.get(overlay_id)
    if existing is not None and existing is not cls:
        raise ValueError(f"overlay id {overlay_id!r} registered twice")
    words = len(cls.meta.rationale_md.split())
    if not 60 <= words <= 250:
        raise ValueError(f"{overlay_id}: rationale has {words} words, expected 60-250")
    _REGISTRY[overlay_id] = cls
    return cls


def _load_builtin() -> None:
    from shadowdesk.strategies.overlays import (  # noqa: F401
        caps,
        drawdown_brake,
        ensemble,
        regime,
        stops,
        vol_target,
    )


def get_overlay(overlay_id: str) -> Overlay:
    _load_builtin()
    try:
        return _REGISTRY[overlay_id]()
    except KeyError:
        raise UnknownOverlayError(overlay_id) from None


def list_overlays() -> list[OverlayMeta]:
    _load_builtin()
    return sorted(
        (cls.meta for cls in _REGISTRY.values()), key=lambda m: (STAGE_ORDER[m.stage], m.id)
    )


def parse_overlay_params(overlay: Overlay, params: dict[str, Any]) -> BaseModel:
    try:
        return overlay.Params.model_validate(params)
    except ValidationError as error:
        raise InvalidOverlayParamsError(overlay.meta.id, error) from error


def blend_reason(base: str, note: str) -> str:
    """Append an overlay's note to the reason of a weight: "rule ... | overlay note"."""
    return f"{base} | {note}" if base else note


def adjust(
    target: TargetPortfolio,
    weights: dict[str, float],
    notes: dict[str, str],
    diagnostics: dict[str, dict[str, float]] | None = None,
) -> TargetPortfolio:
    """A new full target with ``weights``, each ``notes[s]`` appended to the reason of ``s``.

    Overlays never drop the original reason: the journal shows the rule that wanted
    the position and every overlay that changed it, in order.
    """
    reasons = dict(target.reasons)
    for symbol, note in notes.items():
        reasons[symbol] = blend_reason(reasons.get(symbol, ""), note)
    merged = {s: dict(d) for s, d in target.diagnostics.items()}
    for symbol, values in (diagnostics or {}).items():
        merged.setdefault(symbol, {}).update(values)
    return TargetPortfolio(
        target.as_of,
        {s: w for s, w in weights.items() if w != 0.0},
        reasons,
        merged,
    )
