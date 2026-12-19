"""Test-only strategies (never registered, so they never appear in the app)."""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from typing import ClassVar

from pydantic import BaseModel, ConfigDict

from shadowdesk.core.dataview import DataView
from shadowdesk.core.types import TargetPortfolio
from shadowdesk.strategies.sdk import Reference, StrategyMeta, StrategyState


class _NoParams(BaseModel):
    model_config = ConfigDict(extra="forbid")


SCRIPTED_META = StrategyMeta(
    id="scripted",
    name="Scripted",
    family="allocation",
    summary="Follows a fixed schedule of target weights (tests only).",
    rationale_md="test " * 100,
    references=[Reference(authors="n/a", year=2026, title="test fixture")],
    data_requirements=["daily_ohlcv"],
    default_universe="none",
    can_short=True,
    rules_md="Follow the schedule.",
    failure_modes=["Not a real strategy."],
)


class ScriptedStrategy:
    """Targets ``schedule[as_of]`` on listed dates and keeps positions otherwise."""

    meta: ClassVar[StrategyMeta] = SCRIPTED_META
    Params: ClassVar[type[BaseModel]] = _NoParams

    def __init__(self, schedule: Mapping[dt.date, Mapping[str, float]]) -> None:
        self.schedule = schedule
        self.seen: list[dt.date] = []

    def warmup_sessions(self, params: BaseModel) -> int:
        return 0

    def init_state(self, params: BaseModel) -> StrategyState:
        return StrategyState()

    def on_session_close(
        self, view: DataView, state: StrategyState, params: BaseModel
    ) -> TargetPortfolio:
        self.seen.append(view.as_of)
        weights = self.schedule.get(view.as_of)
        if weights is None:
            return TargetPortfolio.keep(view.as_of)
        return TargetPortfolio(
            view.as_of,
            dict(weights),
            {s: f"scripted {w:+.2f}" for s, w in weights.items()},
        )


def no_params() -> BaseModel:
    return _NoParams()
