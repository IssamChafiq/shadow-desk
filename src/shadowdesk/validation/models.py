"""What the validation studies are asked for and what they answer.

Sharpe ratios here are annualised; returns, drawdowns and volatilities are
fractions (0.12 = 12 %). Nothing in this module may import the run service.
"""

from __future__ import annotations

import datetime as dt
import math
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator

from shadowdesk.analytics.metrics import Metrics
from shadowdesk.jobs.models import JobState
from shadowdesk.validation.studies import Study, StudyKind

Scalar = bool | int | float | str


class ParamAxis(BaseModel):
    """One parameter and the values to try for it."""

    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, max_length=200)
    values: list[Scalar] = Field(min_length=1, max_length=50)

    @field_validator("values")
    @classmethod
    def _distinct(cls, values: list[Scalar]) -> list[Scalar]:
        """A repeated value would count the same configuration as two trials."""
        if any(isinstance(v, float) and not math.isfinite(v) for v in values):
            raise ValueError("values must be finite numbers")
        # bool is an int in Python: keep true and 1 apart, but 1 and 1.0 are one value.
        if len({(isinstance(v, bool), v) for v in values}) != len(values):
            raise ValueError("duplicate values")
        return values


def _distinct_paths(axes: list[ParamAxis]) -> list[ParamAxis]:
    if len({a.path for a in axes}) != len(axes):
        raise ValueError("each parameter can only have one axis")
    return axes


class StudyRequest(BaseModel):
    """What every study starts from: a stored run, whose config is the base."""

    model_config = ConfigDict(extra="forbid")

    run_id: str = Field(min_length=1, max_length=40)


class SweepRequest(StudyRequest):
    start: dt.date | None = None
    end: dt.date | None = None
    axes: list[ParamAxis] = Field(min_length=1, max_length=4)
    method: Literal["grid", "random"] = "grid"
    max_points: int = Field(default=100, ge=2, le=200)
    seed: int = 0

    _axes = field_validator("axes")(_distinct_paths)


class WalkForwardRequest(StudyRequest):
    start: dt.date | None = None
    end: dt.date | None = None
    axes: list[ParamAxis] = Field(min_length=1, max_length=3)
    max_points: int = Field(default=50, ge=2, le=100)
    seed: int = 0
    anchored: bool = False
    in_sample_years: int = Field(default=3, ge=1, le=10)
    out_of_sample_years: int = Field(default=1, ge=1, le=3)
    objective: Literal["sharpe", "calmar"] = "sharpe"

    _axes = field_validator("axes")(_distinct_paths)


class RobustnessRequest(StudyRequest):
    paths: int = Field(default=1000, ge=100, le=5000)


class TrialContext(BaseModel):
    """What has to be shown next to a Sharpe ratio: how hard it was looked for.

    ``dsr`` (Deflated Sharpe Ratio) is the probability that the true Sharpe beats
    the best one expected by luck alone among ``trial_count`` configurations,
    ``expected_max_sharpe`` being that luck benchmark, annualised.
    """

    family: str
    trial_count: int
    dsr: float | None
    expected_max_sharpe: float | None
    post_vault: bool


class StudyOut(BaseModel):
    study_id: str
    kind: StudyKind
    state: JobState
    created_at: dt.datetime
    finished_at: dt.datetime | None
    job_id: str | None
    base_run_id: str
    research_family: str
    label: str
    post_vault: bool
    error: str | None

    @classmethod
    def of(cls, study: Study) -> Self:
        return cls.model_validate(study, from_attributes=True)


class SweepPoint(BaseModel):
    """One configuration of a sweep; ``error`` says why it was refused."""

    index: int
    values: dict[str, Scalar]
    config_hash: str
    sharpe: float | None
    cagr: float | None
    calmar: float | None
    max_drawdown: float | None
    volatility: float | None
    turnover: float | None
    psr: float | None
    trades: int
    dsr: float | None = None
    error: str | None


class SweepResult(BaseModel):
    axes: list[ParamAxis]
    points: list[SweepPoint]
    warnings: list[str]


class SweepOut(BaseModel):
    study: StudyOut
    request: SweepRequest
    trials: TrialContext
    result: SweepResult | None


class WalkForwardWindow(BaseModel):
    """Parameters chosen on the in-sample period, judged on the one that follows it."""

    index: int
    in_sample_start: dt.date
    in_sample_end: dt.date
    out_of_sample_start: dt.date
    out_of_sample_end: dt.date
    chosen: dict[str, Scalar] | None
    in_sample: float | None
    """The objective of the chosen parameters in sample."""
    out_of_sample: float | None
    """The objective of the same parameters out of sample."""
    out_of_sample_return: float | None


class WalkForwardResult(BaseModel):
    windows: list[WalkForwardWindow]
    sessions: list[dt.date]
    equity: list[float]
    metrics: Metrics
    in_sample_mean: float | None
    out_of_sample: float | None
    degradation: float | None
    """Out-of-sample objective / average in-sample objective: the share that survived."""
    warnings: list[str]


class WalkForwardOut(BaseModel):
    study: StudyOut
    request: WalkForwardRequest
    trials: TrialContext
    result: WalkForwardResult | None


class Interval(BaseModel):
    estimate: float | None
    low: float | None
    high: float | None


class BootstrapResult(BaseModel):
    """How far the metrics move when the run's daily returns are resampled in blocks."""

    paths: int
    block_length: float
    confidence: float
    cagr: Interval
    sharpe: Interval
    max_drawdown: Interval


class SensitivityPoint(BaseModel):
    """The run again with costs times ``factor``, or started ``shift`` sessions later."""

    factor: float | None
    shift: int | None
    start: dt.date
    sharpe: float | None
    cagr: float | None
    max_drawdown: float | None
    error: str | None


class RobustnessResult(BaseModel):
    bootstrap: BootstrapResult | None
    costs: list[SensitivityPoint]
    starts: list[SensitivityPoint]
    common_start: dt.date | None
    warnings: list[str]


class RobustnessOut(BaseModel):
    study: StudyOut
    request: RobustnessRequest
    trials: TrialContext
    result: RobustnessResult | None


class VaultUnlock(BaseModel):
    unlocked_at: dt.datetime
    period_start: dt.date
    period_end: dt.date
    reason: str


class VaultOut(BaseModel):
    """The vault: a hold-out period research may not look at until it is unlocked."""

    start: dt.date
    end: dt.date
    source: Literal["settings", "first_paper_account", "today"]
    locked: bool
    unlocks: list[VaultUnlock]
