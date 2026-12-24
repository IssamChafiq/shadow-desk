"""A sweep from request to stored result: exact points, and every point counted."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import select

from _support.grid import Sink, build_market, single
from shadowdesk.analytics.metrics import Metrics
from shadowdesk.db.models import TrialRow
from shadowdesk.jobs.handlers import execute_job
from shadowdesk.jobs.models import JobCancelledError, JobState, Lane
from shadowdesk.runs import metrics as run_metrics_module
from shadowdesk.runs.models import RunRecord
from shadowdesk.runs.service import RunSetupError
from shadowdesk.services import Services
from shadowdesk.validation.models import ParamAxis, SweepOut, SweepPoint, SweepRequest
from shadowdesk.validation.studies import Study
from shadowdesk.validation.sweeps import StoredSweepResult

MEASURED = (
    "sharpe",
    "cagr",
    "calmar",
    "max_drawdown",
    "volatility",
    "turnover",
    "psr",
    "trades",
)


@pytest.fixture
def services() -> Iterator[Services]:
    built = build_market()
    yield built
    built.close()


@pytest.fixture
def run_id(services: Services) -> str:
    return str(services.runs.run_job(single(), Sink())["run_id"])


def _request(run_id: str, fast: list[int], slow: list[int]) -> SweepRequest:
    axes = [
        ParamAxis(path="params.fast", values=list(fast)),
        ParamAxis(path="params.slow", values=list(slow)),
    ]
    return SweepRequest(run_id=run_id, axes=axes)


def _sweep(services: Services, request: SweepRequest) -> Study:
    study = services.sweeps.submit(request)
    job = services.queue.claim(Lane.STUDY, "w")
    assert job is not None
    assert execute_job(services, job.id, job.kind, job.payload) is JobState.SUCCEEDED
    return services.studies.get(study.study_id)


def _sweep_trials(services: Services) -> list[Any]:
    query = select(TrialRow.__table__).where(TrialRow.source == "sweep").order_by(TrialRow.id)
    with services.trials.db.read() as conn:
        return list(conn.execute(query))


def _normal_run(services: Services, request: SweepRequest, point: SweepPoint) -> RunRecord:
    """The point's configuration run the ordinary way (which is itself one more trial)."""
    _, base = services.sweeps.base_config(request)
    params = base.params | {path.removeprefix("params."): v for path, v in point.values.items()}
    config = base.model_copy(update={"params": params})
    return services.runs.execute(services.runs.prepare(config))


def _best(out: SweepOut) -> SweepPoint:
    assert out.result is not None
    ran = [p for p in out.result.points if p.sharpe is not None]
    return max(ran, key=lambda p: p.sharpe or 0.0)


def test_a_grid_gives_one_exact_point_and_one_trial_each(services: Services, run_id: str) -> None:
    request = _request(run_id, [3, 5, 8], [20, 30, 40])
    study = _sweep(services, request)
    assert study.label == "Sweep sma_cross on FAKEA, FAKEB: fast, slow (9 points)"

    stored = services.studies.result(study.study_id, StoredSweepResult)
    assert stored is not None and stored.axes == request.axes
    # engine warnings only: the base run was made by the reference engine too
    assert not [w for w in stored.warnings if "base run" in w]
    assert [p.index for p in stored.points] == list(range(9))
    assert [(p.values["params.fast"], p.values["params.slow"]) for p in stored.points] == [
        (fast, slow) for fast in (3, 5, 8) for slow in (20, 30, 40)
    ]
    trials = _sweep_trials(services)
    assert [(t.config_hash, t.sharpe) for t in trials] == [
        (p.config_hash, p.sharpe) for p in stored.points
    ]
    assert {(t.research_family, t.source_id, t.post_vault) for t in trials} == {
        (study.research_family, study.study_id, False)
    }

    stats = services.trials.stats([study.research_family])[study.research_family]
    assert stats.count == 10  # the base run and the nine points
    out = services.sweeps.detail(study.study_id)
    assert out.result is not None
    best = _best(out)
    assert out.trials.trial_count == 10 and out.trials.dsr == best.dsr
    assert len({p.config_hash for p in stored.points}) == 9
    for point, shown in zip(stored.points, out.result.points, strict=True):
        record = _normal_run(services, request, point)
        assert point.error is None and point.config_hash == record.config_hash
        for name in (*MEASURED, "sessions", "skewness", "kurtosis"):
            assert getattr(point, name) == getattr(record.metrics, name), name
        expected = services.contexts.for_metrics(
            study.research_family, record.metrics, False, stats
        )
        assert shown.dsr is not None and shown.dsr == expected.dsr


def test_an_invalid_pair_is_shown_but_not_counted(services: Services, run_id: str) -> None:
    study = _sweep(services, _request(run_id, [5, 30], [20, 40]))
    out = services.sweeps.detail(study.study_id)
    assert out.result is not None
    refused = out.result.points[2]
    assert refused.values == {"params.fast": 30, "params.slow": 20}
    assert "shorter" in (refused.error or "")
    assert refused.sharpe is None and refused.dsr is None and refused.config_hash == ""
    assert [p.error is None for p in out.result.points] == [True, True, False, True]
    assert len(_sweep_trials(services)) == 3 and out.trials.trial_count == 4


def test_fewer_than_two_valid_points_are_refused(services: Services, run_id: str) -> None:
    with pytest.raises(RunSetupError, match="at least 2 valid points") as error:
        services.sweeps.submit(_request(run_id, [5, 30], [20]))
    assert error.value.field == "axes" and "shorter" in error.value.message
    assert services.studies.list() == []


def test_a_point_without_a_sharpe_counts_and_a_failed_one_does_not(
    services: Services, run_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = run_metrics_module.run_metrics
    calls: list[int] = []

    def patched(*args: Any) -> Metrics:
        calls.append(1)
        if len(calls) == 1:
            raise ZeroDivisionError("boom")
        return Metrics() if len(calls) == 2 else real(*args)

    monkeypatch.setattr(run_metrics_module, "run_metrics", patched)
    study = _sweep(services, _request(run_id, [3, 5, 8], [20]))
    stored = services.studies.result(study.study_id, StoredSweepResult)
    assert stored is not None
    assert [p.error for p in stored.points] == ["ZeroDivisionError: boom", None, None]
    assert [(t.config_hash, t.sharpe) for t in _sweep_trials(services)] == [
        (stored.points[1].config_hash, None),
        (stored.points[2].config_hash, stored.points[2].sharpe),
    ]


@pytest.mark.parametrize("after", [0, 3])
def test_a_cancelled_sweep_records_the_points_that_ran(
    services: Services, run_id: str, after: int
) -> None:
    class Cancelling(Sink):
        def progress(self, fraction: float, message: str) -> None:
            super().progress(fraction, message)
            self.cancel = len(self.fractions) >= after

    request = _request(run_id, [3, 5, 8], [20, 30, 40])
    study = services.sweeps.submit(request)
    sink = Cancelling()
    sink.cancel = after == 0
    with pytest.raises(JobCancelledError):
        services.sweeps.run_job({"study_id": study.study_id}, sink)
    assert services.studies.result(study.study_id, StoredSweepResult) is None
    trials = _sweep_trials(services)
    assert len(trials) == after
    for trial, slow in zip(trials, (20, 30, 40), strict=False):
        point = SweepPoint.model_construct(values={"params.fast": 3, "params.slow": slow})
        record = _normal_run(services, request, point)
        assert (trial.config_hash, trial.sharpe) == (record.config_hash, record.metrics.sharpe)


def test_a_second_sweep_lowers_the_dsr_of_the_first(services: Services, run_id: str) -> None:
    study = _sweep(services, _request(run_id, [3, 5], [20, 30]))
    before = services.sweeps.detail(study.study_id)
    _sweep(services, _request(run_id, [2, 10, 15], [16, 60, 120]))
    after = services.sweeps.detail(study.study_id)
    assert after.trials.trial_count == before.trials.trial_count + 9
    first, later = _best(before), _best(after)
    assert first.index == later.index and first.sharpe == later.sharpe
    assert first.dsr is not None and later.dsr is not None and later.dsr < first.dsr


def test_a_run_of_another_engine_is_swept_on_the_reference_engine(
    services: Services, run_id: str
) -> None:
    record = services.runs.store.load(run_id)
    other = record.model_copy(
        update={"config": record.config.model_copy(update={"engine": "nautilus"})}
    )
    path = services.runs.store.path(run_id) / "run.json"
    path.write_text(other.model_dump_json(), encoding="utf-8", newline="\n")

    request = _request(run_id, [3, 5], [20])
    study = _sweep(services, request)
    stored = services.studies.result(study.study_id, StoredSweepResult)
    assert stored is not None
    (warning,) = [w for w in stored.warnings if "base run" in w]
    assert "nautilus engine" in warning and "reference engine" in warning
    for point in stored.points:
        normal = _normal_run(services, request, point)
        assert normal.config.engine == "reference"
        assert (point.config_hash, point.sharpe) == (normal.config_hash, normal.metrics.sharpe)
