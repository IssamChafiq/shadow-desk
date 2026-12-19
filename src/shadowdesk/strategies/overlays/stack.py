"""Composite strategies: sleeves, then overlays, behind the ordinary Strategy contract.

A :class:`StackedStrategy` is a strategy like any other to the engines, the
truncation suite and paper accounts. Each session it:

1. asks every sleeve strategy for its target, on a view restricted to the
   sleeve's own symbols;
2. carries forward the last real target of a sleeve that answered "keep" (a
   monthly strategy between rebalances), so the combination always sees each
   sleeve's intended weights;
3. applies the sleeve-stage overlays to each sleeve, combines the sleeves
   (ensemble; implicit equal risk when there are several), then applies the
   portfolio-stage overlays in their declared order;
4. returns one full target with every reason, and a trace of how it was built.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ClassVar, cast

from pydantic import BaseModel, ConfigDict

from shadowdesk.core.dataview import DataView
from shadowdesk.core.types import TargetPortfolio
from shadowdesk.strategies.overlays.sdk import (
    STAGE_ORDER,
    CombineOverlay,
    Overlay,
    OverlayContext,
    SleeveInfo,
    SleeveOverlay,
    get_overlay,
    parse_overlay_params,
)
from shadowdesk.strategies.sdk import Reference, Strategy, StrategyMeta, StrategyState

STACK_ID = "stack"

STACK_META = StrategyMeta(
    id=STACK_ID,
    name="Composite stack",
    family="allocation",
    summary="Several strategy sleeves combined and transformed by overlays.",
    rationale_md=" ".join(["composite"] * 100),
    references=[Reference(authors="Shadow Desk", year=2026, title="Composite strategies")],
    data_requirements=["daily_ohlcv"],
    default_universe="core_etf_us",
    can_short=True,
    rules_md="See the sleeves and overlays of the run.",
    failure_modes=["Those of its sleeves."],
)
"""Metadata the engines see. Never registered: a stack is a run config, not a library entry."""


class StackParams(BaseModel):
    """A stack's parameters live in its sleeves and overlays; this model is empty."""

    model_config = ConfigDict(extra="forbid", frozen=True)


@dataclass(frozen=True, slots=True)
class SleeveSetup:
    info: SleeveInfo
    strategy: Strategy
    params: BaseModel
    symbols: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class OverlaySetup:
    overlay: Overlay
    params: BaseModel


class StackError(ValueError):
    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field = field
        self.message = message


def order_problem(overlays: list[OverlaySetup]) -> str | None:
    """Why the declared overlay order is invalid, or ``None``."""
    stages = [o.overlay.meta.stage for o in overlays]
    if stages.count("combine") > 1:
        return "at most one combine overlay (ensemble)"
    ranks = [STAGE_ORDER[s] for s in stages]
    if ranks != sorted(ranks):
        names = ", ".join(f"{o.overlay.meta.id} ({o.overlay.meta.stage})" for o in overlays)
        return f"overlays must run sleeve, then combine, then portfolio stages; got {names}"
    return None


def _carry(last: TargetPortfolio | None, day: Any) -> TargetPortfolio:
    if last is None:
        return TargetPortfolio(day, {}, {})
    reasons = {s: f"{r} (decided {last.as_of})" for s, r in last.reasons.items()}
    return TargetPortfolio(day, dict(last.weights), reasons, dict(last.diagnostics))


class StackedStrategy:
    meta: ClassVar[StrategyMeta] = STACK_META
    Params: ClassVar[type[BaseModel]] = StackParams

    def __init__(self, sleeves: list[SleeveSetup], overlays: list[OverlaySetup]) -> None:
        if not sleeves:
            raise StackError("sleeves", "a stack needs at least one sleeve")
        labels = [s.info.label for s in sleeves]
        if len(set(labels)) != len(labels):
            raise StackError("sleeves", "sleeve labels must be unique")
        problem = order_problem(overlays)
        if problem is not None:
            raise StackError("overlays", problem)
        has_combine = any(o.overlay.meta.stage == "combine" for o in overlays)
        if len(sleeves) > 1 and not has_combine:
            ensemble = get_overlay("ensemble")
            implicit = OverlaySetup(ensemble, parse_overlay_params(ensemble, {}))
            at = sum(1 for o in overlays if o.overlay.meta.stage == "sleeve")
            overlays = [*overlays[:at], implicit, *overlays[at:]]
        self.sleeves = sleeves
        self.overlays = overlays

    def warmup_sessions(self, params: BaseModel) -> int:
        sleeve = max(s.strategy.warmup_sessions(s.params) for s in self.sleeves)
        overlay = max((o.overlay.warmup_sessions(o.params) for o in self.overlays), default=0)
        return max(sleeve, overlay)

    def init_state(self, params: BaseModel) -> StrategyState:
        overlay_states: dict[str, StrategyState] = {}
        for i, o in enumerate(self.overlays):
            if o.overlay.meta.stage == "sleeve":
                for s in self.sleeves:
                    overlay_states[f"{i}:{s.info.label}"] = o.overlay.init_state(o.params)
            else:
                overlay_states[str(i)] = o.overlay.init_state(o.params)
        return StrategyState(
            {
                "sleeves": {s.info.label: s.strategy.init_state(s.params) for s in self.sleeves},
                "overlays": overlay_states,
                "last": {},
            }
        )

    def on_session_close(
        self, view: DataView, state: StrategyState, params: BaseModel
    ) -> TargetPortfolio:
        ctx = OverlayContext()
        last: dict[str, TargetPortfolio] = state.values["last"]
        overlay_states: dict[str, StrategyState] = state.values["overlays"]
        sleeve_targets: list[tuple[SleeveInfo, TargetPortfolio]] = []
        for sleeve in self.sleeves:
            label = sleeve.info.label
            sv = view.select(sleeve.symbols)
            target = sleeve.strategy.on_session_close(
                sv, state.values["sleeves"][label], sleeve.params
            )
            if target.rebalance:
                last[label] = target
            else:
                target = _carry(last.get(label), view.as_of)
            ctx.sleeve = sleeve.info
            for i, o in enumerate(self.overlays):
                if o.overlay.meta.stage != "sleeve":
                    continue
                target = cast(SleeveOverlay, o.overlay).apply(
                    sv, target, overlay_states[f"{i}:{label}"], o.params, ctx
                )
            ctx.trace[f"sleeve.{label}.raw_gross"] = target.gross
            sleeve_targets.append((sleeve.info, target))
        ctx.sleeve = None

        combined: TargetPortfolio | None = None
        for i, o in enumerate(self.overlays):
            stage = o.overlay.meta.stage
            if stage == "sleeve":
                continue
            state_i = overlay_states[str(i)]
            if stage == "combine":
                combined = cast(CombineOverlay, o.overlay).combine(
                    view, sleeve_targets, state_i, o.params, ctx
                )
                continue
            if combined is None:
                combined = sleeve_targets[0][1]  # one sleeve and no ensemble
            combined = cast(SleeveOverlay, o.overlay).apply(view, combined, state_i, o.params, ctx)
        if combined is None:
            combined = sleeve_targets[0][1]
        ctx.trace["stack.gross"] = combined.gross
        ctx.trace["stack.net"] = sum(combined.weights.values())
        return TargetPortfolio(
            view.as_of,
            combined.weights,
            combined.reasons,
            combined.diagnostics,
            trace=dict(ctx.trace),
        )
